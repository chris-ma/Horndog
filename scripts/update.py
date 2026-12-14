#!/usr/bin/env python3
"""Daily refresh of the Rich List Relationship Ladder.

Source: Wikidata (CC0), queried via the public SPARQL endpoint.
Only *documented* facts are counted:
  - P26  spouse
  - P451 unmarried partner
  - P40  child
  - P2218 net worth
Nothing is inferred or estimated. If Wikidata does not record it, it is not counted.

Each spouse/partner is labelled:
  confirmed   - the Wikidata statement carries a real citation
                (reference URL P854, "stated in" P248, or archive URL P1065)
  unconfirmed - recorded on Wikidata, but with no citation (or only an
                "imported from Wikipedia" note)
Statements Wikidata marks as deprecated (known to be wrong) are ignored.

Stdlib only, so it runs on a bare GitHub Actions runner.
"""
import json
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WATCHLIST = ROOT / "data" / "watchlist.json"
OUT = ROOT / "data" / "ladder.json"
ENDPOINT = "https://query.wikidata.org/sparql"
UA = "RichListRelationshipLadder/1.0 (GitHub Actions; daily refresh)"
MIN_NET_WORTH = 1_000_000  # all millionaires
TOP_N = 100

# People with a recorded net worth >= $1M (USD), plus the named watchlist.
QUERY = """
SELECT ?person ?personLabel ?article ?netWorth ?image (COUNT(DISTINCT ?child) AS ?children)
WHERE {
  {
    SELECT ?person (MAX(?nw) AS ?netWorth) WHERE {
      ?person wdt:P31 wd:Q5; p:P2218 ?st .
      ?st psv:P2218 [ wikibase:quantityAmount ?nw; wikibase:quantityUnit wd:Q4917 ] .
      FILTER(?nw >= %(min)d)
    } GROUP BY ?person
  }
  UNION
  {
    VALUES ?title { %(titles)s }
    ?wl schema:about ?person; schema:isPartOf <https://en.wikipedia.org/>; schema:name ?title .
  }
  OPTIONAL { ?person wdt:P40 ?child }
  OPTIONAL { ?person wdt:P18 ?image }
  OPTIONAL { ?article schema:about ?person; schema:isPartOf <https://en.wikipedia.org/> }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en". }
}
GROUP BY ?person ?personLabel ?article ?netWorth ?image
"""

# Spouses (P26) and unmarried partners (P451) for every person found above.
REL_QUERY = """
SELECT ?person ?rel ?relLabel ?kind ?cited ?url WHERE {
  VALUES ?person { %(ids)s }
  { ?person p:P26 ?st . ?st ps:P26 ?rel . BIND("spouse" AS ?kind) }
  UNION
  { ?person p:P451 ?st . ?st ps:P451 ?rel . BIND("partner" AS ?kind) }
  ?st wikibase:rank ?rank .
  FILTER(?rank != wikibase:DeprecatedRank)
  BIND(EXISTS { ?st prov:wasDerivedFrom/(pr:P854|pr:P248|pr:P1065) ?any } AS ?cited)
  OPTIONAL { ?st prov:wasDerivedFrom/pr:P854 ?url }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en". }
}
"""


def sparql(query: str, retries: int = 4) -> list:
    data = urllib.parse.urlencode({"query": query, "format": "json"}).encode()
    for attempt in range(retries):
        try:
            req = urllib.request.Request(ENDPOINT, data=data, headers={
                "User-Agent": UA, "Accept": "application/sparql-results+json"})
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.load(r)["results"]["bindings"]
        except Exception as e:  # noqa: BLE001
            wait = 2 ** attempt * 5
            print(f"SPARQL attempt {attempt + 1} failed: {e}; retrying in {wait}s", file=sys.stderr)
            time.sleep(wait)
    raise SystemExit("Wikidata query failed after retries")


def v(row, key):
    return row.get(key, {}).get("value")


def qid(uri):
    return uri.rsplit("/", 1)[-1] if uri else None


def main():
    watch = json.loads(WATCHLIST.read_text())
    titles = " ".join(json.dumps(t) + "@en" for t in watch["wikipedia_titles"])

    base = sparql(QUERY % {"min": MIN_NET_WORTH, "titles": titles})
    people = {}
    for row in base:
        pid = qid(v(row, "person"))
        nw = v(row, "netWorth")
        p = people.setdefault(pid, {
            "id": pid,
            "name": v(row, "personLabel"),
            "wikipedia": v(row, "article"),
            "wikidata": f"https://www.wikidata.org/wiki/{pid}",
            "image": v(row, "image"),
            "net_worth_usd": float(nw) if nw else None,
            "children": 0,
            "spouses": [],
            "partners": [],
        })
        p["children"] = max(p["children"], int(v(row, "children") or 0))
        if nw and (p["net_worth_usd"] or 0) < float(nw):
            p["net_worth_usd"] = float(nw)

    ids = list(people)
    for i in range(0, len(ids), 200):
        chunk = " ".join(f"wd:{x}" for x in ids[i:i + 200])
        for row in sparql(REL_QUERY % {"ids": chunk}):
            p = people[qid(v(row, "person"))]
            bucket = p["spouses"] if v(row, "kind") == "spouse" else p["partners"]
            rel = v(row, "rel")
            entry = next((x for x in bucket if x["wikidata"] == rel), None)
            if entry is None:
                entry = {"name": v(row, "relLabel"), "wikidata": rel, "confirmed": False, "source": None}
                bucket.append(entry)
            # Several statements can exist for one person (e.g. married twice):
            # confirmed if any of them is cited.
            if v(row, "cited") == "true":
                entry["confirmed"] = True
                entry["source"] = entry["source"] or v(row, "url")

    for p in people.values():
        spouse_ids = {s["wikidata"] for s in p["spouses"]}
        p["partners"] = [x for x in p["partners"] if x["wikidata"] not in spouse_ids]
        everyone = p["spouses"] + p["partners"]
        p["documented_partners"] = len(everyone)
        p["confirmed_partners"] = sum(1 for x in everyone if x["confirmed"])

    ranked = sorted(
        (p for p in people.values() if p["documented_partners"] > 0),
        key=lambda p: (-p["documented_partners"], -p["confirmed_partners"], -p["children"], -(p["net_worth_usd"] or 0), p["name"]),
    )[:TOP_N]

    previous = {}
    if OUT.exists():
        for i, p in enumerate(json.loads(OUT.read_text()).get("ladder", []), 1):
            previous[p["id"]] = i
    for i, p in enumerate(ranked, 1):
        p["rank"] = i
        p["previous_rank"] = previous.get(p["id"])

    OUT.write_text(json.dumps({
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": "Wikidata (CC0) via query.wikidata.org",
        "method": "Score = distinct spouses (P26) + unmarried partners (P451) recorded on Wikidata for people "
                  "with a recorded net worth of $1M+. Confirmed = the statement cites a source; unconfirmed = "
                  "recorded but uncited. Tiebreak: confirmed count, children (P40), net worth (P2218). "
                  "No inference or estimation.",
        "is_seed": False,
        "ladder": ranked,
    }, indent=2, ensure_ascii=False) + "\n")
    print(f"Wrote {len(ranked)} entries to {OUT}")


if __name__ == "__main__":
    main()
