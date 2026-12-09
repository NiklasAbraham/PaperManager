# Backend

The backend is a **Python 3.11 FastAPI** application. It also runs a separate **MCP server** process that shares the same business logic.

---

## Directory Layout

```text
backend/
├── main.py                  # FastAPI app entry — mounts all routers
├── config.py                # Reads env vars (pydantic Settings)
├── logger.py                # Logging setup
├── mcp_server.py            # MCP server entry point (separate process)
│
├── db/
│   ├── connection.py        # Neo4j driver singleton
│   ├── schema.py            # Schema setup (indexes, constraints)
│   └── queries/
│       ├── papers.py        # All Cypher for Paper nodes
│       ├── people.py        # All Cypher for Person nodes
│       ├── topics.py        # All Cypher for Topic nodes
│       ├── tags.py          # All Cypher for Tag nodes
│       ├── notes.py         # All Cypher for Note nodes + MENTIONS
│       ├── projects.py      # All Cypher for Project nodes
│       ├── references.py    # CITES relationships
│       ├── figures.py       # Figure nodes
│       ├── annotations.py   # PDF Annotation nodes
│       ├── chapters.py      # Chapter nodes
│       ├── blogs.py         # Blog + BlogPost nodes
│       ├── claims.py        # Claim nodes
│       ├── conversations.py # Conversation + Message nodes
│       ├── users.py         # User nodes
│       ├── search.py        # Full-text + filter search queries
│       └── tables.py        # Table extraction nodes
│
├── routers/
│   ├── papers.py            # POST /papers, GET /papers, upload, chat, notes, refs
│   ├── people.py            # CRUD for Person nodes
│   ├── topics.py            # CRUD for Topic nodes
│   ├── tags.py              # CRUD for Tag nodes + tag seeding
│   ├── projects.py          # CRUD for Project nodes
│   ├── search.py            # GET /search
│   ├── graph.py             # GET /graph (graph visualisation data), POST /graph/query (admin Cypher)
│   ├── stats.py             # GET /stats
│   ├── cypher.py            # Cypher schema / assist / run / node-delete endpoints (admin only)
│   ├── export.py            # BibTeX export
│   ├── backfill.py          # Bulk enrichment (topics, summaries, figures, claims, embeddings), /backfill/abstracts, /backfill/citations
│   ├── similar.py           # POST /search/similar, GET /search/similar/{id}
│   ├── feed.py              # /feed/*: optional paper feed (404 unless PAPER_FEED=true)
│   ├── knowledge_chat.py    # Multi-paper chat (SSE)
│   ├── figures.py           # Figure extraction + image serving
│   ├── bulk_import.py       # Bulk import (SSE stream)
│   ├── literature.py        # Stream recent papers from arXiv / PubMed / bioRxiv
│   ├── discover.py          # Search external sources + add to library
│   ├── annotations.py       # PDF highlight annotations
│   ├── chapters.py          # Book / lecture chapter management
│   ├── blogs.py             # Blog and blog post management
│   ├── venues.py            # Venue browser
│   ├── claims.py            # Claim extraction and search
│   ├── synthesis.py         # Cross-paper synthesis
│   ├── research_gaps.py     # Research gap analysis
│   ├── author_tracker.py    # Author tracking + auto-import
│   ├── merge.py             # Duplicate detection + merge
│   ├── users.py             # User identity + per-user conversations
│   ├── admin.py             # Admin / maintenance endpoints
│   ├── tokens.py            # /tokens: usage ledger summary, calls, prices
│   ├── reports.py           # /reports: long-read reports
│   ├── suggestions.py       # /suggestions: improvement ideas, votes, status
│   └── system_health.py     # GET /system/health (admin only)
│
├── services/
│   ├── ai.py                # Claude: summarise, chat, topics, figures, claims, synthesis
│   ├── drive.py             # Upload PDF/images to Drive, get download URL
│   ├── pdf_parser.py        # Extract raw text; orchestrate metadata extraction
│   ├── metadata_lookup.py   # Semantic Scholar + CrossRef API clients
│   ├── metadata_from_url.py # URL/DOI/arXiv/PubMed resolver
│   ├── figure_extractor.py  # Docling / Ollama / Claude Vision figure extraction
│   ├── note_parser.py       # Parse @Name and #Topic from markdown text
│   ├── references.py        # Reference extraction pipeline
│   ├── citecheck.py         # DOI / arXiv / URL resolver that vets extracted reference ids
│   ├── bulk_resolver.py     # Per-entry resolver for bulk import
│   ├── literature_search.py # Keyword-based search across arXiv / PubMed / bioRxiv
│   ├── blog_fetcher.py      # Fetch and parse blog posts from RSS feeds / URLs
│   ├── book_chapter_parser.py # Detect chapter boundaries in PDFs (Docling + AI)
│   ├── embeddings.py        # Legacy Paper.embedding via LiteLLM (LITELLM_EMBED_MODEL, off by default)
│   ├── similar_search.py    # Nearest papers to a text or a paper over the library and feed vectors
│   ├── abstract_backfill.py # Fill missing abstracts from OpenAlex / Semantic Scholar / arXiv / Crossref
│   ├── citation_counts.py   # Citation counts from OpenAlex / Semantic Scholar, hourly refresher thread
│   ├── feed/                # Optional paper feed: sources, store (feed.sqlite), model, ranking, pipeline
│   ├── person_enrichment.py # Enrich Person nodes with affiliation / S2 data
│   ├── web_search.py        # Web search for research gaps and synthesis
│   ├── usage/               # Token ledger: SDK hooks, SQLite store, price table
│   ├── reports/             # Report pipeline, retrieval, rendering, job runner
│   ├── library_search/      # Ranked search engine, query parser, ranking, result cache
│   ├── vectorstore/         # Embedding vectors: namespaces, manifest, exact + optional LanceDB backend
│   ├── cypher_result.py     # Cypher result -> table rows + graph nodes/links
│   ├── suggestions.py       # Chat suggestion filter and recording
│   ├── system_health.py     # Health checks (cached per check)
│   └── heartbeat.py         # Heartbeats of background threads
│
├── models/
│   └── schemas.py           # Pydantic request/response models
│
├── tools/                   # MCP tool definitions
│   ├── paper_tools.py
│   ├── note_tools.py
│   ├── tag_tools.py
│   ├── person_tools.py
│   ├── project_tools.py
│   ├── ai_tools.py
│   ├── similarity_tools.py  # find_similar_papers, papers_like
│   └── feed_tools.py        # feed_for_project, feed_projects
│
├── tests/
│   └── ...
│
├── prompts/                 # Prompt templates (loaded fresh each call)
│   ├── summary.txt
│   ├── topics.txt
│   ├── chat_system.txt
│   ├── knowledge_chat_system.txt
│   ├── figure_captions.txt
│   ├── author_affiliations.txt
│   ├── claims.txt
│   ├── synthesis.txt
│   ├── research_gaps.txt
│   ├── chapter_summary.txt
│   ├── chapter_chat_system.txt
│   ├── literature_search_keywords.txt
│   └── merge_scan.txt
│
└── requirements.txt
```

