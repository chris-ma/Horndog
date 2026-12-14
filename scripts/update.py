#!/usr/bin/env python3
"""Daily refresh of the Billionaire Relationship Ladder.

Source: Wikidata (CC0), queried via the public SPARQL endpoint.
Only *documented* facts are counted:
  - P26  spouse
  - P451 unmarried partner
  - P40  child
  - P2218 net worth
Nothing is inferred or estimated. If Wikidata does not record it, it is not counted.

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
UA = "BillionaireRelationshipLadder/1.0 (GitHub Actions; daily refresh)"
MIN_NET_WORTH = 1_000_000_000
TOP_N = 50

# People with a recorded net worth >= $1B (USD), plus the named watchlist.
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
SELECT ?person ?rel ?relLabel ?kind WHERE {
  VALUES ?person { %(ids)s }
  { ?person wdt:P26 ?rel . BIND("spouse" AS ?kind) }
  UNION
  { ?person wdt:P451 ?rel . BIND("partner" AS ?kind) }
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
            entry = {"name": v(row, "relLabel"), "wikidata": v(row, "rel")}
            bucket = p["spouses"] if v(row, "kind") == "spouse" else p["partners"]
            if entry not in bucket:
                bucket.append(entry)

    for p in people.values():
        spouse_ids = {s["wikidata"] for s in p["spouses"]}
        p["partners"] = [x for x in p["partners"] if x["wikidata"] not in spouse_ids]
        p["documented_partners"] = len(p["spouses"]) + len(p["partners"])

    ranked = sorted(
        (p for p in people.values() if p["documented_partners"] > 0),
        key=lambda p: (-p["documented_partners"], -p["children"], -(p["net_worth_usd"] or 0), p["name"]),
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
        "method": "Score = distinct spouses (P26) + unmarried partners (P451) recorded on Wikidata. "
                  "Tiebreak: children (P40), then net worth (P2218). No inference or estimation.",
        "is_seed": False,
        "ladder": ranked,
    }, indent=2, ensure_ascii=False) + "\n")
    print(f"Wrote {len(ranked)} entries to {OUT}")


if __name__ == "__main__":
    main()
