import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { listProjects } from "../../api/client";
import { fileIntoWiki } from "../../api/wiki";
import { errorMessage } from "../insights/ui";

type Project = { id: string; name: string };

/** "→ wiki": pick a project and queue this text to be worked into that project's wiki. */
export default function SaveToWiki({ title, markdown, origin, originId, defaultProjectId, buttonClassName }: {
  title: string;
  markdown: string;
  origin: "chat" | "report";
  originId?: string;
  defaultProjectId?: string | null;
  buttonClassName: string;
}) {
  const [open, setOpen] = useState(false);
  const [projects, setProjects] = useState<Project[] | null>(null);
  const [projectId, setProjectId] = useState(defaultProjectId ?? "");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<Project | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open || projects) return;
    listProjects()
      .then((ps) => {
        setProjects(ps);
        if (!projectId && ps.length) setProjectId(ps[0].id);
      })
      .catch((e) => setError(errorMessage(e, "Could not load the projects")));
  }, [open, projects, projectId]);

  const save = async () => {
    setBusy(true);
    setError("");
    try {
      const r = await fileIntoWiki(projectId, { title, markdown, origin, origin_id: originId });
      setDone({ id: r.project_id, name: r.project_name });
      setOpen(false);
    } catch (e) {
      setError(errorMessage(e, "Could not save to the wiki"));
    } finally {
      setBusy(false);
    }
  };

  if (done) {
    return (
      <span className="text-xs text-ink-3">
        queued for the <Link className="text-accent hover:underline" to={`/projects/${done.id}/wiki`}>{done.name} wiki</Link>
      </span>
    );
  }

  return (
    <span className="relative inline-flex items-center gap-2">
      <button type="button" className={buttonClassName} onClick={() => setOpen((v) => !v)}
        title="Work this into a project's wiki: the LLM merges it into the pages it belongs to">
        → wiki
      </button>
      {open && (
        <span className="absolute bottom-full right-0 z-20 mb-1 flex w-72 flex-col gap-2 rounded-lg border border-line bg-raised p-3 text-left text-xs shadow-lg">
          <span className="font-medium text-ink">Save to a project wiki</span>
          {projects === null && !error ? <span className="text-ink-3">Loading projects…</span> : null}
          {projects && projects.length === 0 ? <span className="text-ink-3">No projects yet.</span> : null}
          {projects && projects.length > 0 ? (
            <select aria-label="Project" className="rounded border border-line bg-raised px-2 py-1 text-ink"
              value={projectId} onChange={(e) => setProjectId(e.target.value)}>
              {projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </select>
          ) : null}
          {error ? <span role="alert" className="text-coral">{error}</span> : null}
          <span className="flex justify-end gap-2">
            <button type="button" className="rounded px-2 py-1 text-ink-2 hover:text-accent" onClick={() => setOpen(false)}>Cancel</button>
            <button type="button" className="rounded bg-accent px-3 py-1 font-medium text-white disabled:opacity-40"
              disabled={busy || !projectId} onClick={save}>{busy ? "Saving…" : "Save"}</button>
          </span>
        </span>
      )}
    </span>
  );
}
