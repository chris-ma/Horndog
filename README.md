# Billionaire Relationship Ladder

A static dashboard that ranks the world's richest people by **publicly documented** spouses and partners.

## How it works

| Piece | What it does |
|---|---|
| `index.html` | The dashboard: ladder, KPIs, search/sort, sources on every row. No build step. |
| `data/ladder.json` | The ranked data the page reads. |
| `data/watchlist.json` | Named people to always include (by English Wikipedia title). |
| `scripts/update.py` | Queries Wikidata for everyone with a recorded net worth of $1B+ plus the watchlist, and counts spouses (P26) and unmarried partners (P451). Stdlib only. |
| `.github/workflows/daily-refresh.yml` | Runs the script daily at 06:17 AEST (07:17 AEDT) and commits any changes. |

**Score** = distinct spouses + unmarried partners on Wikidata. Tiebreaks: children, then net worth.
Nothing is estimated or inferred. If Wikidata doesn't record it with a source, it isn't counted.

## Run locally

```bash
python scripts/update.py          # needs access to query.wikidata.org
python -m http.server             # then open http://localhost:8000
```

## Hosting

Turn on GitHub Pages: Settings → Pages → deploy from branch, root folder.
