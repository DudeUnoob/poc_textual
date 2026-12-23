import { memo } from "react";
import { Check, X } from "lucide-react";
import { Avatar } from "./ui";
import type { Column, Sheet, SheetCell, SheetRow } from "../lib/review";
import { said, type Cell, type Draft } from "../lib/cells";
import type { Activity } from "../lib/types";

/** The line column, up to and including the margin rule. The desk keeps the same margin. */
const LINE = 68;

type State = { kind: string; tag: string };

/** One word or two under the value, so no state is told by color alone. */
function stateOf(cell: Cell, draft: Draft, seen: boolean): State {
  if (cell.settled) return { kind: "settled", tag: "accepted" };
  if (draft.mark === "unreadable") return { kind: "marked", tag: "can’t read" };
  if (draft.mark === "deferred") return { kind: "marked", tag: "come back later" };
  if (draft.mark === "blank") return { kind: "marked", tag: "blank on the scan" };
  if (draft.value !== cell.start)
    return {
      kind: "edited",
      tag: cell.unread ? "typed in" : "read as " + said(cell.field?.ai_value),
    };
  if (cell.carried) return { kind: "carried", tag: "from " + cell.carried.origin };
  if (cell.unread && cell.column.asked) return { kind: "unread", tag: "not read" };
  if (seen && cell.looks.length) return { kind: "", tag: "looked at" };
  if (cell.second) return { kind: "look", tag: "models differ" };
  if (cell.looks.length) return { kind: "look", tag: "check" };
  if (cell.column.note && !draft.value)
    return { kind: "note", tag: cell.history.length ? "not marked" : "not marked?" };
  return { kind: "", tag: "" };
}

function Context({ cell, open, column }: { cell?: SheetCell; open: boolean; column: Column }) {
  if (cell?.value) return <>{cell.value}</>;
  if (cell?.status === "unreadable") return <em>can’t read</em>;
  if (!open) return column.note ? <em>not marked</em> : null;
  if (cell?.carried)
    return <em title={"Carried down from " + cell.carried.origin}>{cell.carried.value}</em>;
  if (!cell?.status) return column.asked ? <em>not read</em> : null;
  return column.note ? <em>not marked?</em> : null;
}

const Line = memo(function Line({
  row,
  columns,
  names,
  href,
  open,
  who,
  saved,
  active,
}: {
  row: SheetRow;
  columns: Column[];
  names: string[];
  href: string;
  open: (line: number, column?: string) => void;
  who?: string;
  saved: boolean;
  active?: string;
}) {
  return (
    <tr
      className={(row.open ? "open" : "done") + (saved ? " saved" : "")}
      onClick={(e) => {
        const cell = (e.target as Element).closest("td");
        open(row.line, cell?.dataset.column);
      }}
    >
      <th scope="row">
        <a
          href={href}
          onClick={(e) => {
            if (e.metaKey || e.ctrlKey || e.shiftKey) return e.stopPropagation();
            e.preventDefault();
          }}
        >
          <span className="sr">Open line </span>
          {row.line}
        </a>
        {who ? (
          <Avatar email={who} note="is on this line" />
        ) : (
          !row.open && <Check aria-label="Finished" />
        )}
      </th>
      {columns.map((column) => {
        const cell = row.cells[names.indexOf(column.name)];
        const value = <Context cell={cell} open={row.open} column={column} />;
        return (
          <td
            key={column.name}
            data-column={column.name}
            className={
              (column.name === active ? "here " : "") +
              (row.open && column.asked && !cell?.value && !cell?.status && !cell?.carried
                ? "unread"
                : "")
            }
            title={cell?.value && cell.value.length > 22 ? cell.value : undefined}
          >
            {value}
          </td>
        );
      })}
    </tr>
  );
});

function width(sheet: Sheet, column: Column) {
  const at = sheet.columns.findIndex((c) => c.name === column.name);
  // One long value should not stretch the column. It gets a tooltip.
  const lengths = sheet.rows.map((r) => r.cells[at]?.value?.length ?? 0).sort((a, b) => a - b);
  const longest = lengths[Math.floor(lengths.length * 0.95)] ?? 0;
  return Math.min(
    250,
    Math.max(column.label.length * 7.4 + 28, longest * 9.4 + 28, column.note ? 112 : 84),
  );
}

