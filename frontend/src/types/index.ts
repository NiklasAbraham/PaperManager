export interface Paper {
  id: string;
  title: string;
  year?: number;
  doi?: string;
  abstract?: string;
  summary?: string;
  drive_file_id?: string;
  citation_count?: number;
  citation_count_source?: string;      // "openalex" | "semanticscholar"
  citation_count_updated_at?: string;  // ISO time of the last count
  metadata_source?: string;
  created_at: string;
  venue?: string;
  reading_status?: "unread" | "reading" | "read";
  rating?: number;
  bookmarked?: boolean;
  color?: string;
  document_type?: "paper" | "book" | "lecture_deck" | "news_article";
  published_date?: string;   // ISO date (YYYY-MM-DD); used for news articles
  added_by?: string;
  added_by_color?: string;
}

export interface StartupRole {
  name: string;
  role: string;
  active: boolean;
}

export interface Person {
  id: string;
  name: string;
  affiliation?: string;
  email?: string;
  tracked?: boolean;
  s2_author_id?: string;
  citation_count?: number;
  bio?: string;
  phone?: string;
  orcid_url?: string;
  scholar_url?: string;
  linkedin_url?: string;
  website_url?: string;
  skills?: string;        // JSON-encoded string[]
  startup_roles?: string; // JSON-encoded StartupRole[]
  last_enriched_at?: string;
  openalex_id?: string;
  h_index?: number;
  cv?: string;            // JSON-encoded PersonCv
  cv_status?: "ok" | "partial" | "mismatch" | "not-found" | "no-papers";
  cv_updated_at?: string;
  photo?: string;         // JPEG data URI
  photo_source?: string;
}

export interface CvEntry {
  role?: string | null;
  department?: string | null;
  organization?: string | null;
  place?: string | null;
  start?: string | null;
  end?: string | null;
  source: string;
}

export interface DuplicatePerson {
  id: string;
  name: string;
  affiliation?: string | null;
  paper_count: number;
  degree: number;
}

/** People that look like one person; the first is the suggested keeper. */
export interface PersonDuplicateGroup {
  reasons: string[];
  people: DuplicatePerson[];
}

export interface PersonCv {
  updated_at: string;
  name: string;
  current_position?: string | null;
  positions: CvEntry[];
  education: CvEntry[];
  affiliation_history: { institution: string; years: string }[];
  metrics: { works?: number; citations?: number; h_index?: number; i10_index?: number };
  topics: string[];
  top_works: { title: string; year?: number; citations?: number; doi?: string | null }[];
  bio?: string | null;
  sources: { openalex?: string | null; orcid?: string | null; homepage?: string | null; wikidata?: string | null };
  check: {
    status: NonNullable<Person["cv_status"]>;
    resolved_by: string;
    library_papers: number;
    confirmed: number;
    unverifiable: number;
    absent: { id: string; title: string; listed_authors: string[] }[];
    other_openalex_profiles: string[];
  };
}

export interface Topic {
  id: string;
  name: string;
  paper_count?: number;
}

export interface Tag {
  id: string;
  name: string;
  paper_count?: number;
  person_count?: number;
}

export interface Project {
  id: string;
  name: string;
  description?: string;
  status?: string;
  created_at: string;
}

export interface Note {
  id: string;
  content: string;
  created_at: string;
  updated_at: string;
}

/** Where a library-search hit matched (GET /search, `matched_fields`). */
export type SearchField =
  | "doi" | "title" | "author" | "topic" | "tag" | "venue" | "abstract" | "summary"
  | "note" | "highlight" | "claim" | "fulltext" | "semantic";

/** A passage of a hit; `marks` are [start, end) code-point ranges of matched words in `text`. */
export interface SearchSnippet {
  field: SearchField;
  text: string;
  marks: [number, number][];
  page?: number;
}

export interface SearchResult extends Paper {
  score: number;
  matched_in: string;               // coarse, e.g. "note+paper" (older clients)
  matched_fields?: SearchField[];
  matches?: Partial<Record<"author" | "topic" | "tag" | "venue", string[]>>;
  snippets?: SearchSnippet[];
  title_marks?: [number, number][];
  authors?: string[];
  is_reference?: boolean;
  similarity?: number;
  text_chars?: number;
  has_note?: boolean;
  highlight_count?: number;
  projects?: string[];
}