---

## main.py — App Entry Point

`main.py` creates the FastAPI application, sets up CORS, registers all routers, and defines a startup lifespan:

```python
@asynccontextmanager
async def lifespan(app: FastAPI):
    get_driver().verify_connectivity()   # verify Neo4j
    run_schema_setup(get_driver())       # create indexes + constraints
    seed_default_tags(get_driver())      # seed default tags
    seed_people_tags(get_driver())       # seed people-related tags
    recover_interrupted(get_driver())    # mark reports left running by a restart as failed
    yield
```

The app is started by `start.sh` via `uvicorn backend.main:app`.

---

## db/schema.py — Constraints and Indexes

Runs on startup. Creates:

- **Uniqueness constraints** on: `Paper.id`, `Person.id`, `Topic.id`, `Topic.name`, `Tag.id`, `Tag.name`, `Note.id`, `Project.id`, `Figure.id`, `Annotation.id`, `Blog.id`, `BlogPost.id`, `User.id`, `User.name`, `Claim.id`, `Table.id`, `Conversation.id`, `Message.id`, `Venue.id`, `Report.id`, `Suggestion.id`
- **Fulltext indexes**: `paper_search` (title, abstract, summary), `note_search` (content), `annotation_search` (highlighted_text, note), `claim_search` (text), `entity_name_search` (Person/Topic/Tag/Project name), `paper_text_search` (venue, raw_text) with the `standard-folding` analyzer (rebuilt at startup if their analyzer or fields differ; see `.specs/012_search.md`), and `message_search` (content)
- **Range indexes** on `Paper.created_at`, `Paper.year` and `Paper.updated_at` (`paper_created_at`, `paper_year`, `paper_updated_at`), for the date, year and sort filters of the Library
- **Vector index**: `paper_embeddings` on `Paper.embedding` (768-dim cosine; filled only when `LITELLM_EMBED_MODEL` is set); not used by library search, which keeps its vectors in the vector store (`services/vectorstore/`, `.specs/019_vector_store.md`)

