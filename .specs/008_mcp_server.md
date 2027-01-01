# MCP Server

PaperManager ships an MCP (Model Context Protocol) server at `backend/mcp_server.py` that lets Claude Desktop interact with your library directly.

---

## Setup

### Configure Claude Desktop

Add to `~/.claude/claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "paperManager": {
      "command": "/path/to/conda/envs/papermanager/bin/python",
      "args": ["/path/to/PaperManager/backend/mcp_server.py"]
    }
  }
}
```

The MCP server runs as a separate process from the FastAPI backend and communicates via stdio. It shares the same `db/queries/` and `services/` layer — no HTTP overhead.

**Requirements:** Neo4j must be reachable (same `NEO4J_*` env vars from `.env`). Anthropic API key must be set for AI tools.

---

## Available Tools

### Paper Search & Retrieval

| Tool | Description |
|---|---|
| `search_papers` | Search by keyword, tag, topic, project, person, year range, reading_status, or bookmark; short rows, `limit` |
| `get_paper_detail` | Full paper metadata including reading_status, rating, bookmarked, venue, citation_count (+ `citation_count_source`, `citation_count_updated_at`; `.specs/022_citation_counts.md`) |
| `get_paper_concepts` | Concepts detected on the paper's PDF pages, with any generated visualisation spec |
| `get_random_paper` | Random paper (optionally filtered by reading_status) |

### Reading the library (no model calls)