export type SearchMode = "lexical" | "hybrid" | "semantic";

export interface SemanticIndexStatus {
  state: "idle" | "loading" | "building" | "ready" | "error";
  done: number;
  todo: number;
  indexed: number;
  papers: number;
  enabled: boolean;
  model_loaded: boolean;
  top_similarity?: number;
}

export interface SearchResponse {
  results: SearchResult[];
  total: number;
  mode?: SearchMode;                // the mode actually used
  relaxed?: boolean;                // no hit had every word; partial matches shown
  semantic?: SemanticIndexStatus | null;
  failed_sources?: string[];
  took_ms?: number;
}

export interface SearchSuggestions {
  query: string;
  papers: { id: string; title: string; year?: number | null }[];
  authors: { id: string; name: string; papers: number }[];
  topics: { id: string; name: string; papers: number }[];
  tags: { id: string; name: string; papers: number }[];
  projects: { id: string; name: string; papers: number }[];
}

export interface ChatMessage {
  role: "user" | "assistant";
  content: string;
}

export interface Reference {
  id?: string;
  title: string;
  year?: number;
  doi?: string;
  arxiv_id?: string;
  authors?: string[];
}

export interface GraphNode {
  id: string;
  label: string;
  type: string;
  [key: string]: unknown;
}

export interface GraphLink {
  source: string;
  target: string;
  type: string;
}

export interface GraphData {
  nodes: GraphNode[];
  links: GraphLink[];
}

export interface Stats {
  counts: { papers: number; authors: number; topics: number; tags: number; projects: number; bookmarked: number };
  papers_by_year: { year: number; count: number }[];
  top_topics: { name: string; count: number }[];
  recent_papers: (Paper & { authors: string[] })[];
  reading_status: { status: string; count: number }[];
}

export interface ParsedMeta {
  title: string;
  authors: string[];
  year?: number;
  doi?: string;
  abstract?: string;
  venue?: string;
  citation_count?: number;
  metadata_source: string;
  published_date?: string;
}

export interface T_IngestOut extends Paper {
  drive_url?: string;
  authors: string[];
  topics_auto_added: string[];
  references_found: Reference[];
  pdf_fetched?: boolean;  // undefined = legacy upload (assume true); false = no PDF available
}

// ── Chapter (book support) ────────────────────────────────────────────────────

export interface Chapter {
  id: string;
  paper_id: string;
  number: number;
  title: string;
  level: number;         // 1 = chapter, 2 = sub-chapter
  summary?: string;
  start_page?: number;
  end_page?: number;
  created_at: string;
  updated_at: string;
}

// ── Figures ───────────────────────────────────────────────────────────────────

export interface Figure {
  id: string;
  paper_id: string;
  figure_number: number | string | null;
  caption: string | null;
  drive_file_id: string;
  drive_url: string | null;
  page_number: number;
  created_at: string;
}

export interface PaperTable {
  id: string;
  paper_id: string;
  table_number: number | null;
  caption: string | null;
  markdown_content: string;
  page_number: number;
  created_at: string;
}

// ── Knowledge Chat ────────────────────────────────────────────────────────────

export interface Conversation {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  compacted: boolean;
  message_count: number;
  started_by?: string;
  /** Knowledge Chat forks: the conversation this was copied from and how many questions it inherited. */
  parent_id?: string | null;
  fork_at?: number | null;
  fork_kind?: "strand" | "edit" | null;
  branch_label?: string | null;
}

/** A concept card generated from a chat answer (backend/services/chat_concepts.py). */
export interface ChatConcept {
  label: string;
  type: ConceptType;
  /** Index of the answer's `## ` section it explains (see components/kchat/sections.ts). */
  section: number;
  anchor: string;
  context: string;
  spec: ConceptSpec | null;
  error: string | null;
}

export interface ChatConceptsState {
  status: "running" | "done" | "failed" | null;
  error: string | null;
  concepts: ChatConcept[] | null;
}

export interface MessagePaper { id: string; title?: string | null; year?: number | null }

export interface KnowledgeMessage {
  id: string;
  role: "user" | "assistant" | "system";
  content: string;
  tokens_used?: number;
  created_at: string;
  paper_refs: string[];
  papers?: MessagePaper[];
  concepts?: ChatConcept[] | null;
  concepts_status?: ChatConceptsState["status"];
  concepts_error?: string | null;
  /** On a question whose answer failed. */
  answer_error?: string | null;
}

