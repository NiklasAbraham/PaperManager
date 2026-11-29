const WIKILINK = /\[\[([^\]|\n]+)(?:\|([^\]\n]+))?\]\]/g;

/** Link title that marks a wikilink to a page that does not exist yet. */
export const MISSING = "wiki-missing";

/** `[[slug]]` / `[[slug|text]]` -> markdown links to the wiki page; a slug not in `known` is
 * marked missing (titled `wiki-missing`) so it renders muted. */
export function wikiLinksToMarkdown(markdown: string, projectId: string, known?: Set<string>): string {
  return markdown.replace(WIKILINK, (_m, target: string, text?: string) => {
    const slug = target.trim();
    const label = (text ?? slug).trim().replace(/[[\]]/g, "");
    const href = `/projects/${encodeURIComponent(projectId)}/wiki/${encodeURIComponent(slug)}`;
    return known && !known.has(slug) ? `[${label}](${href} "${MISSING}")` : `[${label}](${href})`;
  });
}
