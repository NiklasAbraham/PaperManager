/** Citation counts (backend services/citation_counts.py): per-year rate and the source line. */

const SOURCE_LABEL: Record<string, string> = { openalex: "OpenAlex", semanticscholar: "Semantic Scholar" };

/** Count divided by the paper's age in years (at least one), one decimal; null without a year. */
export function citationsPerYear(count: number | null | undefined, year: number | null | undefined,
                                 now: Date = new Date()): number | null {
  if (count == null || !year) return null;
  const age = Math.max(1, now.getFullYear() - year);
  return Math.round((count / age) * 10) / 10;
}

/** "OpenAlex, 29 Nov 2026" from the stored source and ISO time, or "" when neither is known. */
export function citationSourceLine(source?: string | null, updatedAt?: string | null): string {
  const name = source ? SOURCE_LABEL[source] ?? source : "";
  const when = updatedAt ? new Date(updatedAt) : null;
  const date = when && !isNaN(when.getTime())
    ? when.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" })
    : "";
  return [name, date].filter(Boolean).join(", ");
}