export interface ContextPaper {
  id: string;
  title: string;
  tokens: number;
  color: string;
  year?: number | null;
  attached?: boolean;
}

export interface TokenTotals {
  system: number;
  papers: number;
  history: number;
  question: number;
  total: number;
  limit: number;
}

export type StepKind = "cypher" | "search" | "fulltext" | "figures" | "web" | "attach";

export type SseEvent =
  | { type: "step"; kind?: StepKind; description: string; cypher?: string | null; count?: number | null; papers?: MessagePaper[] }
  | { type: "status"; text: string }
  | { type: "context"; papers: ContextPaper[]; token_totals: TokenTotals }
  | { type: "conversation"; conversation_id: string; user_message_id: string }
  | { type: "token"; text: string }
  | { type: "done"; conversation_id: string; message_id: string }
  | { type: "error"; message: string };

export type BulkSseEvent =
  | { done?: false; index: number; total: number; status: "success"; title: string; id: string; has_pdf: boolean }
  | { done?: false; index: number; total: number; status: "skipped"; title: string; id: string; reason: string }
  | { done?: false; index: number; total: number; status: "error"; input: string; error: string }
  | { done: true; imported: number; skipped: number; errors: number };

// ── Literature search ─────────────────────────────────────────────────────────

export interface LitPaper {
  title: string;
  abstract?: string;
  authors: string[];
  doi?: string;
  year?: number;
  date: string;
  source: "arxiv" | "pubmed" | "biorxiv";
  url: string;
  already_in_library: boolean;
}

export type LiteratureSseEvent =
  | { done?: false; searching: string }
  | { done?: false; source: string; paper: LitPaper }
  | { done?: false; source: string; error: string }
  | { done: true; counts: Record<string, number> };

// ── Discover (external search) ────────────────────────────────────────────────

export interface DiscoverSearchResult {
  title: string;
  authors: string[];
  year: number | null;
  abstract: string | null;
  doi: string | null;
  url: string;
  source: "arxiv" | "semantic_scholar" | "pubmed";
  in_library: boolean;
  library_paper_id: string | null;
}

// ── Related papers ────────────────────────────────────────────────────────────

export interface RelatedPaper {
  title: string;
  authors: string[];
  year: number | null;
  abstract: string | null;
  doi: string | null;
  url: string;
  venue: string | null;
  citation_count: number | null;
  in_library: boolean;
  library_paper_id: string | null;
}

// ── Blogs ─────────────────────────────────────────────────────────────────────

export interface Blog {
  id: string;
  name: string;
  url: string;
  feed_url: string;
  description?: string;
  parser: string;
  created_at: string;
  post_count: number;
}

export interface BlogPost {
  id: string;
  blog_id: string;
  title: string;
  url: string;
  author?: string;
  published_at?: string;
  description?: string;
  content?: string;
  content_md?: string;         // Ollama-formatted markdown
  figures?: string[];          // image URLs extracted from the page
  references_json?: string;    // JSON: [{title, url}]
  summary?: string;
  reading_status: "unread" | "reading" | "read";
  imported: boolean;
  created_at: string;
  updated_at: string;
  blog_name?: string;
}

export type AnnotationColor = "yellow" | "green" | "blue" | "red" | "purple";

export interface Annotation {
  id: string;
  page_number: number;
  highlighted_text: string;
  color: AnnotationColor;
  note: string;
  position_json: string;
  created_at: string;
  updated_at: string;
}

// ── Research Gaps (T29) ───────────────────────────────────────────────────────

export interface ResearchGapsRequest {
  topic: string;
  project_id?: string;
  paper_ids?: string[];
}

export interface ResearchGapsResponse {
  analysis: string;
  papers_considered: number;
  topic: string;
}

// ── Venues (T30) ──────────────────────────────────────────────────────────────

export interface VenueOut {
  name: string;
  count: number;
  years: number[];
}

// ── Claims ────────────────────────────────────────────────────────────────────

export interface Claim {
  id: string;
  text: string;
  type: "claim" | "hypothesis" | "finding" | "method" | "limitation";
}

// ── Ideogram (text-to-image tool) ─────────────────────────────────────────────
// Structured "boxes" caption schema Ideogram 4 expects. Boxes use
// bbox = [y_min, x_min, y_max, x_max] on a 0–1000 grid, origin top-left.

