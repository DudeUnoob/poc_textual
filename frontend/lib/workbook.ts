export type Cell = [string | null, string | null, string | null, string, number];
export type Book = {
  filename: string;
  sha256: string;
  sheets: { name: string; state: string }[];
  sheet: number;
  rows: Record<number, Record<number, Cell>>;
  letters: string[];
  height: number;
  width: number;
  hidden: number[];
  hiddenColumns: number[];
  filter: string | null;
  merges: string[];
  formats: string[];
  formulaCount: number;
  missingCaches: number;
};
export type Profile = {
  format: "census-map-v1";
  profile: string;
  version: number;
  unit: string;
  headings: string[];
  fields: string[];
};
export const units = [
  "Unknown",
  "Entry",
  "Person",
  "Household",
  "Dwelling",
  "Continuation",
  "Summary",
];

export const normalize = (s: string) => s.toLowerCase().trim().replace(/\s+/g, " ");
export const valueOf = (cell?: Cell) => cell?.[2] ?? cell?.[1] ?? cell?.[0] ?? "";
export const rowValues = (b: Book, n: number) =>
  b.letters.map((_, i) => valueOf(b.rows[n]?.[i + 1]));

export function repeated(values: string[]) {
  const seen = new Set<string>(),
    twice = new Set<string>();
  for (const v of values.map(normalize)) {
    if (v && seen.has(v)) twice.add(v);
    seen.add(v);
  }
  return twice;
}

/** The row in the first thirty that reads most like known column names. */
export function findHeader(b: Book, fields: string[]) {
  const known = new Set(fields.map(normalize));
  let best = 1,
    peak = -1;
  for (let n = 1; n <= Math.min(30, b.height); n++) {
    const score = rowValues(b, n).reduce(
      (a, h) => a + (known.has(normalize(h)) ? 6 : /[a-z]/i.test(h) ? 1 : 0),
      0,
    );
    if (score > peak) {
      best = n;
      peak = score;
    }
  }
  return best;
}

/** Name a column only when its heading matches a field exactly and no other column shares it. */
export function exactNames(b: Book, header: number, fields: string[]) {
  const headings = rowValues(b, header),
    shared = repeated(headings);
  return headings.map((h, i) =>
    shared.has(normalize(h)) || b.rows[header]?.[i + 1]?.[2]
      ? ""
      : (fields.find((f) => normalize(f) === normalize(h)) ?? ""),
  );
}

export function findProblems(b: Book, header: number, names: string[]) {
  const problems: { row: number; issue: string }[] = [];
  const labels = rowValues(b, header);
  const line = names.findIndex((m) => normalize(m) === "line number");
  const numbered = names.filter((m) => normalize(m) === "line number").length === 1;
  const hidden = new Set(b.hidden);
  let last: number | undefined;
  for (let n = header + 1; n <= b.height; n++) {
    const values = rowValues(b, n),
      filled = values.filter((v) => v.trim());
    const issues: string[] = [];
    if (hidden.has(n)) issues.push("Hidden");
    if (!filled.length) issues.push("Blank or table break");
    else if (values.every((v, i) => v === labels[i])) issues.push("Repeated header");
    else if (filled.slice(0, 2).some((v) => /^(?:grand )?(?:total|subtotal|summary)\b/i.test(v)))
      issues.push("Possible total");
    else {
      if (numbered) {
        const label = values[line].trim();
        if (!/^\d{1,6}$/.test(label)) issues.push("Missing or unclear printed line");
        else {
          const num = Number(label);
          if (last !== undefined && num !== last + 1)
            issues.push(
              num > last
                ? "Gap in printed lines"
                : num === last
                  ? "Same line as the row above"
                  : "Lines start again at " + num,
            );
          last = num;
        }
      }
      if (values.some((v) => v.includes("\n"))) issues.push("Multiple lines in one cell");
    }
    if (Object.values(b.rows[n] ?? {}).some((c) => c[2] !== null)) issues.push("Formula");
    if (issues.length) problems.push({ row: n, issue: issues.join(", ") });
  }
  return { problems, numbered };
}

export const validVersion = (n: number) => Number.isInteger(n) && n >= 1 && n <= 9999;

/** Accept a saved set of names only for a sheet with the same headings in the same order. */
export function readProfile(text: string, headings: string[]): Profile {
  const p = JSON.parse(text);
  if (
    p?.format !== "census-map-v1" ||
    JSON.stringify(p.headings) !== JSON.stringify(headings) ||
    !units.includes(p.unit) ||
    typeof p.profile !== "string" ||
    p.profile.length > 120 ||
    !validVersion(p.version) ||
    !Array.isArray(p.fields) ||
    p.fields.length !== headings.length ||
    p.fields.some((x: unknown) => typeof x !== "string" || x.length > 120)
  )
    throw Error(
      "These names belong to a sheet with different headings, so they were not used. Check the spelling and order of the header row.",
    );
  return p;
}

export function download(content: Blob | object, name: string) {
  const blob =
    content instanceof Blob
      ? content
      : new Blob([JSON.stringify(content)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}
