# Project wiki

!!! info "Contributed by Jonathan Notter"
    The project wiki comes from [Jonathan Notter](https://github.com/JoniNo31)
    ([#37](https://github.com/NiklasAbraham/PaperManager/pull/37)).

Every project can have its own **wiki**: a small set of linked pages that the language model writes from the
project's papers and keeps up to date. The idea is Andrej Karpathy's "LLM wiki": instead of re-reading the
papers for every question, the model compiles them once into pages you can read, edit and ask questions of.

A wiki has four kinds of page:

- **Overview**: what the project is about, the main lines of work, how the key concepts relate, the central
  results, where the papers disagree and which questions are open.
- **Concept pages**: one per key concept (a method, a quantity, a dataset), with what the project's papers do
  with it and find.
- **Index**: the list of all pages. Written by the app, not by the model.
- **Log**: what was added and when, newest first. Also written by the app.

Pages link to each other with `[[wikilinks]]` and cite papers as ordinary links (*Ho et al. 2020*) that open the
paper in your library. The model never sees a paper id: it cites by a short label and the app turns the label back
into the link, so a citation always points to a real paper.

## Building one

Open **Projects**, pick a project and click **Wiki** next to *Concept map*. A project without a wiki shows
**Build wiki** and a model choice (the fast default, or Claude). The build works in batches of six papers: for
each batch the model plans which concept pages to create or update, writes each page in full, rewrites the
overview and adds a log entry. A bar shows progress; **Stop** ends it after the current step. Reference stubs
(papers that exist only because another paper cites them) are skipped.

- **Update (n new)** compiles the papers added since.
- **Rebuild** starts over: every page that nobody edited by hand is deleted and every paper is compiled again.
  The log stays.
- The person who clicks Build becomes the wiki's **owner**: background updates use their model choice and keys.

!!! warning "Cost"
    A build makes about eight model calls per six papers, so a project of several hundred papers is a few hundred
    calls. Try it on a small project first and check the [token ledger](tokens.md). To spend nothing, build with
    a model on your own GPU (below).

### Choosing the model

The model list next to **Build wiki** has the fast default and your Claude keys. If the server owner runs a model on
their own GPU behind the LiteLLM proxy, a fourth choice appears: **Inkling-2-Mini (own GPU)**. It is a named choice:
it is never retried on a paid provider when the GPU is busy or down (the *fast* model falls back to Claude Haiku when
`AI_FALLBACK` is on), it costs no tokens, and the build waits its turn, because that GPU serves one request at a time.
A large project therefore takes hours, and other users of the same GPU wait behind it.

Next to the title a small status line shows whether Inkling is **on** and **reachable** (and the proxy's answer time). An
admin can **turn it off** and on again there; while it is off the option is greyed out and a build that was started with it
stops with an error. The server's default is `INKLING_ENABLED` in `.env` (off unless set); the page's switch overrides it
until cleared. `INKLING_MODEL` names the model on the proxy. The line under the header says which model the wiki was
last started with.

## Keeping it up to date

Once a project has a wiki, new papers are worked in automatically: every ten minutes the server looks for built
wikis with new papers (it waits 30 minutes for a paper without a summary) and updates them. Nothing is spent on a
project until someone has pressed **Build wiki** once. The server owner can switch this off with
`WIKI_AUTO=false` in `.env`.

## Saving answers into it

Under every chat answer and on every finished [report](reports.md) there is **→ wiki**. Pick a project and the
answer is queued; the next job files it into the concept pages it belongs to. The wiki has to exist already.

## Editing

Open a page and click **Edit** to change the overview or a concept page by hand. Your edit is kept: when the
model updates that page later it is told that a person edited it and must keep your wording and claims, and the
page list marks it with ✎. **Undo last change** swaps the page with its previous version, whether the last change
was yours or the model's. Index and log cannot be edited, and nothing can be edited while a job runs. A member of
a project with the *read* role can read the wiki but not change it.

## Asking questions of it

In the [knowledge chat](chat.md), `@project:name` now also brings the wiki of that project: the list of its pages
with their summaries and, in full, the overview and the concept pages that best match your question (up to about
24,000 characters). The chat starts from the compiled knowledge and checks details in the papers. The trace shows
a row "Reading the wiki of project …".

## Exporting

**↓ Obsidian vault** downloads a zip with one folder: `index.md`, `overview.md`, `log.md` and `concepts/*.md`,
each with YAML front matter. `[[links]]` resolve by file name in Obsidian, and paper links become absolute links
to your PaperManager.

## See also

- [Concept map](reading-tools.md): the wiki's planner is shown the project's concept map names.
- [Reports](reports.md) and [Knowledge chat](chat.md): the sources you can file into a wiki.
- Developer context: `.specs/024_project_wiki.md`.
