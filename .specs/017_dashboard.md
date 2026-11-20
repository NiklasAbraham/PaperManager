# Library dashboard and topic map — developer context

The unfiltered Library page opens with a stats strip and a 2D map of every embedded paper
("topic map"), clustered and labelled. Two endpoints on `backend/routers/stats.py` (prefix `/stats`).
Nothing is computed on the request path (except the first attribute read query), apart from the explorer's overlays ("Map explorer" below), which are one matrix product per request.

## Shape

```
backend/services/topic_map.py            layout, clustering, labels, caching, payload (pure functions + cache)
backend/routers/stats.py                 GET /stats/dashboard, GET /stats/topic-map
backend/services/map_explorer.py         overlays: kNN projection of feed candidates / pasted ideas onto the layout
backend/routers/map_explorer.py          GET /stats/topic-map/overlay/feed, POST /stats/topic-map/overlay/query
backend/scripts/topic_map_bench.py       bench + PNG check of the layout (EMB_DIR, --attrs, --png, --seeded, --limit)
frontend/src/components/dashboard/       Dashboard.tsx (variants), TopicMap.tsx (canvas), Pieces.tsx (stat tiles),
                                         useDashboardData.ts, api.ts, helpers.ts
```

"Library papers" = papers not tagged `from-references`; "reference papers" = tagged `from-references`.
Both honour `paper_visibility_clause` / `project_visibility_clause` (`db.queries.visibility`).

## GET /stats/dashboard

`total`, `references`, `added_7d`, `added_30d`, `added_weekly` (exactly 12 ISO weeks, Monday start,
oldest first, zeros filled), `reading` (`unread|reading|read` counts; null status = unread),
`top_topics` and `top_tags` (≤ 8; system tags such as `from-references` excluded), `projects` (visible,
≤ 6, most recent `last_added` first, each with `count`, `read`, `reading`).

## GET /stats/topic-map

Query `refs` (default 1; `refs=0` drops reference points: smaller payload, the frontend asks for it first).

```
{state: "ready"|"building"|"empty", computed_at, seconds, n, stale,
 points:   [{id, x, y, c, t, r, p, topic}],   x,y in [0,1] (4 decimals), c cluster, r=1 reference, p project indices
 clusters: [{id, label, color, x, y, size, library, muted}],
 projects: [{id, name, color, count}]}        visible only; projects with no papers on the map omitted
```

States: `building` = no layout yet (first request after install / update starts the build; the frontend polls every 4 s,
about two minutes); `empty` = no embedded papers (the dashboard hides the map).

## Layout algorithm

Input is the library namespace of the vector store (`services.vectorstore`, `.specs/019_vector_store.md`), so every
paper with an embedding is on the map, no second embedding pass. The model and the dimension are whatever the store
holds (384 or 768 or more); the layout records both (`model`, `dim`, next to `emb_saved_at`). The old export files
(`emb.npy` + `meta.json` from `semantic._export_legacy`) are only the fallback while the store is missing, empty or
stale, so `VECTOR_STORE_LEGACY_EXPORT=0` no longer breaks the map. The fingerprint of the vectors is
`<generation>@<updated_at>` of the store manifest (`_store_meta`, `_read_meta`); the build reads the store in follow
mode (`_load_vectors`), so the child process never competes with the backend's writer lock. A layout whose model or
dimension differs from the current vectors is stale and is rebuilt at once, not after the debounce interval
(`_space_changed`, `_needs_layout`). A layout from before the model was recorded is rebuilt once, at once, when it is stale against the store
(the first update after upgrading; seeded, so the map hardly moves; overlays answer `building` until then).

1. numpy-only UMAP-style layout: exact kNN (k = 15, chunked), fuzzy-graph weights, stochastic attract/repel
   optimisation (UMAP curve a=1.577, b=0.895), PCA init; 200 epochs fresh, 60 when seeded. `normalize_xy` to [0,1].
