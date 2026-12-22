# Private collections: closeness to texts you wrote — developer context

User guide: `docs/user-guide/paper-feed.md` ("Private collections"). Builds on `.specs/023_feed_by_project.md`.

## Why

A project's papers make a broad reference (a thesis project holds hundreds of papers on many themes), so the
percentile of a candidate against it says little. A collection is a second, narrower reference written by hand:
`K` short texts, each one topic, several variants per topic. The texts are private; the repository holds only the
code and ignores the folder.

## Definition (`backend/services/feed/collections.py`)

- Folder `backend/collections/<slug>/` (git-ignored; `COLLECTIONS_DIR` overrides): `*.txt` snippets (line 1 title,
  then the text; embedded as `title\ntext`, the format of `semantic.paper_text`, with the library embedding model,
  document mode, 256 tokens, so a snippet should stay under about 160 words), optional `collection.json`
  `{name, quantile, min_fraction}`. Fewer than `MIN_SNIPPETS = 3` texts: not a collection.
- Snippet vectors are cached in `<slug>/.vectors-<hash>.npz`, keyed by the texts and the model's space key.
- Threshold per snippet `tau_k` = the `quantile` (default 0.95) of the cosines between snippet `k` and a sample of up
  to 20,000 stored feed vectors (`FeedStore.sample_embeddings`; reused for an hour, thresholds rebuilt when the
  sample's size class, the texts or the model change). It does not depend on the window asked for.
- A candidate **hits** snippet `k` when `cos >= tau_k`; **member** when `hits >= floor(min_fraction * K) + 1`
  (strictly more than half by default). Order: hits, then the mean of `cos - tau_k`. `reference_rate` is the share of
  the calibration sample that qualifies (shown by the API as `collections[].reference_rate`).
- Fewer than `REFERENCE_MIN = 200` embedded feed papers: `CollectionUnavailable` (409 when asked for by name, skipped
  with a log line otherwise).

## HTTP

`GET /feed?collection=<slug>&members_only=true|false`: only the members (or everybody with `members_only=false`),
ranked by the collection; overrides `project`, `sort` and the user's minimum score. Response gains `collection`,
`collections: [{slug, name, snippets, quantile, needed, reference_rate}]` and `sort: "collection"`. Every item
carries `collections: [{slug, name, hits, of, member, margin, nearest}]` (`nearest` is the title of the snippet the
paper is closest to relative to its threshold). Unknown slug: 404; not calibratable: 409. Items that were never
scored by a collection (a collection that fails) just have no entry; the digest is never broken by one.

## Frontend

`Feed.tsx` adds "Collection: <name> (members only)" to "Rank by"; `FeedRow.tsx` adds a chip `<name> hits/of` on
member rows.

## Checking a collection

`scripts/collection_report.py <slug> --project <name>`: separation of the snippets (mean pairwise cosine, nearest
other), the share of the feed that qualifies at several quantiles, and the share of a library project's papers that
qualify against the rest of the library (a proxy for precision: it cannot tell a generic neighbour from a
topical one).

## Limits

- Snippets of one field share a large common component, so a generic paper of the field (say a molecular diffusion
  paper) can hit most snippets; raising `quantile` is the lever. Centring on the feed mean or removing top
  principal components did not help on the project-versus-rest check.
- The hit counts are correlated (variants of one topic hit together), so "more than half" means "close to the
  majority of the collection's topics and variants", not independent evidence.
- Thresholds are relative to the stored feed (its categories and retention), so the same collection reads
  differently on another instance.

## Tests

`backend/tests/test_feed_collections.py` (synthetic folder and feed; also asserts the folder is ignored by git).