---

## services/ — Business Logic

| File | Responsibility |
| ---- | -------------- |
| `ai.py` | All Claude API calls — summarise, chat, topic suggestion, figure captions, claim extraction, cross-paper synthesis, research gap analysis |
| `drive.py` | Upload files to Google Drive; generate download URLs; handle OAuth flow |
| `pdf_parser.py` | Extract raw text with Docling; orchestrate the 4-layer metadata extraction pipeline |
| `metadata_lookup.py` | HTTP clients for Semantic Scholar and CrossRef |
| `metadata_from_url.py` | Parse and resolve URLs (arXiv, DOI, PubMed, bioRxiv, medRxiv) |
| `figure_extractor.py` | Extract figures from PDF pages; generate captions via Docling/Ollama/Claude |
| `note_parser.py` | Regex-based `@Name` and `#Topic` extraction from Markdown text |
| `references.py` | Three-strategy reference extraction (S2 API → regex → Claude Haiku) |
| `bulk_resolver.py` | Per-entry resolution logic for the bulk import endpoint |
| `literature_search.py` | Keyword-based search across arXiv, PubMed, and bioRxiv |
| `blog_fetcher.py` | Fetch and parse blog posts from RSS feeds and URLs |
| `book_chapter_parser.py` | Detect chapter boundaries in PDFs using Docling structure and AI |
| `embeddings.py` | Legacy embedding for `Paper.embedding` through the LiteLLM embeddings API (`LITELLM_EMBED_MODEL`, empty = off) |
| `similar_search.py` | Find papers like a text or a paper: embeds as a document, searches the `library` and `feed` namespaces, applies the user's visibility, merges by score (`.specs/020_similar_search.md`) |
| `abstract_backfill.py` | Fills missing abstracts of papers that have a DOI from OpenAlex, Semantic Scholar, arXiv and Crossref with a title check; `abstract_source` and `abstract_fetched_at` on the paper; used by `scripts/backfill_abstracts.py` and `POST /backfill/abstracts` (`.specs/021_abstract_backfill.md`) |
| `citation_counts.py` | Citation counts by DOI (OpenAlex batches, Semantic Scholar for arXiv and misses, the larger count for preprints) and by strict title match for papers without a DOI; `citation_count`, `citation_count_source`, `citation_count_updated_at`, `citation_count_checked_at` on the paper; background thread started in the lifespan and nudged by `create_paper`; `scripts/backfill_citations.py` and `/backfill/citations` ([citation counts](../user-guide/citation-counts.md)) |
| `feed/` | Optional paper feed, inert unless `PAPER_FEED=true`: `sources.py` arXiv and bioRxiv / medRxiv fetchers, `store.py` the SQLite sidecar (`PAPER_FEED_DIR/feed.sqlite`), `library.py` the user's signals, `model.py` numpy logistic regression, `ranking.py` the digest, `pipeline.py` the refresh thread (`.specs/018_paper_feed.md`), `projects.py` / `project_feed.py` closeness of new papers to each project and to the library, also for the MCP tools `feed_for_project` and `feed_projects` (`.specs/023_feed_by_project.md`) |
| `person_enrichment.py` | Enrich Person nodes with affiliations and Semantic Scholar author data |
| `web_search.py` | Web search helper used by research gaps and synthesis endpoints |
| `usage/` | Token ledger: wraps the Anthropic and OpenAI SDK methods, attributes feature / user / paper, prices calls, stores them in SQLite (`usage.sqlite`) |
| `reports/` | `pipeline.py` scope, plan, evidence, sections, frame, save; `retrieval.py` candidates and evidence packs; `llm.py`; `render.py` citations, Markdown to HTML; `jobs.py` background runner (`REPORTS_MAX_PARALLEL`) |
| `suggestions.py` | `SuggestionFilter` strips `<suggestion>` from the chat stream and records it, merging duplicates |
| `system_health.py` | Parallel health checks with per-check cache TTLs; `heartbeat.py` records sweeper beats |
| `library_search/cache.py` | 60 s in-process cache of ranked results per user, cleared by any non-GET request |
| `vectorstore/` | Vector store behind library semantic search and the paper feed (see `.specs/019_vector_store.md`): one namespace per index, each with a manifest naming its embedding model and dimension, so vectors of two models are never mixed; a new model is built next to the old one and swapped in atomically; default backend is numpy on a memory-mapped file plus SQLite, LanceDB is optional (`VECTOR_STORE=lance`); `model_config.py` is the one place for `EMBED_MODEL` (and `CONFERENCE_EMBED_MODEL` for the explorer); a model switch can be prepared on a GPU machine with `scripts/vectors_export.py`, `embed_bulk.py`, `vectors_import.py` and adopted on start, rollback with `vectors_rollback.py` (`docs/user-guide/switching-the-embedding-model.md`) |
| `conferences/` | Conference explorer (see `.specs/011_conferences.md`): `catalog.py` conference-years and sources, `sources.py` miniconf + Paper Copilot fetchers, `institutions.py` name normalisation and academia / industry, `areas.py` the 24-area taxonomy and zero-shot assignment, `embedder.py` bge-small-en-v1.5 on CPU, `store.py` build worker, on-disk datasets under `/data/conferences`, queries |

