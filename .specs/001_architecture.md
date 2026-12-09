# Architecture

## High-Level Overview

```
┌──────────────────────┐   HTTP / SSE    ┌──────────────────────────────┐
│   React Frontend     │ ◄─────────────► │   FastAPI Backend            │
│   (Vite :5173)       │                 │   (uvicorn :8000)            │
└──────────────────────┘                 └──────┬───────────────────────┘
                                                │
                        ┌───────────────────────┼───────────────────┐
                        │                       │                   │
                 ┌──────▼──────┐      ┌─────────▼──────┐  ┌────────▼────────┐
                 │  Neo4j Aura │      │ Google Drive   │  │ Anthropic /     │
                 │  (graph DB) │      │ (PDF storage)  │  │ Ollama (AI)     │
                 └─────────────┘      └────────────────┘  └─────────────────┘

┌──────────────────────┐   MCP stdio
│   Claude Desktop     │ ◄─────────────► backend/mcp_server.py (same services/db layer)
└──────────────────────┘
```

---

## The Shared Layer Principle

The most important architectural rule:

> **`db/queries/` and `services/` are framework-neutral.** `routers/` and `tools/` are two thin entry-point layers over the same logic.

This means every capability is available both via HTTP (browser) and via MCP tool calls (Claude Desktop) without code duplication.

---

## Module Map

### `routers/` — HTTP Entry Points

| Router | Prefix | Description |
|---|---|---|
| `papers.py` | `/papers` | Core CRUD, upload, URL ingest, chat, notes, references, tags, topics, authors |
| `people.py` | `/people` | Person CRUD + paper links + specialties |
| `tags.py` | `/tags` | Tag CRUD + AI suggestion |
| `topics.py` | `/topics` | Topic CRUD + rename |
| `projects.py` | `/projects` | Project CRUD + paper membership |
| `search.py` | `/search` | Full-text + filtered search |
| `similar.py` | `/search/similar` | Nearest papers to an abstract or to a library paper, in the library and the feed (`020_similar_search.md`) |
| `feed.py` | `/feed` | Optional paper feed: digest, config, ratings, add; mounted always, answers 404 unless `PAPER_FEED=true` (`018_paper_feed.md`) |
| `graph.py` | `/graph` | Graph visualisation data + admin Cypher query (`/graph/query`, read-only by default) |
| `stats.py` | `/stats` | Library statistics |
| `cypher.py` | `/cypher` | Cypher schema, AI assist, raw run, node delete (admin only; the UI is the Graph page query panel, `/cypher` redirects to `/graph?view=query`) |
| `export.py` | `/export` | BibTeX export |
| `backfill.py` | `/backfill` | Bulk enrichment (topics, summaries, figures, claims, embeddings) and `POST /backfill/abstracts` (missing abstracts by DOI, `021_abstract_backfill.md`), `/backfill/citations` (citation counts, `022_citation_counts.md`) |
| `knowledge_chat.py` | `/knowledge-chat` | Multi-paper chat with SSE streaming |
| `figures.py` | `/papers/{id}/figures` | Figure extraction + image serving + vision chat |
| `bulk_import.py` | `/papers/bulk-import` | Bulk JSON import with SSE progress |
| `literature.py` | `/literature` | Stream recent papers from arXiv / PubMed / bioRxiv |
| `discover.py` | `/discover` | Search external sources + add to library |
| `annotations.py` | `/papers/{id}/annotations` | PDF highlight annotations |
| `chapters.py` | `/papers/{id}/chapters` | Book / lecture chapter detection + chat |
| `blogs.py` | `/blogs` | Blog RSS management + post reader |
| `venues.py` | `/venues` | Venue browser |
| `claims.py` | `/papers/{id}/claims` | Claim extraction and search |
| `concepts.py` | `/papers/{id}/concepts` | Interactive concepts on PDF pages (services/concepts.py; ported from Get It.) |
| `synthesis.py` | `/synthesis` | Cross-paper synthesis (Claude Opus) |
| `research_gaps.py` | `/research-gaps` | Research gap analysis (Claude Opus) |
| `author_tracker.py` | `/people/{id}/track` | Author auto-import tracking |
| `merge.py` | `/merge` | Duplicate detection + paper merge (services/duplicate_scan.py, services/paper_merge.py, scripts/merge_duplicates.py) |
| `auth.py` | `/auth` | Login, JWT, user management |
| `users.py` | `/users` | User identity + per-user conversation history |
| `admin.py` | `/admin` | Maintenance + admin endpoints |

### `services/` — Business Logic

