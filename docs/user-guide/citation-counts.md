# Citation counts

Every paper shows how often it is cited: on its card in the library, and in the detail sidebar under
**Citations**, together with citations per year (the count divided by the paper's age, so a 2024 preprint
and a 2012 classic can be compared) and where the number comes from and when. The library can be
sorted by **Citations**, and the MCP tool `get_paper_detail` returns the count, so Claude can weigh papers by it.

## Where the numbers come from

PaperManager looks the counts up itself, in the background, from two open services:

* **OpenAlex** for papers with a DOI (50 papers per request).
* **Semantic Scholar** for arXiv preprints and for DOIs OpenAlex does not know. For an arXiv paper both are
  asked and the larger count is kept: OpenAlex often lists the preprint and the published version as two
  works, so its preprint count is too low, while Semantic Scholar merges the versions.
* Papers **without a DOI** are matched by title on Semantic Scholar, and only accepted when the title
  matches almost exactly, has at least four words and the year differs by at most one. Books, lecture
  decks and news articles are not searched by title.

A count is accepted only when the title the service returns matches the title in your library, so a
wrong DOI does not give a paper someone else's count. The two services count differently (Semantic
Scholar is usually higher), which is why the sidebar names the source.

## When counts appear and refresh

* A new paper gets its count within about a minute of being added.
* Every paper is looked up again after 30 days, so the counts stay current.
* The first passes after an update fill the papers with a DOI within a few hours (3,000 per hourly pass);
  papers without a DOI follow more slowly, at most 100 title searches per pass, because Semantic Scholar
  limits anonymous requests.

Nothing is needed to switch it on. Settings (environment of the backend):

| Variable | Default | Meaning |
|---|---|---|
| `CITATION_COUNTS` | `1` | `0` turns the background lookups off |
| `CITATION_REFRESH_MINUTES` | `60` | time between passes |
| `CITATION_STALE_DAYS` | `30` | a count older than this is looked up again |
| `CITATION_PASS_LIMIT` | `3000` | papers per pass |
| `CITATION_TITLE_SEARCH` | `1` | `0`: papers without a DOI are not searched by title |
| `CITATION_TITLE_LIMIT` | `100` | title searches per pass (a pass also stops searching at the first rate-limit failure) |
| `OPENALEX_API_KEY` | empty | a free OpenAlex key ($1 of usage a day instead of a shared $0.10) |
| `SEMANTIC_SCHOLAR_API_KEY` | empty | larger batches and fewer rate limits at Semantic Scholar |

OpenAlex charges against a daily usage budget: one lookup of 50 DOIs costs $0.0001, so counting a
library of 8,000 DOIs costs about two cents and fits the free budget without a key.

## Running it by hand (admins)

Inside the backend container:

```bash
python scripts/backfill_citations.py                          # dry run of the papers that are due
python scripts/backfill_citations.py --apply --title-search   # write them, papers without a DOI too
python scripts/backfill_citations.py --apply --all            # refresh every paper now
```

Or `POST /backfill/citations` with `{"dry_run": false}` (at most 3,000 papers per request), and
`GET /backfill/citations` for how many papers have a count and what the last background pass did.

## Privacy

Only DOIs, and the titles of papers without a DOI, are sent to OpenAlex and Semantic Scholar. Nothing
else about your library leaves the instance.
