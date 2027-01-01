# Ingestion Workflows

All ways to get content into PaperManager.

---

## PDF Upload

Drag a PDF onto the Library page or click **+** → **PDF** tab.

### Metadata Extraction Pipeline (4 layers)

```
PDF bytes
  │
  ├─ pypdf: extract raw_text page by page; a page it cannot parse is skipped
  │     (Nature's Extended Data figures overrun its token budget)
  │
  ├─ Layer 1a: Find DOI or arXiv ID in text
  │     → Semantic Scholar API (title, year, authors, abstract, topics, citation count, venue)
  │     → CrossRef API (fallback if S2 fails)
  │
  ├─ Layer 1b: S2 title search
  │     (if title found but no DOI)
  │
  ├─ Layer 2: Ollama llama3.2:3b on first 3 000 chars
  │     (if no DOI found)
  │
  ├─ Layer 3: Regex heuristics
  │     (first line that is not a running head = title, year regex)
  │     (if Ollama unavailable)
  │
  └─ Abstract fallback: ABSTRACT_RE regex → Claude Haiku
        (if abstract still missing after above layers)
```

`metadata_source` on the Paper node records which layer succeeded.

### Missing text

A paper with a stored PDF but an empty `raw_text` (uploads before the per-page fix of
3 Dec 2026 lost the whole text to one unparseable page) gets its text back the first time
an endpoint needs it: `services/stored_text.require_paper_text` downloads the PDF, runs
`extract_text` and saves the result. 422 only when there is no PDF or no text layer.
Details: `docs/technical/ingestion-workflow.md`, "Text extraction and pages pypdf cannot parse".

### After Metadata Extraction

A **confirmation modal** shows the extracted metadata. You can review and override any field before committing. A duplicate check runs against existing papers (by DOI and title).

### Upload Pipeline (after confirmation)

1. PDF uploaded to Google Drive → `drive_file_id` stored
2. Paper node created in Neo4j (or existing stub enriched if DOI matches)
3. Claude Opus generates AI summary from abstract + full text
4. Claude Haiku extracts `Claim` nodes
5. Legacy `Paper.embedding` generated through the LiteLLM embeddings API (only when `LITELLM_EMBED_MODEL` is set); the vector store picks the paper up on its next sync, independent of this step
6. Authors linked as `Person` nodes; affiliation extraction runs if affiliations missing
7. Topics suggested by Claude Haiku (3–6 title-case), linked via `ABOUT`
8. References extracted and shown for review (S2 API → chunked LLM → parser; see Reference Import)
9. Figures extracted from PDF pages (Docling / Ollama / Claude Vision per settings)
10. Paper auto-tagged `pdf-upload`

### Upload Modal Options

| Option | Default | Description |
|---|---|---|
| Source step | on | Record how you found the paper (person, LinkedIn, Twitter, conference, etc.) |
| Summary prompt step | on | Edit AI summary instructions before upload |
| Auto-save references | off | Skip reference review, save all automatically |
| Tags step | on | Review AI-suggested tags before saving |

---

## URL / DOI Ingest

Click **+** → **URL / DOI** tab. Paste any of:

| Input | Example |
|---|---|
| arXiv URL | `https://arxiv.org/abs/1706.03762` |
| arXiv ID | `1706.03762` or `arXiv:1706.03762` |
| DOI URL | `https://doi.org/10.1038/nature14539` |
| Bare DOI | `10.1038/nature14539` |
| PubMed URL | `https://pubmed.ncbi.nlm.nih.gov/12345678/` |
| bioRxiv URL | `https://www.biorxiv.org/content/10.1101/...` |
| medRxiv URL | `https://www.medrxiv.org/content/10.1101/...` |

Metadata fetched from source APIs (arXiv Atom, Semantic Scholar, CrossRef, PubMed eUtils, bioRxiv). No PDF stored. Paper auto-tagged `from-url`.

Endpoint: `POST /papers/from-url` (metadata only) or `POST /papers/from-url-full` (+ PDF download attempt).

---

## Bulk Import

Go to **Bulk Import** in the nav bar. Upload or paste JSON:

```json
{
  "fetch_pdf": true,
  "project_id": "optional-project-uuid",
  "papers": [
    {"url": "https://arxiv.org/abs/1706.03762"},
    {"arxiv": "1810.04805"},
    {"doi": "10.1038/nature14539"},
    {"url": "https://pubmed.ncbi.nlm.nih.gov/30082513/"},
    {"title": "AlphaFold protein structure prediction"},
    {"title": "CRISPR-Cas9 genome editing", "fetch_pdf": false}
  ]
}
```

Each entry needs at least one of: `url`, `arxiv`, `doi`, `title`. Formats can be mixed.