---

## scripts/ — operator tools

Command-line tools run from the `backend/` folder (inside the container with `docker compose exec backend python scripts/...`).
The ones added with the vector store and the abstract backfill:

| Script | Purpose |
| ------ | ------- |
| `backfill_abstracts.py` | Fill missing abstracts by DOI; dry run by default, `--apply --report FILE`, `--undo-report FILE` ([guide](../user-guide/abstract-backfill.md)) |
| `vectors_export.py`, `embed_bulk.py`, `vectors_import.py`, `vectors_rollback.py` | Switch the embedding model with the bulk embedding done on any GPU machine: export the texts, embed them (`embed_bulk.py` needs only torch, transformers and numpy), import as a prepared generation, roll back ([guide](../user-guide/switching-the-embedding-model.md)) |
| `embedder_benchmark.py` | Compare embedding models on a library export: citation-neighbour recall, topic agreement, the feed's held-out AUC, throughput; offline, GPU optional |

---

## models/schemas.py — Pydantic Models

Defines all request and response models used by FastAPI endpoints and MCP tools. Key models include `PaperOut`, `PersonOut`, `NoteOut`, `ProjectOut`, `TagOut`, `TopicOut`, `AnnotationOut`, `ChapterOut`, `BlogOut`, `BlogPostOut`, `ClaimOut`, and various `*Create` / `*Update` input models.

---

## tools/ — MCP Tool Handlers

Each file in `tools/` registers MCP tools using **FastMCP**. Tools are thin wrappers — validation happens in FastMCP, logic lives in `db/queries/`.

---

## prompts/ — Prompt Templates

All AI prompt templates are plain text files loaded fresh on each API call — edit without restarting the backend.

| File | Used in | Purpose |
| ---- | ------- | ------- |
| `summary.txt` | `ai.py` | Paper summarisation |
| `topics.txt` | `ai.py` | Topic suggestion |
| `chat_system.txt` | `ai.py` | Single-paper Q&A system prompt |
| `knowledge_chat_system.txt` | `knowledge_chat.py` | Multi-paper synthesis system prompt |
| `figure_captions.txt` | `figure_extractor.py` | Figure caption generation |
| `author_affiliations.txt` | `pdf_parser.py` | Author affiliation extraction |
| `claims.txt` | `ai.py` | Claim extraction from paper text |
| `synthesis.txt` | `ai.py` | Cross-paper synthesis |
| `research_gaps.txt` | `ai.py` | Research gap analysis |
| `chapter_summary.txt` | `ai.py` | Book chapter summarisation |
| `chapter_chat_system.txt` | `ai.py` | Chapter-level Q&A system prompt |
| `literature_search_keywords.txt` | `literature_search.py` | Keyword generation for literature search |
| `merge_scan.txt` | `merge.py` | Duplicate paper detection |
