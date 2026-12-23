import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  ArrowLeft,
  ArrowRight,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Columns3,
  Ellipsis,
  Grid2X2,
  LayoutTemplate,
  ListOrdered,
  Plus,
  Rows3,
  ScanLine,
  SquareSplitHorizontal,
  SquareSplitVertical,
  Trash2,
  Undo2,
} from "lucide-react";
import { Alert, Menu, useSession } from "./ui";
import { GridScan } from "./gridscan";
import { Plan } from "./plan";
import { send } from "../lib/send";
import {
  cellKey,
  countOn,
  fromTemplate,
  insert,
  isNamed,
  limit,
  matchesTemplate,
  rangesOf,
  sizeOf,
  versionOf,
  without,
  type Axis,
  type Column,
  type Doc,
  type Draft,
  type Layout,
  type Link,
  type Mode,
  type Row,
  type Template,
} from "../lib/grid";

const modes: { mode: Mode; name: string; icon: ReactNode }[] = [
  { mode: "column", name: "Columns", icon: <Columns3 /> },
  { mode: "row", name: "Rows", icon: <Rows3 /> },
  { mode: "cell", name: "Cells", icon: <Grid2X2 /> },
];

function Crop({ image, row, col }: { image: HTMLImageElement | null; row: Row; col: Column }) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const canvas = ref.current;
    if (!canvas || !image) return;
    const w = image.naturalWidth,
      h = image.naturalHeight;
    const width = (col.right - col.left) * w,
      height = (row.bottom - row.top) * h;
    const scale = Math.min(4, 1050 / width, 360 / height);
    canvas.width = Math.max(1, Math.round(width * scale));
    canvas.height = Math.max(1, Math.round(height * scale));
    canvas
      .getContext("2d")
      ?.drawImage(
        image,
        col.left * w,
        row.top * h,
        width,
        height,
        0,
        0,
        canvas.width,
        canvas.height,
      );
  }, [image, row, col]);
  return <canvas ref={ref} className="cell-crop" aria-label="Selected cell image" />;
}

/** Split, add and remove, for whichever row or column is open. */
function Tools({
  layout,
  axis,
  at,
  change,
  select,
}: {
  layout: Layout;
  axis: Axis;
  at: number;
  change: (next: Layout) => void;
  select: (i: number) => void;
}) {
  const list = rangesOf(layout, axis);
  const [start, end] = list[at];
  const full = list.length >= (axis === "row" ? 500 : 150);
  const gapBefore = start - (list[at - 1]?.[1] ?? 0) > 0.00001;
  const gapAfter = (list[at + 1]?.[0] ?? 1) - end > 0.00001;
  const add = (where: "before" | "after" | "split") => {
    change(insert(layout, axis, at, where));
    if (where !== "before") select(at + 1);
  };
  return (
    <div className="grid-tools">
      <button type="button" className="secondary" disabled={full} onClick={() => add("split")}>
        {axis === "row" ? <SquareSplitVertical /> : <SquareSplitHorizontal />}
        Split {axis}
      </button>
      {gapBefore && (
        <button type="button" className="secondary" disabled={full} onClick={() => add("before")}>
          <Plus /> Add before
        </button>
      )}
      {gapAfter && (
        <button type="button" className="secondary" disabled={full} onClick={() => add("after")}>
          <Plus /> Add after
        </button>
      )}
      <button
        type="button"
        className="plain danger"
        disabled={list.length === 1}
        onClick={() => {
          change(without(layout, axis, (axis === "row" ? layout.rows : layout.columns)[at].id));
          select(Math.min(at, list.length - 2));
        }}
      >
        <Trash2 /> Remove
      </button>
    </div>
  );
}

