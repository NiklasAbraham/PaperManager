# Project wiki — developer context

Every project can have a wiki in the spirit of Karpathy's "LLM wiki": the model compiles the
project's papers once into a set of linked markdown pages and keeps them up to date, so
questions start from compiled knowledge instead of re-reading the papers each time. The raw
sources (papers, their summaries, claims, notes and highlights) stay read-only; the wiki is the
model's, except where a person edits a page by hand.

Pages: `index` (written by code), `overview` (the entry page), one `concept` page per key
concept, and `log` (written by code, newest first). Pages link to each other with `[[slug]]` /
`[[slug|text]]` and cite papers as ordinary links `[Ho et al. 2020](/paper/<id>)`.

## Shape

```
backend/db/queries/wiki.py         Wiki, WikiPage, WikiInbox nodes; pending papers; sweeper query
backend/services/wiki/
  markdown.py    slugs, P-label citations, wikilinks, index, log, Obsidian vault zip (pure)
  pipeline.py    run_wiki(project_id): inbox items, then paper batches -> plan -> pages -> log; index
  jobs.py        one job per project, 2 at once; recover_interrupted(); the WIKI_AUTO sweeper
  context.py     wiki pages as chat context for an @project: mention
backend/routers/wiki.py            /projects/{id}/wiki/*
prompts/wiki_plan.txt, wiki_page.txt
frontend/src/pages/ProjectWiki.tsx /projects/:id/wiki and /projects/:id/wiki/:slug
frontend/src/components/wiki/      WikiMarkdown (wikilinks -> router links), SaveToWiki ("→ wiki")
frontend/src/api/wiki.ts
```

## Storage (Neo4j)

```
(:Project)-[:HAS_WIKI]->(w:Wiki {id, project_id, owner, model, status, stage, progress, message,
                                 error, created_at, updated_at, started_at, finished_at})
(w)-[:HAS_PAGE]->(pg:WikiPage {id, project_id, slug, kind, title, summary, markdown,
                               previous_markdown, human_edited_at, edited_by, created_at, updated_at})
(pg)-[:CITES_PAPER]->(:Paper)      rewritten on every save from the page's paper links
(pg)-[:LINKS_TO]->(:WikiPage)      from its [[wikilinks]]; recomputed for all pages after a job
(w)-[:INGESTED {at}]->(:Paper)     papers compiled in; the rest are "pending"
(w)-[:HAS_INBOX]->(:WikiInbox {id, title, markdown, origin, origin_id, by, created_at})
```

Constraints `wiki_page_id` (unique id) and `wiki_page_slug` (unique `(project_id, slug)`).
`status` ∈ `idle | queued | running | done | failed | cancelled | interrupted`. Deleting a project
deletes its wiki (`routers/projects.py` calls `delete_wiki`). `previous_markdown` holds the text
the last save replaced; restore swaps the two.

## Pipeline (`services/wiki/pipeline.py`)

`run_wiki(project_id, rebuild=False, manual=True)` runs as the wiki's `owner` (visibility and AI
keys) inside `usage_context(feature="wiki")`. It works until nothing is left:

1. **Inbox first.** Each filed chat answer or report becomes source `[A]`; its paper links become
   `[P#]` labels. The plan picks the concept pages it belongs to (a new page named after it when
   the plan returns none). The overview is not rewritten for a filed answer.
2. **Then pending papers**, `BATCH_SIZE` (6) at a time, oldest publication year first. Reference
   stubs (`from-references`) are skipped. The sweeper (`manual=False`) waits 30 minutes for a
   paper without a summary, like the concept map.
   - **Plan** (one JSON call, `wiki_plan.txt`): the page list, the new sources and up to 60 names
     from the project's concept map; returns at most 6 concept pages to update or create, each
     with its source labels. `normalise_plan` drops unknown labels, reserved slugs
     (index / overview / log) and duplicates, and maps a title onto an existing slug.
   - **Pages** (one call each, `wiki_page.txt`): the current page with its paper links turned into
     `[P#]` labels, the evidence blocks of its sources (`reports.retrieval.format_source`: summary,
     claims, note, highlights, abstract), the other pages to link. The model returns the whole
     page; labels become links again (`Citations.to_links`), unknown labels are dropped. The model
     never sees a paper id. The overview is rewritten with every batch.
   - **Log**: an entry (papers in, pages touched, new ones marked) is prepended by code.
   - The batch is marked `INGESTED`.