`tools/library_tools.py`. Read-only tools for a client that does its own reading — Claude Code
over a research repository — so the library acts as a database. None of them calls a language
model, so they cost nothing on the PaperManager side. Every result carries `paper_id`, `title`
and `url` (the frontend's `/paper/<id>`) so a client UI can show which papers entered a
conversation. Results stay under ~31 KB: Claude Code moves larger MCP results into a file.

| Tool | Description |
|---|---|
| `library_lookup` | Batch existence check before adding cited papers: up to 200 `dois` and/or `titles` (paired by index) in two Cypher queries. Match by normalised DOI (arXiv forms one id, bioRxiv versions dropped), else normalised title (`[a-z0-9]` only, markup stripped) exactly, else on its first 45 characters; `kind` says which. Per item only id, title, DOI, year, projects, `reference_stub`, `has_text`, `url` (a list with `duplicates` when several papers match); `project` adds `in_project`. Compact JSON, about 350 bytes per found item. Logic in `services/library_lookup.py` |
| `library_add` | Batch add of a reference list in one call: `path` (absolute path of a report's `papers.json`, a list or `{"papers": [...]}`) or `papers` inline, up to 200 entries with `title` and optionally `doi`, `arxiv`, `paperId`, `year`, `venue`, `abstract`, `document_type`, `published_date`, `authors` (list of full names). Confirms given `paperId`s, runs `library_lookup` on the rest, creates the missing papers (metadata only), dedupes within the batch (`same_as`), MERGEs every paper into `project` (must exist), and rewrites the file with `paperId`, `url`, `status` (`present` / `added`). `dry_run` writes nothing. Logic in `services/library_add.py` |
| `library_search` | One query across metadata, notes, highlights and their comments, claims and extracted full text; each hit says where it matched, with snippets. `project` filters by project name or id. Hybrid: query vector from the backend's `POST /conferences/embed` |
| `get_paper_context` | Metadata, authors, tags, topics, projects, the note (own text split from saved chat answers), every highlight with page, colour and comment, claims, `text_chars` |
| `read_paper_text` | Extracted full text, 30 000 characters per call from `offset`; page with `next_offset` |
| `find_in_paper` | Passages in one paper's text for a phrase, else ranked by how many query words co-occur; returns offsets for `read_paper_text` |
| `list_highlights` | Highlights, filterable by project, paper or text; 40 by default, texts cut at 800 characters (`truncated`) |
| `list_notes` | Notes, filterable by project or text; own text in full, saved answers only counted |
| `list_followups` | Highlights whose comment is a question or request to Claude (comment contains `?` or a cue word: explain, get, need, find, check, add, give me, please, what, why, how, is it, did they, slides, show me, tell me, look up, summarise, compare, derive, clarify; whole words; descriptive tags do not match), newest first, with `answered` read from `<!-- followup:<annotation_id> -->` markers in the note. `paper_id` / `project` filter, `unanswered_only` (default true), `limit`. Logic in `services/followups.py` |
| `answer_followups` | Writes answers to highlight follow-ups back onto the paper: `answers` = list of `{annotation_id?, question?, answer}`. Appends ONE block `**Claude (<date>):** Follow-ups` (the saved-answer format) to the note with one `### ` section per answer (quoted highlight, page, the user's comment in italics, the answer), each led by `<!-- followup:<id> -->`; an annotation answered before is replaced in place. Text above the first separator is never touched. **After answering highlight follow-ups, call this, every time.** Returns `url`, `answered`, `replaced`, `unknown_annotations` |

A paper note is the user's own text followed by chat answers the frontend saved below it
(`---` / `**Claude (date):**`); the library tools return the two separately.

### Outside the library, and full text without a PDF

| Tool | Description |
|---|---|
| `openalex_search` | Keyword search over OpenAlex (`tools/openalex_tools.py`, `services/openalex_search.py`), best match first, `year` as `2024` or `2020-2024`, `limit` 1 to 50. Per work: title, up to 8 authors with `author_count`, year, DOI, OpenAlex id, citations, open-access URL, `in_library` (with the paper's id and `url` when held). Adds nothing |
| `openalex_neighbors` | Works citing (`direction="citing"`) or cited by (`"references"`, default) a DOI or OpenAlex W id, paged (`limit` 1 to 100); `second_seed` intersects the two sets (`services/openalex_neighbors.py`). External records only: check membership with `library_lookup` |
| `europepmc_full_text` | Full text for up to 20 papers that have **neither stored text nor a PDF** (`tools/europepmc_tools.py`, `services/europepmc_text.py`). By DOI, open-access records only, title checked against the library's. The JATS XML becomes plain text in `raw_text`, with `text_source="europepmc"`, `text_source_id`, `text_license`, `text_fetched_at`; `updated_at` is not touched. Per paper a `status`: `added`, `would_add` (`dry_run`), `has_text`, `has_pdf`, `no_doi`, `not_found`, `not_open`, `title_mismatch`, `no_body`, `changed`, `missing`, `error`. No key, no model call |

Europe PMC text never replaces text that is there. A PDF uploaded later replaces it and removes
the four `text_*` properties (`services/stored_text.PROVENANCE`; `routers/papers.py`), and a
merge carries them only together with the text they describe (`services/paper_merge.py`).
Figures and page numbers do not exist for such a paper, so PDF highlights and figure tools stay
unavailable. Coverage on a random sample of 40 papers without text or PDF (1 January 2027): 6
could be filled.

### Paper Interaction

| Tool | Description |
|---|---|
| `chat_with_paper` | Ask a question about a paper's content. Calls the Anthropic API (or LiteLLM) with the configured key — billed per token; prefer `read_paper_text` from a client that is itself a model |
| `add_note` | Write or update a paper's markdown note |
| `get_note` | Read a paper's markdown note |
| `tag_paper_with` | Add a tag to a paper |
| `add_topic` | Link a research topic to a paper |
| `link_person_to_paper` | Link a person with a role |
| `set_reading_status` | Set reading_status: `unread` / `reading` / `read` |
| `rate_paper` | Rate a paper 1–5 stars |
| `bookmark_paper` | Bookmark or un-bookmark a paper |

### Library Management

| Tool | Description |
|---|---|
| `add_paper_metadata` | Add a paper by metadata (no PDF) |
| `upload_pdf` | Add a paper with its PDF (path, URL, arXiv id or DOI). **Returns at once** with `{job_id, status, paper_id?, poll_with: "upload_status"}`; the ingest runs in the background. `wait=True` blocks as before |
| `upload_status` | `job_ids` and/or `recent=N`: status (queued / running / done / failed), stage, `paper_id`, `url`, `has_text`, `error`, `elapsed_s` per job. Poll every 20-30 s, never block |
| `list_tags` | All tags with counts |
| `list_topics` | All topics with counts |

### Maintenance (`tools/maintenance_tools.py`)

Write tools preview by default: `merge_papers` runs with `dry_run=true`, `delete_paper` needs
`confirm=true`.

| Tool | Description |
|---|---|
| `find_duplicates` | Duplicate groups from `services/duplicate_scan.py` (keeper + papers to merge into it), optionally by class; papers carrying another paper's DOI |
| `merge_papers` | `services/paper_merge.py`: merge `remove_ids` into `keep_id` without losing notes, highlights, links or the PDF; `dry_run` reports only |
| `update_paper_metadata` | Correct title, year, venue, DOI, abstract, date, type; `authors` replaces the author list (placeholders dropped, orphaned people removed) |
| `regenerate_summary` | Re-run the summary on the stored full text (LiteLLM summary model) |
| `delete_paper` | `services/paper_delete.py` (shared with `DELETE /papers/{id}`): paper, note, highlights, claims, figures, PDF to Drive trash; preview unless `confirm=true` |

### Conferences (`tools/conference_tools.py`)

Read-only, over the datasets of the conference explorer (`.specs/011_conferences.md`). A
conference not loaded returns an error naming its state rather than starting a download.

| Tool | Description |
|---|---|
| `list_conferences` | Conference-years with state, paper and institution counts (`only_loaded`) |
| `conference_topic` | `store.topic`: top-k papers closest to a query, counted per institution (academia / industry), area mix, closest papers with `library_paper_id`. `conference="all"`: `search.topic` over every loaded conference (k defaults to 300): per-conference count and rate per 1,000, trend per series, pooled institutions with per-conference counts |
| `conference_institution` | Best name match, then `store.institution_detail`: rank, papers, fractional, area mix with the conference share, collaborators, authors, papers |
| `conference_search_papers` | `search.search_papers`: title matches (`title_match`: exact, prefix, phrase, words, most words) then closest by meaning, each with conference; `series`, `year_min`, `year_max` filters |
| `conference_search_author` | `search.search_authors`: name matches with papers (capped by `papers`), per-conference counts, institutions, co-author count, `possible_identities` when the papers split into groups sharing no institution or co-author |
| `feed_for_project` | `project_feed.project_feed`: the new feed papers (last `days`, default 7, at most 30) closest to one project (id, name or the one name containing the text), best `k` (default 10, at most 50) first. Per hit `closeness` (mean cosine to the project's three nearest papers), `percentile` (0 to 100 among the window), `library_closeness` / `library_percentile`, `nearest_in_project` with url, and `in_library` when owned. Left out: papers in the library, papers the user rated (`include_rated`, `include_owned` bring them back). Read-only, no model call; `.specs/023_feed_by_project.md` |
| `feed_projects` | `project_feed.projects_overview`: every visible project with its `per_project` (default 3) closest new papers, and `library` with the closest to the whole library. A project with fewer than three papers that have a vector is listed with a `note` and no hits |

`library_paper_id` comes from `routers.conferences.library_titles()` for the MCP default user.

### People & Projects

| Tool | Description |
|---|---|
| `list_people` | All people |
| `get_person_papers` | Papers associated with a person |
| `add_person` | Create a person node |
| `list_projects` | List all projects |
| `list_project_papers` | Papers in a project |
| `add_to_project` | Add a paper to a project (id or name); says `linked` / `already`, errors when either is missing |
| `create_project` | Create a new project |

---

## What every chat pays (`tools/_compact.py`)

Every Claude Code session starts its own `python mcp_server.py` (the desk: `docker exec -i
papermanager-app-1 python mcp_server.py`, `ENABLE_TOOL_SEARCH=false`), so startup time and the
tool definitions are paid per session, and results are read on every turn.

- **Startup.** `services.ai` (anthropic + openai SDKs, ~2 s), `pypdf`, torch and transformers are
  imported inside the tools that need them; `import mcp_server` takes ~2 s instead of 3.9 s.
  `tests/test_mcp_lean.py` fails if one of them is imported at startup again.
- **Definitions.** `tidy(mcp)` runs after registration: `inspect.cleandoc` on every description
  (Python 3.11 keeps docstring indentation) and pydantic's `title` dropped from every parameter
  schema (arguments are validated by the pydantic model, not by the advertised schema; `anyOf`
  with `null` is kept). The long docstrings are written tersely. 42 tools: 8,723 → 7,295 tokens
  (22,980 → 17,890 characters); the test keeps them under 18,500 characters and checks that the
  usage guidance (bioRxiv note, `dry_run`, `create_project`, `confirm`, ...) is still there.
- **`PAPERMANAGER_MCP_EXCLUDE`** (comma list, opt-in, default empty) removes tools from the
  listing for a client that never calls them.
- **Results.** The read tools (`library_search`, `get_paper_context`, `read_paper_text`,
  `find_in_paper`, `list_highlights`, `list_notes`, `search_papers`, `get_paper_detail`,
  `list_projects`, `list_project_papers`) are registered with `json_tool`: one compact JSON text
  block (FastMCP would send `indent=2` plus a structured copy). Same keys; `library_search`
  ~24 % fewer tokens.
- **`search_papers`** returns short rows (`id`, `title`, `year`, `venue`, `doi`, `document_type`,
  `reading_status`, `authors[:5]`, `matched_in`, `reference_stub`, `url`; no summary or abstract)
  and takes `limit` (default 20, max 100): a query result went from 131 KB / 37k tokens to 8 KB.
- **`list_highlights`** defaults to 40 highlights and cuts texts over 800 characters
  (`truncated: true`); `get_paper_context` keeps them whole.
- **`add_to_project`** takes a project id or exact name (case-insensitive), MERGEs, and returns
  `linked: "linked" | "already"`, or `status: "error"` when the paper or the project is not found
  (or not visible to the user); before, a wrong id returned `status: "ok"` and linked nothing.
- **Semantic search** (`library_search` hybrid mode, the conference tools) gets its query vectors
  from the backend, which has bge-small loaded: `mcp_server.py` sets `PM_EMBED_URL`
  (`http://127.0.0.1:8000/conferences/embed`), `semantic.ensure_loaded()` then only reads
  `emb.npy`, and `embedder.embed_query` posts the query text (instruction prefix added by
  `query_text()`) with a token for the default user. A 404 (backend not restarted since),
  503 (model still loading), timeout (2 s) or a vector for another model makes it load the model
  locally as before; that process then stays local. Measured on the production library: first
  search of a session 8.0 s → 0.7 s, the MCP process stays at ~210 MB instead of +300 MB for
  torch and the model. The model loads from the local cache first (`local_files_only`), online
  only for the first download. (`.specs/012_search.md` still says the MCP loads the model; it
  was being edited by another session when this landed.)

## Architecture Note

`tools/upload_tools.py` exposes `upload_pdf(source, project="", wait=False)` and
`upload_status(job_ids=[], recent=0)`. An ingest (Docling text, summary, claims, figures) takes
2+ minutes, longer than an agent harness tolerates for one MCP call, so `upload_pdf` returns at
once: it validates the source and project, hashes a local file (sha256) and looks up an existing
paper by DOI / arXiv id (`paper_id` comes back when known), then hands the slow part
(`services/pdf_import.import_entry`, through `POST /papers/upload`, the same pipeline as a
drag-and-drop upload) to a job and answers `{job_id, status: queued|running, paper_id, poll_with:
"upload_status"}`. `wait=True` runs the same job and blocks, returning the old fields
(`status`: uploaded, already-in-library, ...; `id`, `title`) plus `job_id`. `source` is a local PDF
path, a PDF URL, an arXiv id or a DOI. The MCP server runs inside the backend container
(`docker exec`), so local paths must lie under `HOST_IMPORT_ROOT` (default `/srv/papers` in
`docker-compose.example.yml`), which the compose file bind-mounts read-only at the same path.

Jobs: `services/upload_jobs.py` (`JobStore`, no Neo4j, tested with a fake ingest in
`tests/test_upload_jobs.py`). A thread pool of two runs the ingest; jobs are kept in memory and in
`backend/data/upload_jobs.json` (`UPLOAD_JOBS_PATH` overrides; written atomically, merged across the
MCP processes that share it, capped at 500). Stages: queued, running, then the ingest's stage. A job
recorded as queued/running whose owner process is gone (restart, client disconnect killing the
`docker exec`) reads `failed` / `interrupted` on the next load; call `upload_pdf` again, the paper is
matched by DOI / arXiv id or by the upload endpoint's 409, so nothing is duplicated. Duplicate
guard: the key is the file's sha256 (local path) or the normalised source (URL, arXiv id, DOI); a
queued, running or done job with the key is returned with `duplicate: true` instead of a new job,
a failed one may be retried. The job lives in the MCP process: if the client closes the session
before the ingest ends, the job is cut off (see above); keep the session alive while polling.

The MCP server uses **FastMCP**. Tool handlers are thin wrappers that call `db/queries/` functions directly — the same functions used by FastAPI routers.