export type IdeogramElementType = "text" | "object";

export interface IdeogramElement {
  type: IdeogramElementType;
  bbox: [number, number, number, number]; // [y_min, x_min, y_max, x_max], 0–1000
  text?: string;        // present for text elements
  desc?: string;
  color_palette?: string[];
}

export interface IdeogramStyle {
  aesthetics?: string;
  lighting?: string;
  medium?: string;
  photo?: string;       // exactly one of photo | art_style
  art_style?: string;
  color_palette?: string[];
}

export interface IdeogramCaption {
  high_level_description?: string;
  style_description?: IdeogramStyle;
  compositional_deconstruction: {
    background: string;
    elements: IdeogramElement[];
  };
}

export type IdeogramPreset = "V4_TURBO_12" | "V4_DEFAULT_20" | "V4_QUALITY_48";

export interface IdeogramSessionStatus {
  status: string;       // starting | ready | error | stopped
  job_id: string | null;
  error_message?: string | null;
}

export interface IdeogramGenerateBody {
  prompt?: string;
  caption_json?: IdeogramCaption | null;
  width: number;
  height: number;
  seed: number;
  sampler_preset: IdeogramPreset;
  magic_prompt?: boolean;
}

export interface IdeogramGenerateResult {
  image_base64: string;
  seed: number;
  caption: IdeogramCaption | string;
}

// ── Concepts (interactive visualisations on PDF pages) ───────────────────────

export type ConceptType = "formula" | "graph" | "2d-text" | "2d-anim";

export interface FormulaSpec {
  type: "formula";
  title: string;
  caption: string;
  main_latex: string;
  steps: { latex: string; explanation: string }[];
}

export interface GraphSpec {
  type: "graph";
  title: string;
  caption: string;
  chart_type: "lines" | "points" | "bars";
  x_label: string;
  y_label: string;
  /** JSON string: {series:[{name,color,points}]}, {points}, or {bars:[{label,value}]} */
  data_json: string;
}

export interface TextSpec {
  type: "2d-text";
  title: string;
  caption: string;
  body_markdown: string;
  citations: { label: string; source: string; url: string }[];
}

export interface AnimSpec {
  type: "2d-anim";
  title: string;
  caption: string;
  /** Function body returning { draw(ctx, w, h, time, dt) }; runs in a sandboxed iframe. */
  setup_code: string;
}

export type ConceptSpec = FormulaSpec | GraphSpec | TextSpec | AnimSpec;

export interface Concept {
  id: string;
  /** 0-based PDF page index */
  page: number;
  position: number;
  label: string;
  type: ConceptType;
  anchor: string;
  anchor_found: boolean;
  context: string;
  spec: ConceptSpec | null;
  spec_error: string | null;
}

export type ConceptsBackend = "claude-code" | "api";

/** Progress of the background job that generates every missing visualisation. */
export interface ConceptGeneration {
  total: number;
  done: number;
  failed: number;
  running: boolean;
}

// ── Conference explorer ───────────────────────────────────────────────────────

export type ConfState = "none" | "queued" | "fetching" | "normalising" | "embedding" | "ready" | "partial" | "unavailable" | "error";
export type Sector = "A" | "I";

export interface ConfArea {
  index: number;
  name: string;
  short: string;
  color: string;
  count: number;
}

export interface ConfEdition {
  key: string;
  name: string;
  series: string;
  slug: string;
  field: string;
  year: number;
  source: "miniconf" | "papercopilot";
  state: ConfState;
  progress?: number | null;
  message: string;
  papers?: number | null;
  institutions?: number | null;
  partial?: boolean;
  expected?: number | null;
}

export interface ConfCatalog {
  conferences: ConfEdition[];
  areas: { name: string; short: string; color: string }[];
  defaults: string[];
}

export interface ConfStatus {
  key: string;
  name: string;
  state: ConfState;
  progress?: number;
  message?: string;
  papers?: number;
}

export interface ConfInstBrief {
  name: string;
  slug: string;
  sector: Sector;
  papers: number;
  rank: number;
}

export interface ConfOverview {
  key: string;
  name: string;
  series: string;
  year: number;
  field: string;
  source: string;
  source_url: string;
  fetched_at: string;
  partial: boolean;
  expected: number | null;
  papers: number;
  institutions: number;
  with_institution: number;
  with_industry: number;
  areas_ready: boolean;
  decisions: { label: string; count: number }[];
  areas: ConfArea[];
  top_academia: ConfInstBrief[];
  top_industry: ConfInstBrief[];
  status: ConfStatus;
}