| File | Responsibility |
|---|---|
| `ai.py` | All Claude API calls — summarise, chat, topics, figures, claims, synthesis, gaps, compaction |
| `drive.py` | Upload/download files to Google Drive; OAuth flow |
| `pdf_parser.py` | Extract raw text with Docling; orchestrate 4-layer metadata extraction |
| `metadata_lookup.py` | Semantic Scholar + CrossRef API clients |
| `metadata_from_url.py` | URL/DOI/arXiv/PubMed/bioRxiv resolver |
| `figure_extractor.py` | Extract figures from PDF pages; generate captions (Docling/Ollama/Claude) |
| `note_parser.py` | Regex `@Name` and `#Topic` extraction from Markdown |
| `references.py` | Three-strategy reference extraction pipeline, then the identifier check |
| `citecheck.py` | Resolves DOIs (doi.org), arXiv ids (arXiv API) and URLs in parallel and compares registered titles; stdlib only, shared with the thesis desk |
| `bulk_resolver.py` | Per-entry resolver for bulk import |
| `literature_search.py` | Keyword-based search across arXiv / PubMed / bioRxiv |
| `blog_fetcher.py` | Fetch and parse blog posts from RSS feeds / URLs |
| `book_chapter_parser.py` | Detect chapter boundaries in PDFs (Docling + AI) |
| `embeddings.py` | Legacy per-paper vector for `Paper.embedding` via the LiteLLM embeddings API (`LITELLM_EMBED_MODEL`, empty = off) |
| `vectorstore/` | The vector store: one namespace per embedding index, each with a manifest naming its model; `model_config.py` is the one place for `EMBED_MODEL` (`019_vector_store.md`) |
| `conferences/embedder.py` | The CPU embedder (default `BAAI/bge-small-en-v1.5`) behind library search, the feed, similar papers and the conference explorer |
| `feed/` | Optional paper feed: sources, SQLite store, per-user logistic regression, refresh thread (`018_paper_feed.md`); `projects.py` and `project_feed.py` score new papers against each project (`023_feed_by_project.md`) |
| `similar_search.py` | Visibility-aware nearest-neighbour search over the `library` and `feed` namespaces |
| `abstract_backfill.py` | Fills missing abstracts from OpenAlex, Semantic Scholar, arXiv and Crossref |
| `citation_counts.py` | Citation counts from OpenAlex and Semantic Scholar, refreshed by a background thread |
| `person_enrichment.py` | Enrich Person nodes with affiliations and S2 author data |
| `web_search.py` | Web search helper for research gaps and synthesis |
| `auth.py` | JWT generation/validation, password hashing, user auth |
| `rate_limit.py` | In-memory sliding-window rate limiter |
| `user_ai_config.py` | Per-user AI model preferences |

### `db/queries/` — Cypher Layer

| File | Nodes managed |
|---|---|
| `papers.py` | Paper |
| `people.py` | Person |
| `topics.py` | Topic |
| `tags.py` | Tag |
| `notes.py` | Note + MENTIONS |
| `projects.py` | Project |
| `references.py` | CITES relationships |
| `figures.py` | Figure |
| `annotations.py` | Annotation |
| `chapters.py` | Chapter |
| `blogs.py` | Blog + BlogPost |
| `claims.py` | Claim |
| `concepts.py` | Concept |
| `conversations.py` | Conversation + Message |
| `users.py` | User |
| `search.py` | Full-text + filter search |
| `tables.py` | Table |

### `tools/` — MCP Tool Definitions

Thin FastMCP wrappers that delegate to `db/queries/` and `services/`. Defined in:
- `paper_tools.py` — search, get, chat, notes, tags, topics, people, status, rating, bookmark
- `note_tools.py` — read/write notes
- `tag_tools.py` — list tags, tag paper
- `person_tools.py` — list/create people, link to paper
- `project_tools.py` — list/create projects, add papers
- `ai_tools.py` — AI-powered MCP actions
- `similarity_tools.py` — `find_similar_papers`, `papers_like` (read-only; query vectors come from the backend through `PM_EMBED_URL`)
- `feed_tools.py` — `feed_for_project`, `feed_projects` (read-only; closeness of new feed papers to a project, from the follow-mode vector stores, no embedding call; `023_feed_by_project.md`)

---

## Paper Ingestion Flow

```
Browser: POST /papers/upload (PDF bytes)
  │
  ├─ PDFParser: extract_text() with Docling
  ├─ MetadataExtraction: 4-layer pipeline (see 003_ingestion.md)
  ├─ Drive: upload_pdf() → drive_file_id
  ├─ AI: summarize_paper() → summary
  ├─ AI: extract_claims() → Claim nodes
  ├─ DB: create_paper() → Paper node in Neo4j
  ├─ DB: link_authors(), link_topics()
  └─ Browser: PaperOut JSON
```

---

## Key Design Decisions

1. **Neo4j over SQL** — papers, people, topics, tags are a natural graph; enables path queries, co-authorship, topic clustering
2. **Tags as nodes** — `(Paper)-[:TAGGED]->(Tag)` for efficient "all papers with tag X" queries
3. **Topic ≠ Tag** — Topics are formal research areas linked to Person specialties; Tags are free-form personal labels
4. **Notes as graph nodes** — Notes carry `@mention` and `#topic` relationships; a text field on Paper would lose this
5. **INVOLVES with role property** — one relationship type with a `role` property keeps workflow states flexible (new roles don't require schema changes)
6. **Shared service layer** — MCP tools and HTTP routers call the same `db/` and `services/` code
7. **Prompts as files** — All AI prompt templates live in `prompts/` and are loaded fresh on each call; edit without restarting
8. **Vector embeddings live in the vector store, not in the graph** — library search, the paper feed and similar papers read one store (`services/vectorstore/`) that records the model of each index and never mixes two; the default model is `BAAI/bge-small-en-v1.5` on the CPU, set with `EMBED_MODEL`. Only the older chat path still uses `Paper.embedding` (Neo4j index `paper_embeddings`, 768-dim, LiteLLM `LITELLM_EMBED_MODEL`)
9. **Metadata source tracking** — `metadata_source` field records which extraction layer was used per paper
10. **PDF upload is browser-only** — intentionally not exposed as an MCP tool (file upload via browser only)