export function SheetTable({
  sheet,
  columns,
  cells,
  drafts,
  seen,
  line,
  active,
  others,
  savedLine,
  rowUrl,
  open,
  focus,
  type,
  remove,
}: {
  sheet: Sheet;
  columns: Column[];
  cells: Cell[];
  drafts: (cell: Cell) => Draft;
  /** Columns of this row the reviewer has been on and left. */
  seen: string[];
  line: number;
  active?: string;
  others: Activity[];
  savedLine?: number;
  rowUrl: (line: number) => string;
  open: (line: number, column?: string) => void;
  focus: (column: string) => void;
  type: (cell: Cell, value: string) => void;
  remove: (column: string) => void;
}) {
  const names = sheet.columns.map((c) => c.name);
  const widths = columns.map((c) => width(sheet, c));
  return (
    <table style={{ minWidth: widths.reduce((a, b) => a + b, LINE) }}>
      <colgroup>
        <col style={{ width: LINE }} />
        {columns.map((c, i) => (
          <col key={c.name} style={{ width: widths[i] }} />
        ))}
      </colgroup>
      <thead>
        <tr>
          <th scope="col">Line</th>
          {columns.map((c) => (
            <th
              key={c.name}
              scope="col"
              className={(c.name === active ? "here" : "") + (c.note ? " noted" : "")}
              title={c.note ?? c.name}
            >
              <span>{c.label}</span>
              {!names.includes(c.name) && (
                <button
                  type="button"
                  className="plain"
                  aria-label={"Remove the " + c.label + " column"}
                  onClick={() => remove(c.name)}
                >
                  <X />
                </button>
              )}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {sheet.rows.map((row) =>
          row.line === line ? (
            <tr key={row.line} className="active" aria-current="true">
              <th scope="row">{row.line}</th>
              {cells.map((cell) => {
                const { column, field } = cell,
                  draft = drafts(cell),
                  { kind, tag } = stateOf(
                    cell,
                    draft,
                    column.name !== active && seen.includes(column.name),
                  ),
                  id = field ? "value-" + field.candidate_id : "added-" + column.rank;
                return (
                  <td
                    key={column.name}
                    data-column={column.name}
                    className={kind + (column.name === active ? " here" : "")}
                  >
                    <label htmlFor={id}>{column.label}</label>
                    <input
                      id={id}
                      data-cell={column.name}
                      name={
                        cell.settled
                          ? undefined
                          : field
                            ? "value_" + field.candidate_id
                            : "added_value"
                      }
                      value={draft.mark === "value" ? draft.value : ""}
                      placeholder={draft.mark === "value" ? undefined : "—"}
                      readOnly={cell.settled}
                      aria-describedby={tag ? id + "-tag" : undefined}
                      autoComplete="off"
                      autoCapitalize="off"
                      spellCheck={false}
                      enterKeyHint="next"
                      onFocus={(e) => {
                        focus(column.name);
                        e.currentTarget.select();
                      }}
                      onChange={(e) => type(cell, e.target.value)}
                    />
                    <small id={id + "-tag"} className="tag">
                      {tag}
                    </small>
                    {field ? (
                      <>
                        <input type="hidden" name="candidate_id" value={field.candidate_id} />
                        <input
                          type="hidden"
                          name={"version_" + field.candidate_id}
                          value={field.version}
                        />
                        {draft.mark !== "value" && (
                          <input
                            type="hidden"
                            name={"resolution_" + field.candidate_id}
                            value={draft.mark}
                          />
                        )}
                        <noscript>
                          <select
                            name={"resolution_" + field.candidate_id}
                            aria-label={"Mark " + column.label}
                            defaultValue={cell.mark}
                          >
                            <option value="value">As typed</option>
                            <option value="blank">Blank on the scan</option>
                            <option value="unreadable">Can’t read it</option>
                            {field.can_defer && <option value="deferred">Come back later</option>}
                          </select>
                        </noscript>
                      </>
                    ) : (
                      !cell.settled && (
                        <>
                          <input type="hidden" name="added_field" value={column.name} />
                          <input type="hidden" name="added_resolution" value={draft.mark} />
                        </>
                      )
                    )}
                  </td>
                );
              })}
            </tr>
          ) : (
            <Line
              key={row.line}
              row={row}
              columns={columns}
              names={names}
              href={rowUrl(row.line)}
              open={open}
              who={others.find((o) => o.line === row.line)?.by}
              saved={row.line === savedLine}
              active={active}
            />
          ),
        )}
      </tbody>
    </table>
  );
}