2. Clusters: deterministic k-means++ on the 2D layout, `k = clamp(round(sqrt(n)/5), 3, 8)`, ids ordered by size.
3. Labels (`label_clusters_info`): candidates are topics, tags, title bigrams and unigrams, scored by
   coverage x distinctiveness; topics/tags must cover ≥ 10 % of the cluster; tags in > 40 % of papers and system
   tags are banned; weak words ("model", "learning"...) are down-weighted; labels in a map are unique.
4. Junk: `junk_title` flags author lists, "et al." tails, statements ("Competing interests"), bare names. A
   cluster with ≥ 50 % junk titles is `muted`: label "Unparsed references", colour `#b4b2a9`, no palette slot
   (the others take the palette `#2a78d6 #eb6834 #1baf7a #eda100 #e87ba4 #008300 #6250d6 #e34948` by size rank).
5. Two label sets: admins see labels from all papers; non-admins labels from papers that are in no project only, so
   a label never leaks a hidden paper. Project colours are the same 8 hues offset by 3, stable per project
   (sorted id order).

## Caching and rebuilds

- `layout.json` under `TOPIC_MAP_DIR` (else `/data/topic_map`, else a temp dir). Loaded once per process.
- Stale = the layout's recorded embedding fingerprint (or its model / dimension) differs from the library vectors. The layout is rebuilt at
  most every `TOPIC_MAP_MIN_INTERVAL` s (default 1800) unless none exists or the paper count changed by > 5 %;
  meanwhile the old layout is served with `stale: true`.
- Layout builds and `derive` (cluster assignment + labels, ~7 s on 10k papers) run in a child process: a lazily
  created one-worker spawn `ProcessPoolExecutor`, `os.nice(10)`, one job at a time, so they never compete with
  requests for the GIL. A done-callback updates the cache. If the pool cannot start, a thread is used (warning logged).
  A failed job is not retried for 60 s.
- The child persists `layout.json` and `derived.json` (per-paper records + clusters, a few MB), so a restarted backend
  serves the map at once.
- Rebuilds are seeded (`seed_init`): papers already in the previous layout keep their coordinates as the start, new
  ones are placed near their neighbours, 60 epochs, so the map does not jump when a paper is added.
- Paper attributes (title, topics, tags, projects, created) come from one read query, refreshed in a background thread
  after `ATTR_TTL` = 120 s; labels are re-derived only when the attributes' content hash changed.
- The request path never derives: it serves the last derived result (even from older attributes) and returns
  `state: "building"` only when nothing has been derived yet.
- Per request only `build_payload` runs: drop hidden papers and projects, optionally drop references.

## Frontend

`Library.tsx` renders `<Dashboard variant onFilter title>` only on the unfiltered page (no query, no filters); with a
filter or query the normal result list shows. Variant from `?dash=` (`parseVariant`): `a` hero card, stats
left and map right (stats strip on top and scrolling on phones), `b` (default, chosen by Niklas 12 Nov 2026) stat tiles above a collapsible map card,
`c` stat cards floating over the map, `off` plain heading.
`useDashboardData` fetches both endpoints once per mount (5-min module cache), polls while `building`, hides on failure.
Clicks: reading bar -> `reading_status` filter, topic chip -> `topic`, project -> `project_id`; hovering a project lights
its papers on the map. `TopicMap` is a canvas: library papers big, references small and faint (toggle), cluster colours
and labels (collision-avoiding), hover = title, click = open paper, Ctrl/Cmd+wheel or pinch zoom (max 8x), drag pan,
"Reset zoom".

## Full page `/topic-map` (Explore → Topic map)

`frontend/src/pages/TopicMapPage.tsx` reuses `TopicMap.tsx` (extra props: `colorMode`, `checkedProjects`, `dotSize`, `dotOpacity`,
`showLabels`, `labelSize`, `refsVisible`, `highlightIds`, `yearRange`, `zoomButtons`, `apiRef`). Settings live in the URL
(`mapSettings.ts`: `color refs size op labels ls k proj y0 y1 q`, only non-defaults written; parse clamps garbage).
Colour modes: cluster, project, year (sequential), reading status, none. Points carry `yr` (publication year, else year added)
and `s` (reading status), read live from the attrs in `build_payload`, not from the derived snapshot.
`useTopicMapData(clusters)` fetches refs=0 then refs=1 and polls while `building`.

