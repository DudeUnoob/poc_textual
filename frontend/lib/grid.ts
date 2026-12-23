export type Row = { id: string; label: string; top: number; bottom: number };
export type Column = { id: string; label: string; left: number; right: number; field: string };
export type Layout = { rows: Row[]; columns: Column[]; cells: Record<string, string> };
export type Draft = { layout: Layout; templateId: number | null; templateVersion: number | null };
export type Template = {
  url: string | null;
  id: number;
  name: string;
  version: number;
  layout: Layout;
};
export type Link = { name: string; url: string };
export type Doc = Draft &
  Link & {
    id: number | null;
    image: string;
    saveUrl: string;
    version: number;
    warnings: string[];
    detected: Layout;
    batchId?: number;
    suggestions?: Record<string, Record<string, string>>;
    runs: { version: number; status: string }[];
  };
export type Axis = "row" | "column";
export type Mode = Axis | "cell";
export type Edge = 0 | 1;
export type Range = [number, number];

export const percent = (n: number) => n * 100 + "%";
export const limit = (x: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, x));
export const cellKey = (r: Row, c: Column) => r.id + ":" + c.id;
export const versionOf = (t: Template) => t.name + " · v" + t.version;
export const sizeOf = (layout: Layout) =>
  layout.columns.length + " columns, " + layout.rows.length + " rows";
export const isNamed = (c: Column) => !!c.field.trim();

export function rangesOf(layout: Layout, axis: Axis): Range[] {
  return axis === "row"
    ? layout.rows.map((r) => [r.top, r.bottom])
    : layout.columns.map((c) => [c.left, c.right]);
}

function withRanges(layout: Layout, axis: Axis, pairs: Range[]): Layout {
  return axis === "row"
    ? {
        ...layout,
        rows: layout.rows.map((r, i) => ({ ...r, top: pairs[i][0], bottom: pairs[i][1] })),
      }
    : {
        ...layout,
        columns: layout.columns.map((c, i) => ({ ...c, left: pairs[i][0], right: pairs[i][1] })),
      };
}

/** A shared ruling moves both adjacent edges. An existing gutter stays as it is. */
export function moveEdge(layout: Layout, axis: Axis, i: number, edge: Edge, value: number) {
  const list = rangesOf(layout, axis);
  const [start, end] = list[i];
  const prev = list[i - 1],
    next = list[i + 1];
  const min = (r: Range) => Math.min(0.0005, (r[1] - r[0]) / 2);
  const inner = Math.min(0.0005, (end - start) / 2);
  if (edge === 0) {
    const shared = prev && Math.abs(prev[1] - start) < 1e-7;
    list[i][0] = limit(value, !prev ? 0 : shared ? prev[0] + min(prev) : prev[1], end - inner);
    if (shared) prev[1] = list[i][0];
  } else {
    const shared = next && Math.abs(next[0] - end) < 1e-7;
    list[i][1] = limit(value, start + inner, !next ? 1 : shared ? next[1] - min(next) : next[0]);
    if (shared) next[0] = list[i][1];
  }
  return withRanges(layout, axis, list);
}

export function insert(
  layout: Layout,
  axis: Axis,
  i: number,
  where: "before" | "after" | "split",
): Layout {
  const list = rangesOf(layout, axis);
  const [start, end] = list[i];
  let a = start,
    b = end;
  if (where === "split") {
    a = (start + end) / 2;
    list[i][1] = a;
  } else if (where === "before") {
    b = start;
    a = Math.max(list[i - 1]?.[1] ?? 0, b - (end - start));
  } else {
    a = end;
    b = Math.min(list[i + 1]?.[0] ?? 1, a + (end - start));
  }
  const base = withRanges(layout, axis, list);
  const at = where === "before" ? i : i + 1,
    id = crypto.randomUUID();
  if (axis === "row")
    return { ...base, rows: base.rows.toSpliced(at, 0, { id, label: "", top: a, bottom: b }) };
  return {
    ...base,
    columns: base.columns.toSpliced(at, 0, { id, label: "", field: "", left: a, right: b }),
  };
}

export function without(layout: Layout, axis: Axis, id: string): Layout {
  return {
    rows: axis === "row" ? layout.rows.filter((r) => r.id !== id) : layout.rows,
    columns: axis === "column" ? layout.columns.filter((c) => c.id !== id) : layout.columns,
    cells: Object.fromEntries(
      Object.entries(layout.cells).filter(([key]) => key.split(":")[axis === "row" ? 0 : 1] !== id),
    ),
  };
}

/** Number every row after this one, counting on from its printed line. */
export function countOn(layout: Layout, from: number): Layout {
  const first = Number(layout.rows[from].label);
  return {
    ...layout,
    rows: layout.rows.map((r, i) => (i > from ? { ...r, label: String(first + i - from) } : r)),
  };
}

export function nearest(list: Range[], p: number) {
  return list.reduce((best, [a, b], i) => {
    const [lo, hi] = list[best];
    return Math.abs(limit(p, a, b) - p) < Math.abs(limit(p, lo, hi) - p) ? i : best;
  }, 0);
}

/** The printed rule beside `value`, if one was found within `reach`. */
export function snap(rules: Range[], value: number, reach: number) {
  let best = value,
    gap = reach;
  for (const x of rules.flat()) {
    if (Math.abs(x - value) < gap) {
      best = x;
      gap = Math.abs(x - value);
    }
  }
  return best;
}

const sameLines = (a: Layout, b: Layout) =>
  a.rows.length === b.rows.length && a.rows.every((r, i) => r.label === b.rows[i].label);

/** A template brings its grid and names. A page with its own printed lines keeps their numbers. */
export function fromTemplate(source: Template, page: Layout, keepLines: boolean): Draft {
  const { rows, columns } = source.layout;
  const keep = keepLines && rows.length === page.rows.length && !sameLines(source.layout, page);
  return {
    layout: {
      rows: keep ? rows.map((r, i) => ({ ...r, label: page.rows[i].label })) : rows,
      columns,
      cells: {},
    },
    templateId: source.id,
    templateVersion: source.version,
  };
}

export const matchesTemplate = (draft: Draft, t: Template) =>
  draft.templateId === t.id &&
  draft.templateVersion === t.version &&
  JSON.stringify(draft.layout.rows) === JSON.stringify(t.layout.rows) &&
  JSON.stringify(draft.layout.columns) === JSON.stringify(t.layout.columns);
