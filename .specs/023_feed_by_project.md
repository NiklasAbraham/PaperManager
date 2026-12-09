# Feed by project — developer context

User guide: `docs/user-guide/paper-feed.md` ("Closeness to your projects"). Builds on `.specs/018_paper_feed.md`
(the feed), `.specs/019_vector_store.md` and `.specs/020_similar_search.md` (follow mode).

## What it adds

The feed ranks by a classifier over everything the user keeps (one number per paper). This adds a second,
plainer reading: how close a candidate is to the **whole library** and to **each project**, in the embedding
space the feed already uses. Same numbers on the page (`/feed`, `/feed/trending`) and in two MCP tools.

## Definition

For a candidate vector `x` and a group of library papers `G` (a project's papers, or the visible library):

- `closeness(x, G)` = mean of the `TOP_K = 3` highest cosines between `x` and the vectors of `G` (unit vectors,
  so a dot product). One near-duplicate does not make a project "close", and a large project is not favoured.
- `percentile` = the candidate's place (0 to 100, rounded down, so only the best candidate shows 100) among **all candidates scored in the same request** by
  `closeness` (ties share the lower place). Raw cosines of one embedding model sit in a narrow band that differs
  between projects, so the percentile is what is shown and compared across projects.
- A candidate the user owns (matched to a library paper by DOI or title, `feed/library.py::match_candidate`) never
  counts its own library paper as a neighbour.
- A project is scored only with at least `MIN_PAPERS = 3` papers that have a vector. Reference stubs
  (`TAGGED` `from-references`) are not members and not part of the library group.
- Membership and the library group respect the request user's visibility (`paper_visibility_clause`,
  `project_visibility_clause`), so nothing outside the user's own view enters a score.

Code: `backend/services/feed/projects.py` (pure numpy: `build_groups`, `score`, `percentile`, `read_pool`,
`find_project`), `library.project_members` (one Cypher query), `ranking.digest` (page), `project_feed.py` (MCP).
Chunked in 1,024 candidate rows per matrix product.

## HTTP

`GET /feed?project=<id|name>&sort=score|library` (`routers/feed.py`). Items gain

```
library_closeness: {closeness, percentile} | null
projects: [{id, name, closeness, percentile, nearest: {paper_id, title}}]     # best three by percentile; the chosen project first
```

and the response gains `projects: [{id, name, n_papers, embedded}]` (the choices of "Rank by") and `project`
(the id ranked by, or null), `sort` (`score`, `library` or `project`). `project` ranks by that project's
closeness, `sort=library` by the library's; papers already owned stay last either way. An unknown project, or one
under `MIN_PAPERS`, is a 404 with the reason. `/feed/trending` items carry the same two fields (its order stays
alphaXiv's). A failure of the project query only drops the extra: the digest still ranks and `projects` is empty.

## MCP (`tools/feed_tools.py`, read-only, no model call)

```
feed_for_project(project: str, days: int = 7, k: int = 10, include_rated: bool = False, include_owned: bool = False) -> JSON
feed_projects(days: int = 7, per_project: int = 3) -> JSON
```

The MCP process never loads the embedding model and has no in-process library index, so `project_feed.py` reads
the `library` and `feed` namespaces in follow mode (as `similar_search.py` does: `_library_store`, `_FollowFeed`,
`_feed_store`), the user's `config` and `label` rows through the read-only SQLite connection, and Neo4j for
membership and visibility. The pool is the feed's candidates published in the last `days` that pass the user's
sources and categories (`ranking._wanted`) and that the user has not labelled, minus papers already in the
library. With no categories chosen the pool is empty and the result says so (`note`). Results are compact JSON;
bad arguments or an unknown project give `{"error": ...}`, an index that cannot be read `{"available": false,
"reason": ...}`. `test_mcp_lean.py`'s budget ceiling went from 22,500 to 23,700 for these two definitions (about
800 characters) and `openalex_neighbors` (about 500).

## Frontend

`FeedRow.tsx` shows the chips ("Closer than", Library, the top projects, "of this window"; the tooltip has the
cosine and the nearest project paper); `Feed.tsx` has the "Rank by" select (What I keep, Closest to my library,
Project: …), options from the digest's `projects`; `Trending.tsx` gets the chips through `FeedRow`.

## Limits

- The percentile is relative to the window: with few candidates it is coarse, and 97% in a quiet week is not 97%
  in a busy one. The raw `closeness` is in the tooltip and in the MCP result for that reason.
- Closeness is the embedding model's reading of title and abstract (bge-small by default); a project of
  reference stubs or papers without abstracts is weak or not scored.
- Cost per request is `pool x papers in all projects x 384` multiply-adds (about a second for thousands of
  candidates and a library of thousands).

## Tests

`backend/tests/test_feed_projects.py` (core, `/feed` with `project` and `sort`, owned papers, query failure,
trending, the MCP service and tools on synthetic stores), `frontend/src/pages/Feed.test.tsx` (chips, Rank by).