export interface ConfInstRow {
  name: string;
  slug: string;
  sector: Sector;
  rank: number;
  area_rank: number | null;
  papers: number;
  fractional: number;
  count: number;
  share: number;
  of_own: number | null;
  areas: number[];
}

export interface ConfPaper {
  id: string;
  title: string;
  area: number;
  decision: string;
  track: string;
  session: string;
  url: string;
  forum: string;
  institutions: { name: string; slug: string; sector: Sector }[];
  more_institutions: number;
  authors: number;
  match?: number;
  library_id?: string | null;
}

export interface ConfPaperDetail extends ConfPaper {
  abstract: string;
  native_topic: string;
  keywords: string[];
  author_list: { name: string; institutions: string[] }[];
  conference: string;
  year: number;
  similar?: ConfPaper[];
}

export interface ConfInstitution {
  name: string;
  slug: string;
  sector: Sector;
  rank: number;
  sector_rank: number | null;
  papers: number;
  fractional: number;
  share: number;
  areas: ConfArea[];
  conference_areas: ConfArea[];
  collaborators: (ConfInstBrief & { shared: number })[];
  authors: { name: string; papers: number }[];
  paper_list: ConfPaper[];
}

export interface ConfTopicInst extends ConfInstBrief {
  count: number;
  of_own: number;
}

export interface ConfTopic {
  query: string;
  mode: "semantic" | "keyword";
  k: number;
  total: number;
  with_industry: number;
  areas: ConfArea[];
  academia: ConfTopicInst[];
  industry: ConfTopicInst[];
  papers: ConfPaper[];
}

// Search across all loaded conferences (/conferences/search/*)

export interface ConfSearchConf {
  key: string;
  name: string;
  series: string;
  slug: string;
  field: string;
  year: number;
  papers: number;
}

export interface ConfSearchPaper extends ConfPaper {
  conf_key: string;
  conf_name: string;
  conf_year: number;
  title_match?: "exact" | "prefix" | "phrase" | "words" | "most words";
  author_institutions?: string[];
  author_position?: number;
}

export interface ConfAuthor {
  name: string;
  folded: string;
  score: number;
  papers: number;
  conference_count: number;
  coauthors: number;
  institutions: { name: string; sector: Sector; papers: number }[];
  /** Filled only when the papers fall into groups sharing no institution and no co-author. */
  identities: { papers: number; institutions: string[]; conferences: string[] }[];
  conferences: (ConfSearchConf & { papers_by_author: ConfSearchPaper[] })[];
  more_papers: number;
}

export interface ConfSearch {
  query: string;
  kind: "all" | "paper" | "author";
  suggested: "paper" | "author" | "topic";
  conferences: ConfSearchConf[];
  ms: number;
  papers?: {
    query: string;
    title: ConfSearchPaper[];
    title_total: number;
    semantic: ConfSearchPaper[];
    semantic_ready: boolean;
    conferences: ConfSearchConf[];
    /** Folded word forms to mark in titles. */
    highlight: { words: string[]; prefixes: string[] };
    /** The query with typos corrected, when that changed it. */
    corrected: string | null;
  };
  authors?: {
    query: string;
    total: number;
    authors: ConfAuthor[];
    highlight: { words: string[]; prefixes: string[] };
    corrected: string | null;
  };
}

export interface ConfSearchTopicInst {
  name: string;
  sector: Sector;
  count: number;
  papers: number;
  of_own: number;
  conferences: { key: string; count: number; slug: string }[];
}

export interface ConfSearchTopic {
  query: string;
  corrected: string | null;
  k: number;
  threshold: number | null;
  total: number;
  conferences: (ConfSearchConf & { count: number; per_1k: number; best: number | null; top: ConfSearchPaper[] })[];
  skipped: (ConfSearchConf & { reason: string })[];
  trend: { series: string; slug: string; points: { year: number; key: string; count: number; per_1k: number; papers: number }[] }[];
  areas: ConfArea[];
  with_industry: number;
  with_institution: number;
  academia: ConfSearchTopicInst[];
  industry: ConfSearchTopicInst[];
  papers: ConfSearchPaper[];
}