`GET /stats/topic-map?clusters=N` (clamped 2..16; UI offers 4..16): when N differs from the default k, `_variant` serves the
cached `derive(layout, attrs, N)` for the current (layout, attrs) key, else starts `_job_k` in the same child process pool and
returns `state: "building"` (or the previous variant, `stale`). One cache entry per N; label privacy is the same
(`labels_public` for non-admins). Beyond 8 clusters colours continue with `CLUSTER_COLORS_EXTRA`.

PNG export (`mapExport.ts`): `TopicMap`'s `apiRef.paintView` paints the view (no hover) into an offscreen canvas at 2x/4x on
white with title "PaperManager · Topic map · date" and the legend; `topic-map-YYYY-MM-DD.png`; "Copy image" uses ClipboardItem.
The Library card links to `/topic-map` (with `?proj=` when a project is hovered).

## Map explorer (overlays, select)

`/topic-map` is also an explorer: two overlays on the library's layout and a select tool. Optional and additive: without
the feed the feed layer is not offered, and a page that does not use the new controls behaves as before.

### Overlays: kNN projection

UMAP cannot place a new point without refitting, so `services/map_explorer.project_points` puts a point at the
similarity-weighted mean map position of its `k` (default 5, 1..20) nearest library papers whose cosine similarity is at
least `min_sim`. Default: derived from the library's vectors (`services.map_explorer.default_floor`: the 99th percentile of the cosine similarity between random pairs of library papers, so it suits any embedding model); `MAP_OVERLAY_MIN_SIM` or the `min_sim` parameter overrides it. No neighbour
above the floor: the point is not placed (and counted). Positions are an approximation and the UI and docs say so.

