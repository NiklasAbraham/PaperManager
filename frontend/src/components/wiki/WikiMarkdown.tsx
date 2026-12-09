import ReactMarkdown from "react-markdown";
import type { Components } from "react-markdown";
import { Link } from "react-router-dom";
import { mdPlugins } from "../../lib/markdown";
import { MISSING, wikiLinksToMarkdown } from "./wikiLinks";

const components: Components = {
  a({ href, title, children, node: _node, ...rest }) {
    void _node;
    if (href && href.startsWith("/")) {
      const missing = title === MISSING;
      return (
        <Link to={href} className={missing ? "text-ink-3 decoration-dotted" : undefined}
          title={missing ? "This page has not been written yet" : undefined}>
          {children}
        </Link>
      );
    }
    return (
      <a {...rest} href={href} title={title} target="_blank" rel="noopener noreferrer">
        {children}
      </a>
    );
  },
};

/** A wiki page body: GFM and KaTeX, wikilinks and paper citations as router links. */
export default function WikiMarkdown({ markdown, projectId, known }: { markdown: string; projectId: string; known?: Set<string> }) {
  return (
    <div className="prose max-w-[72ch] text-ink prose-headings:text-ink prose-a:text-accent prose-a:no-underline hover:prose-a:underline">
      <ReactMarkdown {...mdPlugins} components={components}>
        {wikiLinksToMarkdown(markdown, projectId, known)}
      </ReactMarkdown>
    </div>
  );
}