**Resolution order per entry:**
1. `url` → existing URL resolver (arXiv, DOI, PubMed, bioRxiv)
2. `arxiv` → arXiv API
3. `doi` → Semantic Scholar → CrossRef
4. `title` → S2 title search → arXiv title search → Ollama-improved arXiv search

**PDF fetching** (`fetch_pdf: true`):
- arXiv: downloaded from `arxiv.org/pdf/{id}`
- Other: Unpaywall API checked for open-access PDF URL

Progress is a live SSE log stream. Papers that already exist by DOI are reported as "skipped". All imported papers auto-tagged `bulk-import`.

Endpoint: `POST /papers/bulk-import` (SSE stream)

---

## Scripted Project Import (with PDFs)

`backend/scripts/import_to_project.py` imports a manifest of papers into a project through the
same `POST /papers/upload` pipeline as a drag-and-drop upload (Docling text, Drive, summary,
embedding, topics, claims, references, figures). Unlike Bulk Import it stores full text.

```bash
docker exec -w /app papermanager-app-1 \
    python scripts/import_to_project.py scripts/imports/<manifest>.json [--dry-run]
```

The manifest lives in `backend/scripts/imports/` (git-ignored) and is the record of what was imported:

```json
{"project": "MasterThesis",
 "papers": [{"arxiv": "2210.02747", "note": "why it is here"},
            {"biorxiv": "10.64898/2026.01.23.701250"},
            {"doi": "10.1103/zfn9-18y7"},
            {"pdf_url": "https://..."}, {"pdf_path": "/tmp/x.pdf"}]}
```

Per entry: skip if a paper with that DOI (`arXiv:<id>`, `10.48550/arXiv.<id>`, bare id or the DOI,
case-insensitive) already has PDF and text; otherwise download the PDF (arXiv; bioRxiv/medRxiv
trying `v1`–`v4`; Unpaywall for other DOIs), backing off on 403/429/Cloudflare 1015
(`--attempts`, `--backoff`); upload; on no PDF fall back to `/papers/from-url-full` metadata
(`--no-metadata-fallback` to skip); link to the project; regenerate a failed summary. Re-running
is idempotent, so a later run picks up papers that hit a rate limit. Results append to
`<manifest>.results.jsonl`.

---

## Literature Search

Go to **Literature** page. Set keywords, run search across arXiv / PubMed / bioRxiv. Results streamed via SSE. Papers already in your library are marked. Click to add any result.

Can be scoped to a project by selecting one before running.

Endpoint: `POST /literature/search` (SSE stream)

---

## Discover

Go to **Discover** page. Search external sources and add individual results to your library in one click.

Endpoint: `POST /discover/search`

---

## Blog Posts

Go to **Blogs** page. Register an RSS feed URL → the backend fetches and parses posts. Full content is fetched on first view of a post. AI summary generated on import.

Endpoint: `POST /blogs`, `POST /blogs/{id}/fetch-posts`

---

## Reference Import

From a paper's detail view → **References** tab → **Extract References**. The system runs the three-strategy pipeline and shows results for review. Click **Save** to create stub `Paper` nodes linked via `CITES`. If a stub's DOI matches a later full import, the stub is enriched.

**Three-strategy pipeline** (`backend/services/references.py`):
1. Semantic Scholar `/references` API (needs a DOI or arXiv ID). Retries on 429/5xx with backoff, follows pagination past 100, sends `SEMANTIC_SCHOLAR_API_KEY` when set. Accepted only if it reaches 80% of the parser's count, since S2 is empty or partial for recent preprints and publisher-elided lists.
2. LLM over every reference section, in ~6k-character chunks on entry boundaries: LiteLLM first (240 s timeout, no SDK retry; the four workers take turns there, `LITELLM_PARALLEL`), Claude Work → personal for a chunk LiteLLM could not do. Results are merged and deduplicated by title.
3. Deterministic parser: collects every reference section (main list, Nature Methods list, appendix lists), each ending at the next back-matter or appendix heading, and splits numbered (`[1]`, `1.`, `(1)`), labelled (`[ACDE12]`, `[Smith et al., 2020]`) and author-year lists. It doubles as the completeness yardstick for 1 and 2. When nothing reaches it, the longest list wins.