3. **Index** is rewritten from the page list by code; `LINKS_TO` is recomputed.

**Hand edits.** `PUT .../pages/{slug}` sets `human_edited_at`; an LLM save leaves it alone, so the
mark stays. When such a page is updated, the prompt says a person edited it and that their wording
and claims must stay. Index and log are not editable (409). Edits are refused while a job runs.

**Rebuild** (`rebuild=true`) deletes every page that was not edited by hand (the log stays),
clears `INGESTED`, then compiles every paper again.

Cancel sets a flag checked before every model call (`status = cancelled`). A restart marks running
jobs `interrupted` (`jobs.recover_interrupted`); the sweeper resumes those, and leaves `failed`
and `cancelled` wikis to a manual Update.

## Auto-update (`WIKI_AUTO`, default on)

Every 10 minutes the sweeper starts a job for each wiki that is `idle / done / interrupted` and
has inbox items or ready, uncompiled papers. Only projects whose wiki was built once take part:
nothing is spent on a project until someone presses **Build wiki**. The person who presses Build
(or Update / Rebuild) becomes the owner; background updates use their model choice and keys.

## Chat (`services/wiki/context.py`)

An `@project:` mention in the knowledge chat also looks up the wiki of each visible project whose
name matches (as the mention's paper query does). The block lists every page (title, summary),
then the overview and the concept pages that best match the question, in full, up to 24,000
characters. It is appended to the system prompt as "Project wiki (compiled knowledge)"
(`services/ai._wiki_section`, every model path) and shown as a scope row in the tool trace.

## API (`routers/wiki.py`)

| Method | Path | Body | Returns |
|---|---|---|---|
| GET | `/projects/{id}/wiki` | | `{"wiki": state \| null, "pages": [page summary], "pending", "running", "can_edit", "auto", "models", "default_model"}` |
| GET | `/projects/{id}/wiki/pages/{slug}` | | page summary + `markdown`, `papers` [{id, title, year}], `backlinks` [{slug, title}] |
| PUT | `/projects/{id}/wiki/pages/{slug}` | `{"markdown"}` | the page (409 for index / log or while a job runs) |
| POST | `/projects/{id}/wiki/pages/{slug}/restore` | | the page (409 without a previous version) |
| POST | `/projects/{id}/wiki/build` | `{"model": "fast", "rebuild": false}` | 202, as GET (409 while running) |
| POST | `/projects/{id}/wiki/cancel` | | as GET |
| POST | `/projects/{id}/wiki/inbox` | `{"title", "markdown", "origin": "chat" \| "report", "origin_id"}` | 202 `{"id", "project_id", "project_name", "started"}` (409 without a wiki) |
| GET | `/projects/{id}/wiki/export` | | zip: `<project>-wiki/index.md, overview.md, log.md, concepts/*.md` with YAML front matter; paper links absolute (`FRONTEND_URL`) |

Page summary: `slug, kind, title, summary, updated_at, created_at, human_edited_at, edited_by,
has_previous, source_count`. Reading needs project visibility; changing (build, edit, restore,
cancel, inbox) is refused with 403 for members with the `read` role.

## Frontend

- `/projects/:id/wiki[/:slug]` (`ProjectWiki.tsx`): page list (index, overview, concepts, log;
  ✎ marks hand-edited pages), the page with its cited papers and backlinks, Edit / Undo last
  change, Update (n new) / Rebuild / Stop with a model choice, ↓ Obsidian vault. Polls every 3 s
  while a job runs. Links to pages that do not exist yet render muted.
- Projects page: a **Wiki** button next to Concept map.
- Knowledge chat: **→ wiki** under each answer; report view: **→ wiki** on a finished report
  (defaults to the report's project). Both pick a project and post to the inbox.

## Tests

`tests/test_wiki_markdown.py` (helpers, plan normalisation, vault zip) and
`tests/test_wiki_pipeline.py` (query layer, evidence and model replaced: build, hand edits,
filing in, rebuild, cancel, failure). Frontend: `components/wiki/WikiMarkdown.test.tsx`,
`pages/ProjectWiki.test.tsx`.
