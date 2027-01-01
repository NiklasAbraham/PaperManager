# MCP Server (Claude Desktop)

PaperManager ships with an [MCP (Model Context Protocol)](https://modelcontextprotocol.io/) server at `backend/mcp_server.py`. This lets **Claude Desktop** interact with your library directly via natural language.

---

## Setup

### 1 — Locate your Python binary

```bash
conda activate papermanager
which python
# e.g. /Users/you/miniconda3/envs/papermanager/bin/python
```

### 2 — Configure Claude Desktop

Edit `~/.claude/claude_desktop_config.json`:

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

Replace the paths with your actual paths. Restart Claude Desktop.

### 3 — Verify

Ask Claude: *"Can you list my recent papers?"* — Claude should call `search_papers` and return results from your library.

---

## Available Tools

| Tool | Description |
|------|-------------|
| `search_papers` | Search by keyword, tag, topic, project, or person |
| `library_lookup` | Which of up to 200 DOIs / titles are already in the library: one compact line per item (id, projects, citation stub or not), no summaries. Use it before adding cited papers so nothing is added twice |
| `get_paper_detail` | Full paper metadata for one paper, with its [citation count](citation-counts.md), source and date |
| `chat_with_paper` | Ask a question about a paper's content |
| `add_note` | Write or update a paper's markdown note |
| `get_note` | Read a paper's note |
| `list_followups` | Highlight comments that are questions or requests to Claude (a `?` or cue words like explain, get, find, please, what, why, how), each marked answered or not |
| `answer_followups` | Writes Claude's answers to those highlights into the paper's note (one `Follow-ups` block, a section per highlight, re-answering replaces). Agents: call it after answering highlight follow-ups |
| `tag_paper_with` | Add a tag to a paper |
| `add_topic` | Link a research topic to a paper |
| `link_person_to_paper` | Link a person to a paper with a role |
| `add_paper_metadata` | Add a paper by metadata only (no PDF) |
| `list_projects` | List all projects |
| `list_project_papers` | Papers in a specific project |
| `add_to_project` | Add a paper to a project |
| `list_tags` | All tags with paper counts |
| `list_topics` | All topics with paper counts |
| `list_people` | All people |
| `get_person_papers` | Papers associated with a person |
| `add_person` | Create a person node |
| `create_project` | Create a new project |
| `openalex_search` | Keyword search over [OpenAlex](https://openalex.org/) for papers you may not have yet; marks the ones already in the library, adds nothing |
| `openalex_neighbors` | Papers citing, or cited by, a DOI or OpenAlex id; give a second one to get what the two share |
| `europepmc_full_text` | Full text from Europe PMC for papers that have no PDF (see below). Up to 20 at a time; `dry_run` only reports |
| `upload_pdf` | Add a paper with its PDF (local path, URL, arXiv id or DOI). Returns at once with a `job_id`; the ingest runs in the background |
| `upload_status` | Status of upload jobs (`job_ids`, or `recent=N`): queued / running / done / failed, `paper_id`, `url`, `has_text`, `error`, elapsed seconds |
| `find_duplicates` | Duplicate groups, each with the paper to keep |
| `merge_papers` | Merge duplicates into one paper, nothing lost (`dry_run` by default) |
| `update_paper_metadata` | Correct title, year, venue, DOI, abstract or the author list |
| `regenerate_summary` | Re-run the AI summary from the stored full text |
| `delete_paper` | Delete a paper with its note, highlights and PDF (needs `confirm=true`) |
| `find_similar_papers` / `papers_like` | Nearest papers to a text or a library paper, in the library and the feed ([similar papers](similar-search.md)) |
| `feed_for_project` | New [feed](paper-feed.md) papers closest to one project, best first, with percentile, closeness and the nearest project paper |
| `feed_projects` | Every project with its closest new feed papers, plus the closest to the whole library |
| `list_conferences` | Conference-years the [conference explorer](conferences.md) has loaded |
| `conference_topic` | Who publishes on a topic at a conference: top universities and companies, area mix, closest papers; `conference="all"` for every loaded conference with papers per 1,000 per conference and the trend over years |
| `conference_institution` | One institution at a conference: rank, counts, area mix, collaborators, papers |
| `conference_search_papers` | Papers across all loaded conferences by title words (typos tolerated), then by meaning |
| `conference_search_author` | An author across all loaded conferences: papers per conference with their institution on each, possible namesakes |

---

## Full text without a PDF

Many papers enter the library as a reference only, without a PDF. For open-access life-science
articles and preprints, [Europe PMC](https://europepmc.org/) serves the full text, and
`europepmc_full_text(paper_ids=[...])` stores it on the paper. Search, `read_paper_text` and
`find_in_paper` then work on it as on a PDF's text.

- Only papers with a DOI, no stored text and no PDF are filled; nothing is ever overwritten.
- The record must be open access and carry the same title as the library's paper.
- The paper remembers the source: `text_source`, `text_source_id`, `text_license`,
  `text_fetched_at`. Uploading the PDF later replaces the text and removes these.
- There are no figures and no page numbers, so figure extraction and PDF highlights still need
  the PDF.

Ask Claude with `dry_run=true` first to see which papers can be filled. Most cannot: outside
open-access life sciences there is nothing to fetch.

---

## Example Interactions

```
You: add a note to the Attention is All You Need paper saying
     "@Jan is working on a follow-up to this approach"

Claude: [calls add_note] → note saved, MENTIONS relationship
        created in Neo4j for Jan
```

```
You: what papers do I have tagged "to-read" about protein folding?

Claude: [calls search_papers with tag="to-read", topic="Protein Folding"]
        → returns matching papers
```

```
You: create a project called "NeurIPS 2025 prep" and add all papers
     tagged "important" to it

Claude: [calls create_project, then search_papers + add_to_project
        for each paper]
```

---

## Architecture

The MCP server and FastAPI backend **share the same service and database layers**:

```mermaid
flowchart LR
    CD["Claude Desktop"] -->|"MCP protocol"| MCP["mcp_server.py"]
    Browser["Browser"] -->|"HTTP"| FastAPI["FastAPI routers/"]
    MCP --> Tools["tools/*.py"]
    FastAPI --> Routers["routers/*.py"]
    Tools --> DB["db/queries/"]
    Routers --> DB
    Tools --> Services["services/"]
    Routers --> Services
    DB --> Neo4j["Neo4j Aura"]
    Services --> Drive["Google Drive"]
    Services --> AI["Claude / Ollama"]
```

!!! note "PDF upload via MCP"
    `upload_pdf(source, project, wait=False)` starts one paper through the full upload pipeline and
    returns at once with `{job_id, status, paper_id, poll_with: "upload_status"}`; the ingest (2
    minutes or more) runs in the background. Poll `upload_status(job_ids=[...])` every 20-30 s and
    never block on it. `wait=True` blocks until done (old behaviour; agent harnesses may time out).
    The same file uploaded again returns the existing job or paper. A job cut off by a restart reads
    `failed: interrupted`; call `upload_pdf` again. `source` is a local PDF path, a PDF URL, an arXiv
    id or a DOI. Local paths must lie under `HOST_IMPORT_ROOT` (e.g. `/srv/papers`), which is mounted
    read-only into the backend container.

---

## Running the MCP Server Standalone

The server can also be run without Claude Desktop for testing:

```bash
conda activate papermanager
cd /path/to/PaperManager
python backend/mcp_server.py
```

This starts the MCP server in stdio mode, ready to accept tool calls.