**Identifier check** (`vet_reference_ids`, `backend/services/citecheck.py`): the DOIs and arXiv ids of a list from 2 or 3 are resolved before the list is shown, with no model involved. DOIs go to doi.org with `Accept: application/vnd.citationstyles.csl+json` (Crossref, DataCite and mEDRA return the registered title; a 404 is confirmed with the handle API `doi.org/api/handles/`), arXiv ids to the arXiv API in batches of 100, 16 requests in parallel, 60 s budget per list. The registered title is compared with the extracted one (token similarity ≥ 0.6, a shared name before a colon counts for renamed versions). A dead id (a DOI cut at a line break, `10.1063/1`) is dropped. A mismatched id is dropped for LLM lists (an invented or misremembered id); for parser lists it is dropped when the parsed title reads like a title (an id from the neighbouring entry) and kept, with the registered title replacing the parsed one, when the parsed "title" is an author fragment. Network errors keep the id. Each ref gets `id_check` (`ok`, `dropped:<doi|arxiv>:<dead|mismatch>`, `title_from_<doi|arxiv>`, `unchecked`). Semantic Scholar lists are registry data and skip the check. `REFERENCE_ID_CHECK=0` turns it off (the test suite does). `backend/scripts/check_reference_ids.py` applies the same check to existing stubs (dry run by default, `--apply` logs to `scripts/merge_logs/`). `citecheck.py` is the same stdlib-only file as the thesis desk's `050_system/scripts/citecheck.py` (also a CLI for `.bib`, `.html`, `.md`); keep the two in step.

All reference stubs are auto-tagged `from-references`.

**Pulling a reference** (`Pull ↓` on a stub, `POST /papers/{id}/references/import`) and **pulling a paper's
own PDF** (`↓ Pull PDF` in the paper page's top bar for any paper without `drive_file_id`,
`POST /papers/{id}/pull-pdf`) are the same background job, `services/reference_import.py`: open-access PDF
(arXiv, bioRxiv/medRxiv, Unpaywall) → `POST /papers/upload` with `stub_id`, so the node is enriched in place.
The own-PDF pull sets `self_pull`: no metadata-only fallback (no open PDF is a job error), no
`from-references` tag, no suggested tags. Jobs are polled app-wide by `ReferenceImportTracker`
(`GET /papers/reference-imports`, one job at `/papers/reference-imports/{job_id}`); the paper page listens for
its own job and reloads, or follows a merge to the surviving node.

---

## Author Tracking

On a Person's detail page, toggle **Track author**. The backend periodically queries Semantic Scholar for new papers by that author (using `s2_author_id`) and auto-imports them.

Endpoint: `POST /people/{id}/track`

---

## Duplicates and merging

Uploads absorb matching citation stubs (`merge_reference_stubs_into_paper`, now matching every
spelling of a DOI: `arXiv:ID`, bare `ID`, `10.48550/arXiv.ID`). Everything else goes through
**Authors from the LLM layer** pass through `pdf_parser.clean_authors`: trailing footnote markers
are stripped and placeholders dropped ("Anonymous Authors" from double-blind ICML/NeurIPS/ICLR
templates, "Unknown", "et al."). Review templates' margin line numbers (`000`, `001`, …) are
removed before the first-page window is cut (`strip_line_numbers`). An anonymised PDF carries no
names at all; set them with the MCP tool `update_paper_metadata`.

**Upload into a stub**: `find_duplicate` also matches a stub (no PDF) whose normalised title, at
least 35 characters long, is the leading part of the upload's title, so a reading-list entry with
a short title is filled instead of duplicated.

`backend/scripts/merge_duplicates.py`, run inside the backend container:

```bash
docker exec -w /app papermanager-app-1 python scripts/merge_duplicates.py scan [--show CLASSES] [--json F]
docker exec -w /app papermanager-app-1 python scripts/merge_duplicates.py fix-dois --verify-arxiv [--apply]
docker exec -w /app papermanager-app-1 python scripts/merge_duplicates.py merge --classes CLASSES [--apply]
docker exec -w /app papermanager-app-1 python scripts/merge_duplicates.py repair --backup B --log L [--apply]
```

- **Detection** (`services/duplicate_scan.py`): normalised DOI with agreeing titles; identical
  titles (≥ 4 words, not generic, not author lists); near-identical titles (≥ 0.97 without
  spaces, same Arabic/Roman numerals); a truncated title only when the short one is an upload's.
  Title links need compatible DOIs (missing, equal, or preprint next to journal).
- **Wrong DOIs**: metadata extraction sometimes takes a DOI from the paper's own reference list.
  `fix-dois` finds uploads sharing a DOI with a differently titled stub and, with
  `--verify-arxiv`, uploads whose arXiv id resolves to another title; it looks up the right
  identifier (Semantic Scholar, then arXiv) or clears the field.
- **Merge** (`services/paper_merge.py`): one transaction per group; a dry run executes and rolls
  back. Every relationship of the duplicate is moved by type, missing properties are filled,
  notes are concatenated, PDF-derived children are kept once, the duplicate PDF goes to the Drive
  trash. `--apply` writes `scripts/merge_logs/merge_backup_<time>.json` first and verifies every
  neighbour afterwards; `repair` reconciles keepers with a backup.
