import { useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from "react";
import {
  ArrowDown,
  ArrowRight,
  Check,
  CircleHelp,
  Clock,
  EyeOff,
  History,
  Keyboard,
  LocateFixed,
  Plus,
  Save,
} from "lucide-react";
import { Hidden, Menu, Token, useSession } from "./ui";
import { openKeys, useCommands, useKeysList, type Keys } from "./command";
import { isAway } from "../lib/nav";
import { useLease, type Change, type Edit, type View } from "../lib/review";
import {
  changedBy,
  modelName,
  nextLine,
  rowCells,
  rowWarnings,
  said,
  shownColumns,
  when,
  type Cell,
  type Draft,
  type Mark,
} from "../lib/cells";
import type { Activity } from "../lib/types";
import { Scan, type Echo } from "./scan";
import { SheetTable } from "./sheet";
import { Sureness } from "./sureness";

function Changes({ items }: { items: Change[] }) {
  return (
    <ul className="changes">
      {items.map((h, i) => (
        <li key={i}>
          <span>
            {h.action} <span className="value">{said(h.value)}</span>
          </span>
          <small>{h.reviewer + " · " + when(h.at)}</small>
        </li>
      ))}
    </ul>
  );
}

export function ReadOnly({ view: v, children }: { view: View; children: ReactNode }) {
  const { row: r, line_number: line } = v;
  const { user } = useSession();
  const changed = r.fields.flatMap((f) => {
    const by = changedBy(f.history, user.email);
    return by ? ["Changed by " + by + ". Check " + f.field_name + "."] : [];
  });
  return (
    <div className="desk">
      <Scan batch={v.batch.id} maxLine={v.batch.max_line} page={v.page_id} line={line}>
        {children}
      </Scan>
      <div className="cellbar">
        <div className="cell-facts">
          <p>
            <b>{"Page " + r.page_number + " · Line " + line + ", read-only."}</b>{" "}
            {r.holder_email
              ? r.holder_email + " is reviewing this row now."
              : "Nobody is reviewing this row right now."}
          </p>
        </div>
        <a
          className="button"
          href={"/batches/" + v.batch.id + "/rows/" + r.page_number + "/" + line}
        >
          Open to edit
        </a>
      </div>
      {changed.length > 0 && (
        <div className="row-notes">
          {changed.map((note) => (
            <p key={note}>{note}</p>
          ))}
        </div>
      )}
      <div className="sheet read-only">
        <table>
          <thead>
            <tr>
              <th>Column</th>
              <th>Now</th>
              <th>Model read</th>
              <th>History</th>
            </tr>
          </thead>
          <tbody>
            {r.fields.map((f) => (
              <tr key={f.candidate_id}>
                <th scope="row">{f.field_name}</th>
                <td className="value">{f.value ?? "—"}</td>
                <td className="value">{f.ai_value ?? "—"}</td>
                <td>{f.history.length ? <Changes items={f.history} /> : "No decisions yet"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

const deskKeys: Keys = [
  ["Save the row and open the next", "Ctrl Enter"],
  ["Next cell", "Enter"],
  ["Previous cell", "Shift Enter"],
  ["Next cell to check", "Alt ↓"],
  ["Copy from the line above", "Ctrl D"],
  ["Can’t read it", "Alt X"],
  ["Put the reading back", "Esc"],
  ["Edit inside the value", "F2"],
];

/** The cell as it would be saved now, for the scan to show under the handwriting. */
function echoOf(cell: Cell, draft: Draft): Echo {
  if (draft.mark === "unreadable") return { text: "can’t read", kind: "unread" };
  if (draft.mark === "deferred") return { text: "later", kind: "unread" };
  if (draft.value)
    return { text: draft.value, kind: draft.value === cell.start ? "value" : "changed" };
  if (cell.unread && draft.mark === "value") return { text: "not read", kind: "unread" };
  return { text: "blank", kind: "blank" };
}

/** Everything known about the cell in hand, and the two or three things you might do with it. */
function CellBar({
  cell,
  draft,
  line,
  set,
  ask,
}: {
  cell: Cell;
  draft: Draft;
  line: number;
  set: (draft: Draft) => void;
  ask: () => void;
}) {
  const { column, field, carried, second, template } = cell;
  const reading = field?.ai_value ?? "";
  const changed = draft.mark !== "value" || draft.value !== reading;
  const mark = (to: Mark) =>
    set({ value: draft.value || cell.start, mark: draft.mark === to ? "value" : to });
  const offer = (value: string) => (
    <button type="button" className="offer" onClick={() => set({ value, mark: "value" })}>
      Use <span className="value">{said(value)}</span>
    </button>
  );
  return (
    <div className="cellbar" role="group" aria-label={"About " + column.label}>
      <div className="cell-facts" aria-live="polite">
        <h2>{column.label}</h2>
        {cell.settled && <p>Already accepted, so there is nothing to do here.</p>}
        {carried && (
          <p>
            Blank on this line. The number comes from {carried.origin}, in the same household.
            {draft.value === carried.value && draft.mark === "value" ? (
              <button
                type="button"
                className="offer"
                onClick={() => set({ value: "", mark: "value" })}
              >
                Leave it blank
              </button>
            ) : (
              offer(carried.value)
            )}
          </p>
        )}
        {cell.looks.map((look) => (
          <p key={look} className="why">
            {look}
          </p>
        ))}
        {second && draft.value !== second.value && (
          <p>
            {second.model} read it as {offer(second.value)}
          </p>
        )}
        {template !== undefined && template !== second?.value && draft.value !== template && (
          <p>Reading from the template {offer(template)}</p>
        )}
        {column.note && <p className="why">{column.note}</p>}
        {changed && !cell.unread && !carried && (
          <p>
            The model read <span className="value">{said(reading)}</span>
            <button
              type="button"
              className="offer"
              onClick={() => set({ value: reading, mark: "value" })}
            >
              Put it back
            </button>
          </p>
        )}
        {cell.sure && (
          <button type="button" className="sure" onClick={ask}>
            {cell.sure.percent !== undefined
              ? cell.sure.percent + "% sure"
              : cell.sure.word + " confidence"}
            <CircleHelp aria-label="How sure is the model?" />
          </button>
        )}
        {cell.history.length > 0 && (
          <Menu
            label={"History of " + column.label}
            summary={
              <>
                <History /> {cell.history.length}
              </>
            }
          >
            <Changes items={cell.history} />
          </Menu>
        )}
      </div>
      {!cell.settled && (
        <div className="cell-marks">
          {(cell.unread || cell.mark === "unreadable") && !draft.value && (
            <button
              type="button"
              className="secondary"
              aria-pressed={draft.mark === "blank"}
              onClick={() => mark("blank")}
            >
              Blank on the scan
            </button>
          )}
          <button
            type="button"
            className="secondary"
            aria-pressed={draft.mark === "unreadable"}
            aria-keyshortcuts="Alt+X"
            title={"Nobody could read " + column.label + " on line " + line}
            data-keys="Alt X"
            onClick={() => mark("unreadable")}
          >
            <EyeOff />
            Can’t read it
          </button>
          {(!field || field.can_defer) && (
            <button
              type="button"
              className="secondary"
              aria-pressed={draft.mark === "deferred"}
              onClick={() => mark("deferred")}
            >
              <Clock />
              Come back later
            </button>
          )}
        </div>
      )}
    </div>
  );
}

export type Saving = "idle" | "saving" | "opening";

export function Desk({
  edit,
  others,
  saving,
  savedLine,
  error,
  save,
  open,
  skip,
  onEdits,
  children,
}: {
  edit: Edit;
  others: Activity[];
  saving: Saving;
  savedLine?: number;
  error: string;
  save: (form: FormData, action: string) => void;
  open: (line: number) => void;
  skip: ReactNode;
  onEdits: (unsaved: boolean) => void;
  children: ReactNode;
}) {
  const { claim, batch, sheet } = edit;
  const { run_id, page_id, line_number: line } = claim.lease_key;
  const { user } = useSession();
  const warning = useLease(claim);

  const store = "added-columns:" + batch.id;
  const [added, setAdded] = useState<string[]>([]);
  useEffect(() => {
    try {
      const saved: unknown = JSON.parse(localStorage.getItem(store) ?? "[]");
      if (Array.isArray(saved)) setAdded(saved.filter((name) => typeof name === "string"));
    } catch {
      /* Without storage the columns last as long as this screen. */
    }
  }, [store]);
  function keepColumns(next: string[]) {
    setAdded(next);
    try {
      localStorage.setItem(store, JSON.stringify(next));
    } catch {
      /* As above. */
    }
  }

  const columns = useMemo(() => shownColumns(edit, added), [edit, added]);
  const cells = useMemo(() => rowCells(edit, columns), [edit, columns]);
  const firstLook = (list: Cell[]) =>
    (list.find((c) => c.looks.length) ?? list.find((c) => !c.settled) ?? list[0])?.column.name;

  // A new row starts clean. The desk, the scan and the scroll position stay where they are.
  const [current, setCurrent] = useState(claim.submission_id);
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [seen, setSeen] = useState<string[]>([]);
  const [noted, setNoted] = useState(false);
  const [asking, ask] = useState(false);
  const [active, setActive] = useState(() => firstLook(cells));
  const wanted = useRef<string>(undefined);
  if (current !== claim.submission_id) {
    setCurrent(claim.submission_id);
    setDrafts({});
    setSeen([]);
    setNoted(false);
    ask(false);
    setActive(firstLook(cells));
  }
  const draftOf = (cell: Cell): Draft =>
    drafts[cell.column.name] ?? { value: cell.start, mark: cell.mark };
  const changed = (cell: Cell) => {
    const draft = draftOf(cell);
    return draft.mark !== cell.mark || draft.value !== cell.start;
  };
  const unsaved = noted || cells.some(changed);
  useEffect(() => onEdits(unsaved), [unsaved, onEdits]);
  function set(cell: Cell, draft: Draft) {
    setDrafts({ ...drafts, [cell.column.name]: draft });
    ask(false);
  }

  const form = useRef<HTMLFormElement>(null);
  const saveButton = useRef<HTMLButtonElement>(null);
  const sureness = useRef<HTMLDialogElement>(null);
  const input = (name?: string) =>
    Array.from(form.current?.querySelectorAll<HTMLInputElement>("[data-cell]") ?? []).find(
      (el) => el.dataset.cell === name,
    );
  useEffect(() => {
    const name = wanted.current && input(wanted.current) ? wanted.current : active;
    wanted.current = undefined;
    const el = input(name);
    el?.closest("tr")?.scrollIntoView({ block: "center", inline: "nearest" });
    el?.focus({ preventScroll: true });
    el?.closest("td")?.scrollIntoView({ block: "nearest", inline: "nearest" });
    // Runs once per row. The active cell is only a starting point.
  }, [claim.submission_id]);
  useEffect(() => {
    // The column's note can push the cell under the save bar on a phone.
    input(active)?.closest("td")?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [active]);
  const fresh = useRef<string>(undefined);
  useEffect(() => {
    if (fresh.current) input(fresh.current)?.focus();
    fresh.current = undefined;
  }, [added]);

  const cell = cells.find((c) => c.column.name === active) ?? cells[0];
  const toCheck = cells.filter(
    (c) =>
      c.looks.length && !seen.includes(c.column.name) && c.column.name !== active && !changed(c),
  );
  function visit(name: string) {
    if (name === active) return;
    if (active && !seen.includes(active)) setSeen([...seen, active]);
    setActive(name);
  }
  // Empty cells with no answer yet. Saving them says "blank on the page", so ask once.
  const unanswered = cells.filter((c) => {
    const draft = draftOf(c);
    return (
      ((c.unread && c.column.asked) || c.mark === "unreadable") &&
      !c.settled &&
      draft.mark === "value" &&
      !draft.value.trim()
    );
  });

  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (saving !== "idle") return;
    if (unanswered.length && !asking) return ask(true);
    const data = new FormData(e.currentTarget);
    const names = data.getAll("added_field"),
      answers = data.getAll("added_resolution");
    for (const c of unanswered)
      if (c.field) data.set("resolution_" + c.field.candidate_id, "blank");
      else answers[names.indexOf(c.column.name)] = "blank";
    data.delete("added_resolution");
    for (const answer of answers) data.append("added_resolution", answer);
    save(data, e.currentTarget.action);
  }
  function step(from: HTMLElement, by: number) {
    const all = Array.from(form.current?.querySelectorAll<HTMLInputElement>("[data-cell]") ?? []);
    const next = all[all.indexOf(from as HTMLInputElement) + by];
    if (next) next.focus();
    else if (by > 0) saveButton.current?.focus();
  }
  function nextCheck() {
    input(toCheck[0]?.column.name)?.focus();
  }

  const keys = useRef<(e: KeyboardEvent) => void>(undefined);
  keys.current = (e) => {
    // The command menu closes before this runs, so a key it used is marked rather than guessed.
    if (e.defaultPrevented || e.isComposing || isAway()) return;
    const command = e.ctrlKey || e.metaKey;
    if (command && e.key === "Enter") {
      e.preventDefault();
      form.current?.requestSubmit();
    } else if (e.altKey && e.key === "ArrowDown") {
      e.preventDefault();
      nextCheck();
    }
    const el = e.target;
    if (!(el instanceof HTMLInputElement) || !el.dataset.cell || !cell) return;
    const caret = el.selectionStart ?? 0,
      end = el.selectionEnd ?? 0,
      whole = caret === 0 && end === el.value.length;
    if (command && e.key.toLowerCase() === "d") {
      e.preventDefault();
      const above = sheet.rows[sheet.rows.findIndex((r) => r.line === line) - 1];
      const source = above?.cells[sheet.columns.findIndex((c) => c.name === cell.column.name)];
      const value = source?.value ?? source?.carried?.value;
      if (value && !cell.settled) set(cell, { value, mark: "value" });
    } else if (e.altKey && e.code === "KeyX" && !cell.settled) {
      e.preventDefault();
      const mark = draftOf(cell).mark === "unreadable" ? "value" : "unreadable";
      set(cell, { value: draftOf(cell).value, mark });
    } else if (command || e.altKey) {
      return;
    } else if (e.key === "Enter") {
      e.preventDefault();
      step(el, e.shiftKey ? -1 : 1);
    } else if (e.key === "Escape") {
      set(cell, { value: cell.start, mark: cell.mark });
    } else if (e.key === "F2") {
      e.preventDefault();
      el.setSelectionRange(el.value.length, el.value.length);
    } else if (!e.shiftKey && e.key === "ArrowRight" && (whole || caret === el.value.length)) {
      e.preventDefault();
      step(el, 1);
    } else if (!e.shiftKey && e.key === "ArrowLeft" && end === (whole ? el.value.length : 0)) {
      e.preventDefault();
      step(el, -1);
    }
  };
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => keys.current?.(e);
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);

  useKeysList("Reviewing a row", deskKeys);
  useCommands([
    {
      id: "save",
      name: "Save row and open the next",
      icon: <Save />,
      keys: "Ctrl Enter",
      run: () => form.current?.requestSubmit(),
    },
    ...(toCheck.length
      ? [
          {
            id: "check",
            name: "Go to the next cell to check",
            hint: toCheck.length + " on this row",
            icon: <ArrowDown />,
            keys: "Alt ↓",
            run: nextCheck,
          },
        ]
      : []),
    {
      id: "find",
      name: "Find this row on the scan",
      icon: <LocateFixed />,
      run: () => document.querySelector<HTMLElement>(".scan .find")?.click(),
    },
  ]);
  const [offline, setOffline] = useState(false);
  useEffect(() => {
    const check = () => setOffline(!navigator.onLine);
    check();
    window.addEventListener("online", check);
    window.addEventListener("offline", check);
    return () => {
      window.removeEventListener("online", check);
      window.removeEventListener("offline", check);
    };
  }, []);

  const compared = claim.fields.filter(
    (f) => edit.other?.agrees[f.field_name] !== undefined,
  ).length;
  const notes = [
    ...(offline
      ? ["You are offline. What you typed stays here. Save it when the connection is back."]
      : []),
    ...(claim.reopened
      ? [
          "Reopen this finished row. Saving adds a new decision under your name and keeps the history.",
        ]
      : []),
    ...cells.flatMap((c) => {
      const by = changedBy(c.history, user.email);
      return by ? ["Changed by " + by + ". Check " + c.column.label + "."] : [];
    }),
    ...rowWarnings(edit),
    ...(edit.expectsComparison && compared < claim.fields.length
      ? [
          "The second model has no reading for " +
            (claim.fields.length - compared) +
            " of these cells.",
        ]
      : []),
    ...(warning ? [warning] : []),
  ];
  const openLine = useRef(open);
  openLine.current = open;
  const openRow = useMemo(
    () => (to: number, column?: string) => {
      wanted.current = column;
      openLine.current(to);
    },
    [],
  );
  const upcoming = nextLine(edit);
  const busy = saving === "saving" ? "Saving…" : saving === "opening" ? "Opening…" : "";

  return (
    <div className="desk">
      <Scan
        batch={batch.id}
        maxLine={batch.max_line}
        page={page_id}
        line={line}
        lines={sheet.rows.map((r) => r.line)}
        field={active}
        span={cell?.span}
        echo={cell && echoOf(cell, draftOf(cell))}
        upcoming={upcoming}
        layoutVersion={edit.pageLayout?.version}
        runId={run_id}
      >
        {children}
      </Scan>
      {cell && (
        <CellBar
          cell={cell}
          draft={draftOf(cell)}
          line={line}
          set={(draft) => {
            set(cell, draft);
            input(cell.column.name)?.focus();
          }}
          ask={() => sureness.current?.showModal()}
        />
      )}
      {(error || notes.length > 0) && (
        <div className="row-notes">
          {error && (
            <p role="alert" className="wrong">
              {error}
            </p>
          )}
          {notes.map((note) => (
            <p key={note}>{note}</p>
          ))}
        </div>
      )}
      <form
        ref={form}
        id="row-form"
        className="row-review-form sheet"
        method="post"
        action={"/review/rows/" + run_id + "/" + page_id + "/" + line}
        aria-busy={!!busy}
        onSubmit={submit}
      >
        <Token />
        <Hidden
          values={{
            tab_id: claim.tab_id,
            lease_token: claim.token,
            submission_id: claim.submission_id,
          }}
        />
        <SheetTable
          sheet={sheet}
          columns={columns}
          cells={cells}
          drafts={draftOf}
          seen={seen}
          line={line}
          active={active}
          others={others}
          savedLine={savedLine}
          rowUrl={(n) => "/batches/" + batch.id + "/rows/" + claim.page_number + "/" + n}
          open={openRow}
          focus={visit}
          type={(c, value) => set(c, { value, mark: "value" })}
          remove={(name) => keepColumns(added.filter((n) => n !== name))}
        />
      </form>
      <div className="savebar">
        <button
          type="button"
          className="plain desk-keys"
          aria-label="Keyboard shortcuts"
          title="Keyboard shortcuts"
          data-keys="?"
          onClick={openKeys}
        >
          <Keyboard />
        </button>
        <div className="save-tools">
          {sheet.more.length > 0 && (
            <label className="add-column">
              <Plus />
              <span>Add a column</span>
              <select
                value=""
                aria-label="Add a column the reader missed"
                onChange={(e) => {
                  fresh.current = e.target.value;
                  keepColumns([...added, e.target.value]);
                }}
              >
                <option value="" disabled>
                  {batch.census ? "Columns in the " + batch.when + " spreadsheet" : "Columns"}
                </option>
                {sheet.more
                  .filter((c) => !added.includes(c.name))
                  .map((c) => (
                    <option key={c.name} value={c.name}>
                      {c.label}
                    </option>
                  ))}
              </select>
            </label>
          )}
          <input
            id="row-note"
            key={claim.submission_id}
            form="row-form"
            name="rationale"
            aria-label="Note for this row (optional)"
            placeholder="Add a note"
            autoComplete="off"
            onChange={(e) => setNoted(!!e.target.value.trim())}
          />
        </div>
        <p className="save-hint" role="status">
          {asking ? (
            <>
              Nothing was read for{" "}
              {unanswered.length > 3
                ? unanswered.length + " cells"
                : unanswered.map((c) => c.column.label).join(", ")}
              . Fill in what the scan shows, or save again if it is blank there.
            </>
          ) : (
            <span className="keys">
              <span>
                <kbd>Enter</kbd> next cell
              </span>
              <span>
                <kbd>Ctrl</kbd> <kbd>D</kbd> copy from above
              </span>
              <span>
                <kbd>Ctrl</kbd> <kbd>Enter</kbd> save
              </span>
            </span>
          )}
        </p>
        <button
          type="button"
          className="plain checks"
          disabled={!toCheck.length}
          onClick={nextCheck}
          aria-keyshortcuts="Alt+ArrowDown"
          title={toCheck.length ? "Next cell to check" : undefined}
          data-keys="Alt ↓"
        >
          {toCheck.length ? <ArrowDown /> : <Check />}
          {toCheck.length ? toCheck.length + " to check" : "All checked"}
        </button>
        {skip}
        <button
          ref={saveButton}
          form="row-form"
          type="submit"
          className="save"
          disabled={saving === "saving"}
          aria-keyshortcuts="Control+Enter Meta+Enter"
        >
          {busy || (asking ? "Leave " + unanswered.length + " blank & save" : "Save row & next")}
          <ArrowRight />
        </button>
      </div>
      <Sureness
        dialog={sureness}
        cell={cell}
        second={edit.other ? modelName(edit.other.model) : undefined}
      />
    </div>
  );
}
