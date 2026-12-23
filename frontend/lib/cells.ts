import type { Carried, Change, ClaimField, Column, Edit, Span } from "./review";

/** What the reviewer decided about a cell. "value" means the text in the cell stands, even when empty. */
export type Mark = "value" | "blank" | "unreadable" | "deferred";
export type Draft = { value: string; mark: Mark };

/** One cell of the row being reviewed. */
export type Cell = {
  column: Column;
  /** The reading under review. A cell the reader never returned has none until it is saved. */
  field?: ClaimField;
  /** Already accepted or finished, so it is shown and not asked about again. */
  settled: boolean;
  start: string;
  /** Where the cell starts. A finished cell that nobody could read stays that way until changed. */
  mark: Mark;
  /** The reader returned nothing at all for this cell. */
  unread: boolean;
  carried?: Carried;
  /** Why this cell deserves a second look, in plain words. */
  looks: string[];
  second?: { model: string; value: string };
  template?: string;
  sure?: { word: string; percent?: number };
  history: Change[];
  span?: Span;
};

// Household and identity fields. A blank here is worth a look; a blank occupation usually is not.
const KEY = /^(surname|given name|age|gender|sex|race|relation)/i;
const PLAIN: Record<string, string> = {
  "row marked partial": "The reader found this row only partly legible.",
  "row marked illegible": "The reader found this row illegible.",
  "conflicting extraction passes": "Two passes by the same model disagreed here.",
};
// Said elsewhere on the screen, or true of every cell.
const QUIET =
  /^(missing value|uncalibrated confidence|no model confidence|line number inferred|Missing reading)/;

/** Warnings that apply to every field of the row. They are said once. */
export function rowWarnings(edit: Edit): string[] {
  const { fields } = edit.claim;
  if (fields.length < 2) return [];
  return fields[0].reasons.filter(
    (r) => !QUIET.test(r) && fields.every((f) => f.reasons.includes(r)),
  );
}

function sureness(edit: Edit, field: ClaimField) {
  if (field.confidence === "unknown") return undefined;
  const score = edit.all_fields.find((d) => d.field_name === field.field_name)?.probability;
  return {
    word: field.confidence,
    percent: score == null ? undefined : Math.round(score * 100),
  };
}

export function rowCells(edit: Edit, columns: Column[]): Cell[] {
  const { claim, sheet, other, pageLayout } = edit;
  const row = sheet.rows.find((r) => r.line === claim.lease_key.line_number);
  const shared = rowWarnings(edit);
  return columns.map((column) => {
    const field = claim.fields.find((f) => f.field_name === column.name);
    const drawn = row?.cells[sheet.columns.findIndex((c) => c.name === column.name)];
    const mapped = pageLayout?.fields[column.name];
    const span = mapped?.span ?? column.span ?? undefined;
    if (!field && drawn?.status)
      return {
        column,
        settled: true,
        start: drawn.value ?? "",
        mark: "value",
        unread: false,
        looks: [],
        history: [],
        span,
      };

    const source = edit.all_fields.find((d) => d.field_name === column.name);
    const unread = !field || (source?.source_pass === "missing" && !field.value && field.can_defer);
    const value = field?.value ?? "";
    const carried = value ? undefined : (drawn?.carried ?? undefined);
    const looks: string[] = [];
    const second =
      other && field && !unread && other.agrees[column.name] === false
        ? { model: modelName(other.model), value: other.values[column.name] ?? "" }
        : undefined;
    // How sure the model was says nothing about a value somebody else typed.
    const sure =
      field && !unread && !carried && value === (field.ai_value ?? "")
        ? sureness(edit, field)
        : undefined;
    if (unread && column.asked && !carried && !claim.reopened)
      looks.push("The reader returned nothing here. Type what the scan shows.");
    if (field && !claim.reopened) {
      if (second) looks.push("The two models read this differently.");
      if (!unread && !carried && !value && KEY.test(column.name) && !column.note)
        looks.push("The reader saw a blank. Check the scan.");
      if (sure?.word === "low") looks.push("The model wasn’t sure of this one.");
      for (const reason of field.reasons)
        if (!shared.includes(reason) && !QUIET.test(reason)) looks.push(PLAIN[reason] ?? reason);
    }
    return {
      column,
      field,
      settled: false,
      start: value || (carried?.value ?? ""),
      mark: field?.status === "unreadable" ? "unreadable" : "value",
      unread,
      carried,
      looks,
      second,
      template: mapped?.reading != null && mapped.reading !== value ? mapped.reading : undefined,
      sure,
      history: field ? (edit.histories[field.candidate_id] ?? []) : [],
      span,
    };
  });
}

/** Columns the reader was asked for, plus the ones this reviewer added, in workbook order. */
export function shownColumns(edit: Edit, added: string[]): Column[] {
  return [...edit.sheet.columns, ...edit.sheet.more.filter((c) => added.includes(c.name))].sort(
    (a, b) => a.rank - b.rank,
  );
}

/** Whether somebody else has since changed a value this reviewer settled on. */
export function changedBy(history: Change[], me: string): string | undefined {
  const finals = history.filter((h) => ["confirmed", "corrected", "unreadable"].includes(h.action));
  const latest = finals.at(-1),
    mine = finals.filter((h) => h.reviewer === me).at(-1);
  return mine && latest && latest.reviewer !== me && latest.value !== mine.value
    ? latest.reviewer
    : undefined;
}

/** The line the queue will most likely hand out next, so its strip can be loaded early. */
export function nextLine(edit: Edit): number | undefined {
  return edit.sheet.rows.find((r) => r.open && !r.deferred && r.line > edit.line_number)?.line;
}

export const said = (value: string | null | undefined) => value || "blank";
export const when = (at: string) => at.slice(0, 16).replace("T", " ") + " UTC";

/** "Default · claude-opus-5-6" is for run lists. In a sentence it is "Claude Opus 5.6". */
export function modelName(label: string) {
  return label
    .split(/ · |\//)
    .at(-1)!
    .replace(/(\d)-(?=\d)/g, "$1.")
    .split("-")
    .map((word) => (word === "gpt" ? "GPT" : word.charAt(0).toUpperCase() + word.slice(1)))
    .join(" ");
}