The library vectors and the layout's per-paper positions are joined once per (layout, store generation, update)
(`_base_context`, cached; the matrix is not copied per request). Neighbour candidates are the layout's papers that are
library papers (not `from-references`) and visible to the requesting user: `allowed_mask` takes
`topic_map.hidden_paper_ids(driver)` (the app's `paper_visibility_clause`, per request, never cached across users), so a
hidden paper never shapes a position, a neighbour list or a count. One matrix product per 512 overlay points runs on the
request path; there is no background job and nothing is stored.

State: `ready`; `building` when there is no layout yet, or it was made from other vectors than the current ones (another
model or dimension, or less than 90 % of the papers in common; a layout whose fingerprint equals the store's is always
fine, and one that is only a few papers behind is served with `stale: true`); `unavailable` when the library index or the
feed vectors are missing, stale or still being built. `building` and `unavailable` carry a `reason` and no positions.

```
GET  /stats/topic-map/overlay/feed?days=7&k=5&min_sim=&min_score=0      (404 when PAPER_FEED is off, as the other feed routes)
  -> {state, stale, days, k, min_sim, min_score, scoring: {mode, applied, note}, candidates, placed, not_placed, truncated,
      points: [{id, x, y, t, a, d, s, u, lib, sc, nn}]}
POST /stats/topic-map/overlay/query   {text (20..20000), k=5 (1..20), top=10 (1..20), min_sim?}
  -> {state, stale, placed, x?, y?, k, min_sim, mode: document|query, neighbours: [{id, score, x, y, title, year, status}], reason?}
```

* Feed: candidates of the `feed` namespace published in the last `days` days (vector-store filter on `published`), minus
  the ones the user dismissed or disliked, newest first, at most 5,000 (`truncated` counts the rest). `lib` is the
  library paper id when the candidate is already owned (`similar_search._visible_index` + `feed.library.match_candidate`),
  `nn` the nearest library paper (the frontend tints the marker with its colour). `min_score > 0` calls
  `feed.ranking.digest(..., with_neighbours=False)` for the user's scores; in `newest` mode (nothing rated yet) or on an
  error it is ignored and `scoring.note` says so; with a floor only candidates of the user's digest are returned (the
  digest applies the user's sources and categories).
* Query: embedded by `services.conferences.embedder.embed_search_text` (a paragraph as a document, a short phrase as a
  query, like `/search/similar`; the existing model, never a second one, never loaded in a request: `state: unavailable`
  while it is loading). The text is never stored or logged; the 422 for a bad length is Pydantic's, as for
  `/search/similar`.

### Frontend

```
components/dashboard/TopicMap.tsx       + overlay (diamonds, stars + lines), selection ring, lasso / box, FeedCard
components/dashboard/lasso.ts           point-in-polygon, rectangles, path simplifying, selection merge (pure)
components/dashboard/overlay.ts         marker colours, shapes, hit-testing, idea objects (pure)
components/dashboard/explorerSettings.ts  URL keys feed, fd, fs (separate from mapSettings.ts, which is unchanged)
components/dashboard/explorerApi.ts     overlay fetchers, selection actions (project, tag, BibTeX), CONFIRM_ABOVE = 50
components/dashboard/useExplorer.ts     useFeedEnabled (GET /feed/status), useFeedOverlay (polls while building)
components/dashboard/ExplorerPanels.tsx FeedLayerSection, IdeaSection
components/dashboard/SelectionPanel.tsx count, clusters, list (200 + more), actions with confirmation above 50
components/dashboard/selection.ts       pure helpers of the panel
```

Feed layer toggle: hidden unless `GET /feed/status` says enabled; a `feed=1` link without the feed does nothing. Ideas
(max 5) and the selection live in component state only (never in the URL, never on the server; an idea keeps a 80-character
preview, not the text). The select tool uses pointer events (touch included, `touch-action: none` while on); the polygon is
tested against the screen positions of the visible library dots (not references, not dots dimmed by the title highlight)
and the feed markers. Selection panel actions use the existing endpoints: `POST /projects/{id}/papers` and
`POST /papers/{id}/tags` per paper (six at a time), `POST /projects` for a new project, and the new `POST /export/bibtex`
(`routers/export.py`, `{ids}` up to 5,000, `paper_visibility_clause`, skips ids the caller may not see). "Ask the chat
about this group" navigates to `/knowledge` with `state: {attach: [{id, title, year}]}` (router state, not a query
parameter: no URL length limit, nothing in the address bar; `KnowledgeChat` seeds its attached papers from it); the chat
takes 20 papers, so the 20 closest to the group's middle are sent. PNG export paints overlays and the selection too
(`ExportOptions.note` names the symbols).

## Tests

`backend/tests/test_map_explorer_projection.py` (kNN projection, floor, mask, chunking, dimensions),
`test_map_explorer_overlay.py` (feed layer and query star through the router: placement, not-placed counts, days, dismissed,
scores, feed off -> 404 with no feed store touched, two users, stale / building states, 768-d vectors, validation, nothing
persisted or logged), `test_map_explorer_export.py` (BibTeX by ids), `test_topic_map_store.py` (store as the vector source,
fallback, model / dimension in the layout), helpers in `map_explorer_helpers.py`. Frontend: `lasso.test.ts`, `overlay.test.ts`,
`explorerSettings.test.ts`, `TopicMap.explorer.test.tsx` (canvas engine against a recording 2D context), `SelectionPanel.test.tsx`,
`pages/TopicMapPage.test.tsx`.

`backend/tests/test_topic_map.py` (layout, clustering, labels, junk, seeding, payload visibility; pure, no DB),
`backend/tests/test_stats_dashboard.py` (dashboard aggregation), `frontend/src/components/dashboard/*.test.ts(x)`.
Run: `cd backend && env -u NEO4J_URI python -m pytest -q tests/test_topic_map.py tests/test_stats_dashboard.py`
(never point `NEO4J_URI` at production) and `cd frontend && NODE_ENV=test npx vitest run src/components/dashboard`.