export function GridEditor({
  document: original,
  templates: known,
  fields,
  batchPages = [],
  batchUrl,
  focusLine,
}: {
  document: Doc;
  templates: Template[];
  fields: string[];
  focusLine?: number;
  batchPages?: Link[];
  batchUrl?: string;
}) {
  const { csrf } = useSession();
  const [doc, setDoc] = useState(original);
  const [draft, setDraft] = useState<Draft>(original);
  const [history, setHistory] = useState<Draft[]>([]);
  const [templates, setTemplates] = useState(known);
  const [mode, setMode] = useState<Mode>(focusLine ? "row" : "column");
  const [ri, setRi] = useState(() =>
    Math.max(
      0,
      original.layout.rows.findIndex((r) => r.label === String(focusLine)),
    ),
  );
  const [ci, setCi] = useState(0);
  const [image, setImage] = useState<HTMLImageElement | null>(null);
  const [differs, setDiffers] = useState<Template | null>(null);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [flash, setFlash] = useState("");
  const list = useRef<HTMLOListElement>(null);
  const leaving = useRef(false);

  const { layout, templateId, templateVersion } = draft;
  const { rows, columns, cells } = layout;
  const row = limit(ri, 0, rows.length - 1),
    col = limit(ci, 0, columns.length - 1);
  const template = templates.find((t) => t.id === templateId);
  const dirty =
    layout !== doc.layout ||
    templateId !== doc.templateId ||
    templateVersion !== doc.templateVersion;
  const saved = !!doc.version && !dirty;
  const named = columns.filter(isNamed).length;
  const next = batchPages[batchPages.findIndex((p) => p.url === doc.url) + 1];
  const nextUrl = next && next.url + (templateId ? "?use=" + templateId : "");
  const hint = doc.suggestions?.[rows[row].label]?.[columns[col].field];
  const said = cells[cellKey(rows[row], columns[col])] ?? "";

  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => {
      if (leaving.current) return;
      e.preventDefault();
      e.returnValue = true;
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  function remember() {
    setHistory((h) => [...h.slice(-39), draft]);
    setNotice("");
    setFlash("");
    setError("");
  }
  function change(layout: Layout) {
    remember();
    setDraft({ ...draft, layout });
  }
  function undo() {
    const last = history.at(-1);
    if (!last) return;
    setDraft(last);
    setHistory(history.slice(0, -1));
    setNotice("");
    setError("");
  }
  const setColumn = (i: number, patch: Partial<Column>) =>
    change({ ...layout, columns: columns.map((c, n) => (n === i ? { ...c, ...patch } : c)) });

  function preview(next: Draft, message: string) {
    const lost = Object.keys(cells).length > 0;
    remember();
    setDraft(next);
    setDiffers(null);
    setRi(0);
    setCi(0);
    setMode("column");
    setNotice(message + (lost ? " Text typed into cells was cleared. Undo brings it back." : ""));
  }
  const apply = (t: Template) =>
    preview(
      fromTemplate(t, layout, !!doc.batchId),
      "Previewing " + versionOf(t) + ". Check that it fits this scan, then save.",
    );

  // ?use carries a template on from the page before. ?editTemplate opens its source to revise it.
  useEffect(() => {
    const asked = new URLSearchParams(location.search);
    const id = asked.get("use") ?? asked.get("editTemplate");
    if (!id) return;
    const t = known.find((t) => String(t.id) === id);
    if (asked.has("use")) {
      if (t && !original.version) apply(t);
      return;
    }
    if (!t || String(t.version) !== asked.get("v")) {
      setError("This template has changed. Open the latest version from Templates.");
      return;
    }
    if (!matchesTemplate(original, t)) setDiffers(t);
    // Only what the address asked for when the page opened.
  }, []);

  async function save(as: "page" | "new" | "revision" = "page", go?: string) {
    if (busy) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const saveTemplate =
        as === "new"
          ? { name: name.trim(), id: null, version: 0 }
          : as === "revision" && template
            ? { name: template.name, id: template.id, version: template.version }
            : undefined;
      const result = await send<{ document: Doc; templates: Template[] }>(doc.saveUrl, csrf, {
        version: doc.version,
        layout,
        templateId,
        templateVersion,
        saveTemplate,
      });
      setDoc(result.document);
      setDraft(result.document);
      setTemplates(result.templates);
      setHistory([]);
      setDiffers(null);
      setName("");
      window.history.replaceState(window.history.state, "", result.document.url);
      setFlash(saveTemplate ? "Page and template saved." : "Page layout saved.");
      if (go) {
        leaving.current = true;
        location.assign(go);
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const select = (i: number) => (mode === "row" ? setRi(i) : setCi(i));
  function edit(i: number) {
    select(i);
    requestAnimationFrame(() => {
      const input = list.current?.querySelector<HTMLInputElement>(`[data-i="${i}"] input`);
      input?.focus();
      input?.select();
    });
  }
  useEffect(() => {
    list.current
      ?.querySelector(`[data-i="${mode === "row" ? row : col}"]`)
      ?.scrollIntoView({ block: "nearest" });
  }, [mode, row, col]);

  return (
    <div
      className="gridder"
      onKeyDown={(e) => {
        if ((e.ctrlKey || e.metaKey) && e.key === "s") {
          e.preventDefault();
          if (!saved) void save();
        }
      }}
    >
      <header className="bar">
        <div className="where">
          <a className="back" href={batchUrl ?? "/layouts"}>
            <ArrowLeft />
            <span>{batchUrl ? "Back to batch" : "All forms"}</span>
          </a>
          {batchPages.length > 1 && (
            <select
              aria-label="Batch page"
              value={doc.url}
              onChange={(e) => location.assign(e.target.value)}
            >
              {batchPages.map((p, i) => (
                <option key={p.url} value={p.url}>
                  {"Page " + (i + 1) + " · " + p.name}
                </option>
              ))}
            </select>
          )}
          <h1 className={batchPages.length > 1 ? "sr" : ""}>{doc.name}</h1>
          <span role="status" className={flash ? "just-saved" : "left"}>
            {flash ? (
              <>
                <Check /> {flash}
              </>
            ) : busy ? (
              "Saving…"
            ) : dirty ? (
              "Not saved yet"
            ) : doc.version ? (
              "Saved"
            ) : (
              "As detected"
            )}
          </span>
        </div>
        <div className="scan-tools">
          <button
            type="button"
            className="plain"
            aria-label="Undo"
            title="Undo"
            disabled={!history.length || busy}
            onClick={undo}
          >
            <Undo2 />
          </button>
          <Menu
            className="templates"
            label="Template"
            summary={
              <>
                <LayoutTemplate />
                <span>{template ? template.name + " v" + templateVersion : "Template"}</span>
                <ChevronDown />
              </>
            }
          >
            {templates.length > 0 && (
              <ul>
                {templates.map((t) => (
                  <li key={t.id}>
                    <button
                      type="button"
                      disabled={busy}
                      aria-label={"Use " + versionOf(t)}
                      onClick={() => apply(t)}
                    >
                      <Plan layout={t.layout} />
                      <span>
                        {versionOf(t)}
                        <small>{sizeOf(t.layout)}</small>
                      </span>
                      {t.id === templateId && t.version === templateVersion && <Check />}
                    </button>
                  </li>
                ))}
              </ul>
            )}
            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (name.trim()) void save("new");
              }}
            >
              <label>
                Save this page as a template
                <input
                  value={name}
                  maxLength={120}
                  placeholder="Parish register, left page"
                  onChange={(e) => setName(e.target.value)}
                />
              </label>
              <button className="secondary" disabled={busy || !name.trim()}>
                Save new template
              </button>
              {template && templateVersion === template.version && (
                <button
                  type="button"
                  className="secondary"
                  disabled={busy}
                  onClick={() => save("revision")}
                >
                  Update {template.name} to v{template.version + 1}
                </button>
              )}
              <small>
                A template keeps the ruling, names and line numbers. It never keeps cell text.
              </small>
            </form>
          </Menu>
          <Menu className="more" label="More" summary={<Ellipsis />}>
            <button
              type="button"
              disabled={busy}
              onClick={() =>
                preview(
                  { layout: doc.detected, templateId: null, templateVersion: null },
                  "Back to what was detected. Save to keep it.",
                )
              }
            >
              <ScanLine /> Start over from detection
            </button>
            {doc.version > 0 && (
              <a href={doc.url + "/export?version=" + doc.version}>Download layout (JSON)</a>
            )}
            {batchUrl && saved && (
              <a href={"/transcriptions/" + doc.id + "/" + doc.version}>Read cells one by one</a>
            )}
            {doc.runs.map((r) => (
              <a key={r.version} href={"/transcriptions/" + doc.id + "/" + r.version}>
                {"Readings of v" + r.version + ", " + r.status}
              </a>
            ))}
          </Menu>
          {!saved && (
            <button
              type="button"
              className={next ? "secondary" : ""}
              disabled={busy}
              onClick={() => save()}
            >
              Save page
            </button>
          )}
          {next &&
            (saved ? (
              <a className="button" href={nextUrl}>
                Next page <ArrowRight />
              </a>
            ) : (
              <button type="button" disabled={busy} onClick={() => save("page", nextUrl)}>
                Save &amp; next page <ArrowRight />
              </button>
            ))}
          {!batchUrl && saved && (
            <a className="button" href={"/transcriptions/" + doc.id + "/" + doc.version}>
              {doc.runs.some((r) => r.version === doc.version)
                ? "Review transcription"
                : "Transcribe cells"}
              <ArrowRight />
            </a>
          )}
        </div>
      </header>

      <div className="gridder-notes">
        <Alert>{error}</Alert>
        <Alert ok>{notice}</Alert>
        {differs && (
          <div className="notice" role="status">
            <div>
              This page differs from {versionOf(differs)}. Its own layout and text are shown.{" "}
              <button type="button" className="offer" onClick={() => apply(differs)}>
                Preview the template here
              </button>
            </div>
          </div>
        )}
      </div>

      <fieldset className="gridder-body" disabled={busy}>
        <legend className="sr">Edit form layout</legend>
        <GridScan
          src={doc.image}
          layout={layout}
          rules={doc.detected}
          mode={mode}
          row={row}
          col={col}
          busy={busy}
          onImage={setImage}
          onError={() => setError("Could not load this scan.")}
          onPick={(r, c) => {
            setRi(r);
            setCi(c);
          }}
          onGrab={remember}
          onMove={(layout) => setDraft((d) => ({ ...d, layout }))}
        />
        <section className="gridder-side" aria-label="Layout">
          <div className="switch" role="group" aria-label="What to edit">
            {modes.map((m) => (
              <button
                key={m.mode}
                type="button"
                aria-pressed={mode === m.mode}
                onClick={() => setMode(m.mode)}
              >
                {m.icon}
                {m.name}
              </button>
            ))}
          </div>

          {mode === "column" && (
            <>
              <div className="side-note">
                <p>
                  {named === columns.length
                    ? "Every column has a name."
                    : named +
                      " of " +
                      columns.length +
                      " named. Paste a heading row to name them in order. Unnamed columns are left out."}
                </p>
                {named < columns.length && (
                  <button
                    type="button"
                    className="plain"
                    onClick={() => {
                      const after = columns.findIndex((c, i) => i > col && !isNamed(c));
                      edit(after < 0 ? columns.findIndex((c) => !isNamed(c)) : after);
                    }}
                  >
                    Next unnamed
                  </button>
                )}
              </div>
              <ol className="grid-list" ref={list}>
                {columns.map((c, i) => (
                  <li key={c.id} data-i={i} data-on={i === col}>
                    <button
                      type="button"
                      className="plain"
                      aria-label={"Show column " + (i + 1)}
                      aria-pressed={i === col}
                      onClick={() => setCi(i)}
                    >
                      {i + 1}
                    </button>
                    <div>
                      <input
                        value={c.field}
                        placeholder="Not named"
                        list="field-names"
                        aria-label={"Column " + (i + 1) + " name"}
                        maxLength={120}
                        onFocus={() => setCi(i)}
                        onChange={(e) => setColumn(i, { field: e.target.value })}
                        onPaste={(e) => {
                          const names = e.clipboardData
                            .getData("text")
                            .trim()
                            .split(/\t|\r?\n/);
                          if (names.length < 2) return;
                          e.preventDefault();
                          change({
                            ...layout,
                            columns: columns.map((c, n) =>
                              names[n - i]?.trim() ? { ...c, field: names[n - i].trim() } : c,
                            ),
                          });
                          setCi(Math.min(i + names.length, columns.length) - 1);
                        }}
                        onKeyDown={(e) => {
                          if (
                            e.key === "Enter" &&
                            !e.nativeEvent.isComposing &&
                            i < columns.length - 1
                          ) {
                            e.preventDefault();
                            edit(i + 1);
                          }
                        }}
                      />
                      {i === col ? (
                        <>
                          <label>
                            Printed heading
                            <input
                              value={c.label}
                              placeholder="As it reads on the form"
                              aria-label={"Column " + (i + 1) + " printed heading"}
                              maxLength={300}
                              onChange={(e) => setColumn(i, { label: e.target.value })}
                            />
                          </label>
                          <Tools
                            layout={layout}
                            axis="column"
                            at={col}
                            change={change}
                            select={setCi}
                          />
                        </>
                      ) : (
                        c.label && c.label !== c.field && <small>{c.label}</small>
                      )}
                    </div>
                  </li>
                ))}
              </ol>
            </>
          )}

          {mode === "row" && (
            <>
              <div className="side-note">
                <p>Type the line number printed beside each row.</p>
              </div>
              <ol className="grid-list" ref={list}>
                {rows.map((r, i) => (
                  <li key={r.id} data-i={i} data-on={i === row}>
                    <button
                      type="button"
                      className="plain"
                      aria-label={"Show row " + (i + 1)}
                      aria-pressed={i === row}
                      onClick={() => setRi(i)}
                    >
                      {i + 1}
                    </button>
                    <div>
                      <input
                        value={r.label}
                        placeholder="No number"
                        aria-label={"Row " + (i + 1) + " printed line"}
                        maxLength={80}
                        onFocus={() => setRi(i)}
                        onChange={(e) =>
                          change({
                            ...layout,
                            rows: rows.map((x, n) =>
                              n === i ? { ...x, label: e.target.value } : x,
                            ),
                          })
                        }
                        onKeyDown={(e) => {
                          if (
                            e.key === "Enter" &&
                            !e.nativeEvent.isComposing &&
                            i < rows.length - 1
                          ) {
                            e.preventDefault();
                            edit(i + 1);
                          }
                        }}
                      />
                      {i === row && (
                        <>
                          {/^\d+$/.test(r.label.trim()) && i < rows.length - 1 && (
                            <button
                              type="button"
                              className="secondary"
                              onClick={() => change(countOn(layout, i))}
                            >
                              <ListOrdered /> Count on from {r.label.trim()}
                            </button>
                          )}
                          <Tools
                            layout={layout}
                            axis="row"
                            at={row}
                            change={change}
                            select={setRi}
                          />
                        </>
                      )}
                    </div>
                  </li>
                ))}
              </ol>
            </>
          )}

          {mode === "cell" && (
            <div className="grid-cell">
              <div className="split">
                <h2>
                  {"Row " +
                    (rows[row].label || row + 1) +
                    ", " +
                    (columns[col].field || "column " + (col + 1))}
                </h2>
                <div className="cluster">
                  <button
                    type="button"
                    className="plain"
                    aria-label="Previous cell"
                    disabled={!row && !col}
                    onClick={() => {
                      setCi(col ? col - 1 : columns.length - 1);
                      if (!col) setRi(row - 1);
                    }}
                  >
                    <ChevronLeft />
                  </button>
                  <button
                    type="button"
                    className="plain"
                    aria-label="Next cell"
                    disabled={row === rows.length - 1 && col === columns.length - 1}
                    onClick={() => {
                      const wraps = col === columns.length - 1;
                      setCi(wraps ? 0 : col + 1);
                      if (wraps) setRi(row + 1);
                    }}
                  >
                    <ChevronRight />
                  </button>
                </div>
              </div>
              <Crop image={image} row={rows[row]} col={columns[col]} />
              <label>
                Cell text
                <textarea
                  rows={3}
                  className="value"
                  maxLength={4000}
                  value={said}
                  onChange={(e) => {
                    const { [cellKey(rows[row], columns[col])]: _, ...rest } = cells;
                    change({
                      ...layout,
                      cells: e.target.value
                        ? { ...rest, [cellKey(rows[row], columns[col])]: e.target.value }
                        : rest,
                    });
                  }}
                />
              </label>
              {hint && hint !== said && (
                <p>
                  The reader has <span className="value">{hint}</span>
                </p>
              )}
              <p className="muted">
                {batchUrl
                  ? "Kept with this layout as a second opinion. Review decisions stay as they are."
                  : "Kept with this page only."}
              </p>
            </div>
          )}
          {doc.warnings.length > 0 && (
            <details className="fold grid-warnings">
              <summary>
                {doc.warnings.length === 1
                  ? "1 thing to check"
                  : doc.warnings.length + " things to check"}
              </summary>
              <ul>
                {doc.warnings.map((w) => (
                  <li key={w}>{w}</li>
                ))}
              </ul>
            </details>
          )}
        </section>
      </fieldset>
      <datalist id="field-names">
        {fields.map((f) => (
          <option key={f} value={f} />
        ))}
      </datalist>
    </div>
  );
}
