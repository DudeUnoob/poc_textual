import { useEffect, useRef, useState, type PointerEvent } from "react";
import {
  ArrowLeft,
  ChevronLeft,
  ChevronRight,
  Columns3,
  FileImage,
  Grid2X2,
  Minus,
  Plus,
  Rows3,
  Save,
  ScanLine,
  Upload,
  Undo2,
  Maximize2,
  X,
} from "lucide-react";
import { Title, Alert, useSession } from "../components/ui";
import styles from "../styles/layout.module.css";

export { getServerSideProps } from "../lib/server";

type Row = { id: string; label: string; top: number; bottom: number };
type Column = { id: string; label: string; left: number; right: number; field: string };
type Layout = { rows: Row[]; columns: Column[]; cells: Record<string, string> };
type Draft = { layout: Layout; templateId: number | null; templateVersion: number | null };
type Template = { url: string | null; id: number; name: string; version: number; layout: Layout };
type Link = { name: string; url: string };
type Doc = Draft &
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
type Props = {
  document: Doc | null;
  documents: Link[];
  templates: Template[];
  fields: string[];
  focusLine?: number;
  batchPages?: Link[];
  batchUrl?: string;
};
type Axis = "row" | "column";
type Mode = Axis | "cell";
type Range = [number, number];

const percent = (n: number) => n * 100 + "%";
const summarized = (layout: Layout) =>
  layout.rows.length + " rows · " + layout.columns.length + " columns";
const version = (t: Template) => t.name + " · v" + t.version;
const position = (start: number, end: number) => (start + end) / 2;
const limit = (x: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, x));
const key = (r: Row, c: Column) => r.id + ":" + c.id;
const newId = () => crypto.randomUUID();

async function post<T>(url: string, csrf: string, body: FormData | object): Promise<T> {
  const init: RequestInit = {
    method: "POST",
    headers: { "X-CSRF-Token": csrf, Accept: "application/json" },
  };
  if (body instanceof FormData) init.body = body;
  else {
    init.headers = { ...init.headers, "Content-Type": "application/json" };
    init.body = JSON.stringify(body);
  }
  const res = await fetch(url, init);
  if (res.status === 401) throw Error("Your session expired. Sign in again before saving.");
  const data = await res.json().catch(() => null);
  if (!res.ok || !data)
    throw Error(
      typeof data?.detail === "string"
        ? data.detail
        : "Could not complete the request. Check the form and try again.",
    );
  return data;
}

function Library({ documents, templates }: Props) {
  const { csrf } = useSession();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [over, setOver] = useState(false);
  async function upload(file?: File) {
    if (!file || busy) return;
    if (file.size > 32 * 1024 * 1024) {
      setError("Choose a scan up to 32 MB.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const data = new FormData();
      data.append("file", file);
      const result = await post<{ url: string }>("/layouts/upload", csrf, data);
      window.location.assign(result.url);
    } catch (e) {
      setError(String((e as Error).message));
      setBusy(false);
    }
  }
  return (
    <>
      <a className="back" href="/">
        <ArrowLeft />
        All batches
      </a>
      <div className="kicker">Form discovery</div>
      <h1>Layouts &amp; templates</h1>
      <p>
        Start with a scan. Check the detected grid, label its fields and reuse the layout on similar
        pages.
      </p>
      <Alert>{error}</Alert>
      <div className={styles.library}>
        <div>
          <label
            className={styles.drop}
            data-over={over}
            aria-busy={busy}
            onDragOver={(e) => {
              e.preventDefault();
              setOver(true);
            }}
            onDragLeave={() => setOver(false)}
            onDrop={(e) => {
              e.preventDefault();
              setOver(false);
              void upload(e.dataTransfer.files[0]);
            }}
          >
            <ScanLine size={42} strokeWidth={1.3} />
            <strong>{busy ? "Finding rows and columns…" : "Drop a form scan here"}</strong>
            <small>JPEG, PNG, TIFF or WebP · up to 32 MB</small>
            <span className="button">
              <Upload />
              {busy ? "Analyzing scan…" : "Upload a scan"}
            </span>
            <input
              type="file"
              accept="image/jpeg,image/png,image/tiff,image/webp"
              disabled={busy}
              aria-label="Upload a scan"
              onChange={(e) => {
                void upload(e.currentTarget.files?.[0]);
                e.currentTarget.value = "";
              }}
            />
          </label>
          <small>
            Files stay on this local workbench. Check suggested headings against the original before
            saving.
          </small>
          <h2>Saved forms</h2>
          {documents.length ? (
            documents.map((doc) => (
              <a key={doc.url} href={doc.url} className={styles.item}>
                <FileImage />
                <span>{doc.name}</span>
                <ChevronRight />
              </a>
            ))
          ) : (
            <p>Uploaded forms will appear here.</p>
          )}
        </div>
        <section className={styles.catalog}>
          <h2>Reusable templates</h2>
          <p>
            Open a form to try a template. Each version carries the grid and field names. Cell text
            stays with the original.
          </p>
          {templates.map((t) => (
            <div key={t.id} className={styles.item}>
              <Grid2X2 />
              <span>
                {version(t)}
                <small>{summarized(t.layout)}</small>
              </span>
              {t.url && (
                <a
                  href={t.url + "?editTemplate=" + t.id + "&v=" + t.version}
                  aria-label={"Edit " + version(t)}
                >
                  Edit
                </a>
              )}
            </div>
          ))}
          {!templates.length && <small>Save a corrected layout as your first template.</small>}
        </section>
      </div>
    </>
  );
}

function ranges(layout: Layout, axis: Axis): Range[] {
  return axis === "row"
    ? layout.rows.map((r) => [r.top, r.bottom])
    : layout.columns.map((c) => [c.left, c.right]);
}

function replaceRanges(layout: Layout, axis: Axis, pairs: Range[]): Layout {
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

// A shared ruling moves both adjacent edges. Leave an existing gutter intact.
function moveEdge(layout: Layout, axis: Axis, i: number, edge: 0 | 1, value: number) {
  const list = ranges(layout, axis);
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
  return replaceRanges(layout, axis, list);
}

function insert(
  layout: Layout,
  axis: Axis,
  i: number,
  where: "before" | "after" | "split",
): Layout {
  const list = ranges(layout, axis);
  const [start, end] = list[i];
  const idx = where === "before" ? i : i + 1;
  let a = start,
    b = end;
  if (where === "split") {
    a = position(start, end);
    list[i][1] = a;
  } else if (where === "before") {
    b = start;
    a = Math.max(list[i - 1]?.[1] ?? 0, b - (end - start));
  } else {
    a = end;
    b = Math.min(list[i + 1]?.[0] ?? 1, a + (end - start));
  }
  const base = replaceRanges(layout, axis, list);
  const id = newId();
  if (axis === "row") {
    const rows = base.rows;
    rows.splice(idx, 0, { id, label: "", top: a, bottom: b });
    return { ...base, rows };
  }
  const columns = base.columns;
  columns.splice(idx, 0, { id, label: "", field: "", left: a, right: b });
  return { ...base, columns };
}

function nearest(list: Range[], p: number) {
  return list.reduce((best, [a, b], i) => {
    const [lo, hi] = list[best];
    return Math.abs(limit(p, a, b) - p) < Math.abs(limit(p, lo, hi) - p) ? i : best;
  }, 0);
}

function Region({ image, row, col }: { image: HTMLImageElement | null; row: Row; col: Column }) {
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
  return (
    <div className={styles.region}>
      <canvas ref={ref} aria-label="Selected cell image" />
    </div>
  );
}

function Editor({
  document: original,
  templates: initialTemplates,
  fields,
  batchPages,
  batchUrl,
  focusLine,
}: Props & { document: Doc }) {
  const { csrf } = useSession();
  const [doc, setDoc] = useState(original);
  const [draft, setDraft] = useState<Draft>(original);
  const [templates, setTemplates] = useState(initialTemplates);
  const [history, setHistory] = useState<Draft[]>([]);
  const [mode, setMode] = useState<Mode>(focusLine ? "row" : "column");
  const [ri, setRi] = useState(() =>
    Math.max(
      0,
      doc.layout.rows.findIndex((r) => r.label === String(focusLine)),
    ),
  );
  const [ci, setCi] = useState(0);
  const [zoom, setZoom] = useState(1);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [image, setImage] = useState<HTMLImageElement | null>(null);
  const [templateChoice, setTemplateChoice] = useState(String(original.templateId ?? ""));
  const [keepLabels, setKeepLabels] = useState(true);
  const [pendingSource, setPendingSource] = useState(false);
  const [name, setName] = useState("");
  const [expanded, setExpanded] = useState(false);
  const view = useRef<HTMLDivElement>(null);
  const drag = useRef<{
    edge: 0 | 1;
    origin: Draft;
    axis: Axis;
    index: number;
    pointer: number;
  } | null>(null);
  const { layout, templateId, templateVersion } = draft;
  const { rows, columns, cells } = layout;
  const rowIndex = limit(ri, 0, rows.length - 1),
    colIndex = limit(ci, 0, columns.length - 1);
  const row = rows[rowIndex],
    col = columns[colIndex];
  const active = mode === "row" ? rowIndex : colIndex;
  const axis: Axis = mode === "row" ? "row" : "column";
  const list = ranges(layout, axis);
  const selected = key(row, col);
  const template = templates.find((t) => t.id === templateId);
  const choice = templates.find((t) => String(t.id) === templateChoice);
  const differsByLine = Boolean(
    doc.batchId &&
    choice &&
    choice.layout.rows.length === rows.length &&
    rows.some((r, i) => r.label !== choice.layout.rows[i].label),
  );
  const dirty =
    layout !== doc.layout ||
    templateId !== doc.templateId ||
    templateVersion !== doc.templateVersion;
  const mapped = columns.filter((c) => c.field.trim()).length;
  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = true;
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  function remember(prev: Draft) {
    setHistory((h) => [...h.slice(-39), prev]);
    setNotice("");
    setError("");
  }
  function change(next: Layout, source?: Template | null) {
    remember(draft);
    setDraft({
      layout: next,
      templateId: source === undefined ? templateId : (source?.id ?? null),
      templateVersion: source === undefined ? templateVersion : (source?.version ?? null),
    });
  }
  function undo() {
    const prev = history[history.length - 1];
    if (prev) {
      setDraft(prev);
      setHistory(history.slice(0, -1));
      setNotice("");
      setError("");
    }
  }
  function updateColumn(index: number, patch: Partial<Column>) {
    change({ ...layout, columns: columns.map((c, i) => (i === index ? { ...c, ...patch } : c)) });
  }
  // A source page can be edited or repurposed after a template was published.
  // Preselect that exact template after hydration, without losing manual readings.
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const id = params.get("editTemplate");
    if (!id) return;
    const source = initialTemplates.find((t) => String(t.id) === id);
    if (!source || String(source.version) !== params.get("v")) {
      setError("This template has changed. Reopen the latest version from Layouts & templates.");
      return;
    }
    setTemplateChoice(id);
    setExpanded(true);
    const sameRows = JSON.stringify(original.layout.rows) === JSON.stringify(source.layout.rows);
    const sameCols =
      JSON.stringify(original.layout.columns) === JSON.stringify(source.layout.columns);
    if (
      original.templateId === source.id &&
      original.templateVersion === source.version &&
      sameRows &&
      sameCols
    )
      return;
    if (
      Object.keys(original.layout.cells).length ||
      (original.batchId &&
        source.layout.rows.length === original.layout.rows.length &&
        original.layout.rows.some((r, i) => r.label !== source.layout.rows[i].label))
    ) {
      setPendingSource(true);
      return;
    }
    setHistory([original]);
    setDraft({ layout: source.layout, templateId: source.id, templateVersion: source.version });
    setNotice(
      "Previewing " +
        version(source) +
        ". The source page has changed. Saving a revision will also update this page. Use Undo to restore it.",
    );
  }, []);
  function apply(source: Template | null) {
    if (
      (dirty || Object.keys(cells).length > 0 || doc.version > 0) &&
      !window.confirm(
        "Replace the grid, labels and mappings? Manual cell text will be cleared from this draft. Undo is available until you save.",
      )
    )
      return;
    const grid = source?.layout ?? doc.detected;
    const targetRows =
      source && differsByLine && keepLabels
        ? grid.rows.map((r, i) => ({ ...r, label: rows[i].label }))
        : grid.rows;
    change({ rows: targetRows, columns: grid.columns, cells: {} }, source);
    setPendingSource(false);
    setRi(0);
    setCi(0);
    setZoom(1);
    setMode("column");
    setNotice(
      source
        ? "Previewing " + version(source) + ". Check the fit before saving."
        : "Showing the original detection. Save to keep this layout.",
    );
  }
  function remove() {
    const id = axis === "row" ? row.id : col.id;
    const entries = Object.entries(cells);
    const kept = entries.filter(([k]) => k.split(":")[axis === "row" ? 0 : 1] !== id);
    if (
      kept.length < entries.length &&
      !window.confirm("Remove this " + axis + " and its manually entered text?")
    )
      return;
    change({
      ...layout,
      cells: Object.fromEntries(kept),
      rows: axis === "row" ? rows.filter((r) => r.id !== id) : rows,
      columns: axis === "column" ? columns.filter((c) => c.id !== id) : columns,
    });
    if (axis === "row") setRi(Math.min(rowIndex, rows.length - 2));
    else setCi(Math.min(colIndex, columns.length - 2));
  }

  async function save(kind: "page" | "new" | "revision") {
    if (busy) return;
    setError("");
    setNotice("");
    setBusy(true);
    try {
      const saveTemplate =
        kind === "new"
          ? { name: name.trim(), id: null, version: 0 }
          : kind === "revision" && template
            ? { name: template.name, id: template.id, version: template.version }
            : undefined;
      const result = await post<{ document: Doc; templates: Template[] }>(doc.saveUrl, csrf, {
        version: doc.version,
        layout,
        templateId,
        templateVersion,
        saveTemplate,
      });
      setDoc(result.document);
      setDraft(result.document);
      setTemplates(result.templates);
      setTemplateChoice(String(result.document.templateId ?? ""));
      setHistory([]);
      setPendingSource(false);
      if (new URLSearchParams(window.location.search).has("editTemplate")) {
        window.history.replaceState(window.history.state, "", result.document.url);
      }
      setName("");
      setNotice(saveTemplate ? "Page and template saved." : "Page layout saved.");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const selectIndex = (i: number) => (axis === "row" ? setRi(i) : setCi(i));
  function center(r: number, c: number, z = zoom) {
    requestAnimationFrame(() => {
      const el = view.current;
      if (!el || !image) return;
      const a = rows[r],
        b = columns[c];
      el.scrollLeft = position(b.left, b.right) * image.clientWidth - el.clientWidth / 2;
      el.scrollTop = position(a.top, a.bottom) * image.clientHeight - el.clientHeight / 2;
    });
    setZoom(z);
  }
  useEffect(() => {
    if (focusLine && image) center(rowIndex, colIndex);
  }, [image]);
  function choose(r: number, c: number) {
    setRi(r);
    setCi(c);
    center(r, c);
  }
  function clickScan(e: PointerEvent) {
    if (!image || !e.isPrimary || e.button !== 0) return;
    const rect = image.getBoundingClientRect();
    setRi(nearest(ranges(layout, "row"), (e.clientY - rect.top) / rect.height));
    setCi(nearest(ranges(layout, "column"), (e.clientX - rect.left) / rect.width));
  }
  function resize(e: PointerEvent) {
    const d = drag.current;
    if (!image || !d || d.pointer !== e.pointerId) return;
    const rect = image.getBoundingClientRect();
    const fraction =
      d.axis === "row"
        ? (e.clientY - rect.top) / rect.height
        : (e.clientX - rect.left) / rect.width;
    setDraft({ ...d.origin, layout: moveEdge(d.origin.layout, d.axis, d.index, d.edge, fraction) });
  }
  const suggestion = doc.suggestions?.[row.label]?.[col.field];
  const full = list.length >= (axis === "row" ? 500 : 150);
  const [start, end] = list[active];
  const emptyBefore = start - (list[active - 1]?.[1] ?? 0) > 0.00001;
  const emptyAfter = (list[active + 1]?.[0] ?? 1) - end > 0.00001;
  const fieldInput = (c: Column, i: number) => (
    <input
      value={c.field}
      placeholder="Type a field or leave unmapped"
      list="schema-fields"
      aria-label={"Mapped field " + (i + 1)}
      maxLength={120}
      onChange={(e) => updateColumn(i, { field: e.target.value })}
    />
  );
  const headerInput = (c: Column, i: number) => (
    <input
      value={c.label}
      placeholder="Enter the original wording"
      aria-label={"Observed header " + (i + 1)}
      maxLength={300}
      onChange={(e) => updateColumn(i, { label: e.target.value })}
    />
  );

  return (
    <div className={styles.editor}>
      <div className="split">
        <a className="back" href={batchUrl || "/layouts"}>
          <ArrowLeft />
          {batchUrl ? "Back to batch" : "All forms"}
        </a>
        {batchPages?.length ? (
          <select
            aria-label="Batch page"
            className={styles.pageSelect}
            value={doc.url}
            onChange={(e) => window.location.assign(e.target.value)}
          >
            {batchPages.map((p) => (
              <option key={p.url} value={p.url}>
                {p.name}
              </option>
            ))}
          </select>
        ) : null}
      </div>
      <div className="split">
        <div>
          <div className="kicker">Layout editor</div>
          <h1>{doc.name}</h1>
          <p>
            {summarized(layout)} · {mapped} mapped ·{" "}
            {template ? template.name + " v" + templateVersion : "No template"}
          </p>
        </div>
        <div className={styles.actions}>
          <small>
            {dirty ? "Unsaved changes" : doc.version ? "Page v" + doc.version : "Detected draft"}
          </small>
          <button className="secondary" disabled={!history.length || busy} onClick={undo}>
            <Undo2 />
            Undo
          </button>
          <button disabled={busy} onClick={() => save("page")}>
            <Save />
            {busy ? "Saving…" : "Save page"}
          </button>
          {doc.id && doc.version && !dirty && !busy ? (
            <a className="button" href={"/transcriptions/" + doc.id + "/" + doc.version}>
              <ScanLine />
              {doc.runs.some((r) => r.version === doc.version)
                ? "Review transcription"
                : "Transcribe cells"}
            </a>
          ) : (
            <small>Save page to transcribe cells</small>
          )}
        </div>
      </div>
      {doc.runs?.length > 0 && (
        <div className="line">
          <small>Transcriptions</small>
          {doc.runs.map((r) => (
            <a href={"/transcriptions/" + doc.id + "/" + r.version} key={r.version}>
              Page v{r.version} · {r.status}
            </a>
          ))}
        </div>
      )}
      <fieldset className={styles.content} disabled={busy}>
        <legend className={styles.sr}>Edit form layout</legend>
        <div className={styles.templateBar}>
          <select
            aria-label="Reusable template"
            value={templateChoice}
            onChange={(e) => {
              setTemplateChoice(e.target.value);
              setPendingSource(false);
              setKeepLabels(true);
            }}
          >
            <option value="">Choose a template</option>
            {templates.map((t) => (
              <option key={t.id} value={t.id}>
                {version(t)}
              </option>
            ))}
          </select>
          <button className="secondary" disabled={!choice} onClick={() => choice && apply(choice)}>
            Apply template
          </button>
          <button className="plain" onClick={() => apply(null)}>
            Restore detection
          </button>
          <button
            className="secondary"
            aria-expanded={expanded}
            onClick={() => setExpanded(!expanded)}
          >
            <Grid2X2 />
            Save as template
          </button>
          {differsByLine && choice && (
            <label className={styles.keepLabels}>
              <input
                type="checkbox"
                checked={keepLabels}
                onChange={(e) => setKeepLabels(e.target.checked)}
              />
              Keep this page’s line labels when applying the template
              <small>
                First line on page “{rows[0].label}” · Template “{choice.layout.rows[0].label}”
              </small>
            </label>
          )}
          {pendingSource && choice && (
            <div role="status" className={styles.warnings}>
              This page differs from {version(choice)}. Its current layout and text are still
              visible. Choose Apply template to preview that version. Applying clears manual cell
              text in the draft.
            </div>
          )}
          {expanded && !pendingSource && (
            <div className={styles.savePanel}>
              <div className={styles.actions}>
                <input
                  aria-label="Template name"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="New template name"
                  maxLength={120}
                />
                <button disabled={!name.trim()} onClick={() => save("new")}>
                  Save new template
                </button>
                {template && (
                  <button
                    disabled={templateVersion !== template.version}
                    onClick={() => save("revision")}
                  >
                    Save {template.name} v{template.version + 1}
                  </button>
                )}
              </div>
              <small>
                Also saves this page. Templates include boundaries, row labels and field mappings.
                Entered cell text stays on this page.
              </small>
              {template && templateVersion !== template.version && (
                <p>
                  This page uses an earlier template. Apply the latest version before revising it,
                  or save a new template.
                </p>
              )}
            </div>
          )}
        </div>
        <Alert>{error}</Alert>
        <Alert ok>{notice}</Alert>
        {doc.warnings.length > 0 && (
          <div className={styles.warnings}>
            {doc.warnings.map((w, i) => (
              <div key={i}>{w}</div>
            ))}
          </div>
        )}
        <div className={styles.workspace}>
          <section className={styles.viewer}>
            <div className={styles.toolbar}>
              <div className={styles.actions}>
                {(["column", "row", "cell"] as Mode[]).map((m, i) => (
                  <button
                    key={m}
                    aria-pressed={mode === m}
                    onClick={() => {
                      setMode(m);
                      center(rowIndex, colIndex);
                    }}
                  >
                    {m === "row" ? <Rows3 /> : m === "column" ? <Columns3 /> : <Grid2X2 />}
                    {["Columns", "Rows", "Cells"][i]}
                  </button>
                ))}
              </div>
              <div className={styles.actions}>
                <button
                  aria-label="Zoom out"
                  disabled={zoom <= 1}
                  onClick={() => center(rowIndex, colIndex, zoom - 0.5)}
                >
                  <Minus />
                </button>
                <span>{zoom * 100}%</span>
                <button
                  aria-label="Zoom in"
                  disabled={zoom >= 6}
                  onClick={() => center(rowIndex, colIndex, zoom + 0.5)}
                >
                  <Plus />
                </button>
                <button aria-label="Fit width" onClick={() => center(rowIndex, colIndex, 1)}>
                  <Maximize2 />
                </button>
              </div>
            </div>
            <div className={styles.viewport} ref={view} tabIndex={0} aria-label="Scroll scan">
              <div className={styles.sheet} style={{ width: percent(zoom) }}>
                <img
                  alt="Original form"
                  src={doc.image}
                  draggable={false}
                  onLoad={(e) => setImage(e.currentTarget)}
                  onError={() => setError("Could not load this scan.")}
                  onPointerDown={clickScan}
                />
                {rows.map((r, i) => (
                  <span
                    className={styles.row}
                    key={r.id}
                    data-active={i === rowIndex && mode !== "column"}
                    style={{ top: percent(r.top), height: percent(r.bottom - r.top) }}
                  />
                ))}
                {columns.map((c, i) => (
                  <span
                    className={styles.column}
                    key={c.id}
                    data-active={i === colIndex && mode !== "row"}
                    style={{ left: percent(c.left), width: percent(c.right - c.left) }}
                  />
                ))}
                {mode === "cell" ? (
                  <span
                    className={styles.cell}
                    style={{
                      left: percent(col.left),
                      width: percent(col.right - col.left),
                      top: percent(row.top),
                      height: percent(row.bottom - row.top),
                    }}
                  />
                ) : (
                  ([0, 1] as const).map((edge) => (
                    <span
                      key={edge}
                      className={axis === "row" ? styles.horizontal : styles.vertical}
                      data-edge={edge}
                      style={
                        axis === "row"
                          ? { top: percent(list[active][edge]) }
                          : { left: percent(list[active][edge]) }
                      }
                      onPointerDown={(e) => {
                        if (!e.isPrimary || busy || e.button !== 0) return;
                        e.currentTarget.setPointerCapture(e.pointerId);
                        drag.current = {
                          edge,
                          origin: draft,
                          axis,
                          index: active,
                          pointer: e.pointerId,
                        };
                        remember(draft);
                      }}
                      onPointerMove={resize}
                      onLostPointerCapture={() => {
                        drag.current = null;
                      }}
                    />
                  ))
                )}
              </div>
            </div>
            <p>
              {mode === "cell"
                ? "Select a cell to inspect the scan and enter text."
                : "Select a " +
                  axis +
                  " on the scan. Drag either orange boundary to resize it. Shared edges move together."}
            </p>
          </section>
          <section className={styles.inspector} aria-label="Selection">
            <div className="split">
              <h2>
                {mode === "row"
                  ? "Row " + (rowIndex + 1)
                  : mode === "column"
                    ? "Column " + (colIndex + 1)
                    : "Cell detail"}
              </h2>
              {mode !== "cell" && (
                <div className={styles.actions}>
                  <button
                    aria-label={"Previous " + axis}
                    className="secondary"
                    disabled={!active}
                    onClick={() =>
                      axis === "row"
                        ? choose(rowIndex - 1, colIndex)
                        : choose(rowIndex, colIndex - 1)
                    }
                  >
                    <ChevronLeft />
                  </button>
                  <button
                    aria-label={"Next " + axis}
                    className="secondary"
                    disabled={active === list.length - 1}
                    onClick={() =>
                      axis === "row"
                        ? choose(rowIndex + 1, colIndex)
                        : choose(rowIndex, colIndex + 1)
                    }
                  >
                    <ChevronRight />
                  </button>
                </div>
              )}
            </div>
            {mode !== "column" && (
              <label>
                Row
                <select value={rowIndex} onChange={(e) => choose(+e.target.value, colIndex)}>
                  {rows.map((r, i) => (
                    <option key={r.id} value={i}>
                      {i + 1} · {r.label || "Unlabeled"}
                    </option>
                  ))}
                </select>
              </label>
            )}
            {mode !== "row" && (
              <label>
                Column
                <select value={colIndex} onChange={(e) => choose(rowIndex, +e.target.value)}>
                  {columns.map((c, i) => (
                    <option key={c.id} value={i}>
                      {i + 1} · {c.label || c.field || "Unlabeled"}
                    </option>
                  ))}
                </select>
              </label>
            )}
            {mode === "cell" ? (
              <>
                <Region image={image} row={row} col={col} />
                <small>
                  {col.field || "Unmapped field"}
                  {typeof suggestion === "string" && " · Review draft “" + suggestion + "”"}
                </small>
                <label>
                  Cell text
                  <textarea
                    rows={3}
                    maxLength={4000}
                    value={cells[selected] ?? ""}
                    onChange={(e) => {
                      const next = { ...cells };
                      if (e.target.value) next[selected] = e.target.value;
                      else delete next[selected];
                      change({ ...layout, cells: next });
                    }}
                  />
                </label>
                <small>
                  Manual transcription for this layout only. Review decisions stay unchanged.
                </small>
                <button
                  className="secondary"
                  disabled={rowIndex === rows.length - 1 && colIndex === columns.length - 1}
                  onClick={() =>
                    colIndex === columns.length - 1
                      ? choose(rowIndex + 1, 0)
                      : choose(rowIndex, colIndex + 1)
                  }
                >
                  Next cell
                  <ChevronRight />
                </button>
              </>
            ) : (
              <>
                {mode === "row" ? (
                  <label>
                    Printed line or label
                    <input
                      value={row.label}
                      maxLength={80}
                      onChange={(e) =>
                        change({
                          ...layout,
                          rows: rows.map((r, i) =>
                            i === rowIndex ? { ...r, label: e.target.value } : r,
                          ),
                        })
                      }
                    />
                  </label>
                ) : (
                  <>
                    <label>Observed header{headerInput(col, colIndex)}</label>
                    <label>Mapped field{fieldInput(col, colIndex)}</label>
                  </>
                )}
                <div className={styles.bounds}>
                  {([0, 1] as const).map((edge) => (
                    <label key={edge}>
                      {(axis === "row" ? ["Top", "Bottom"] : ["Left", "Right"])[edge]} %
                      <input
                        type="number"
                        step=".01"
                        min="0"
                        max="100"
                        key={active + ":" + list[active][edge]}
                        defaultValue={+(list[active][edge] * 100).toFixed(4)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") e.currentTarget.blur();
                        }}
                        onBlur={(e) => {
                          const value = e.target.valueAsNumber;
                          if (Number.isFinite(value) && value !== Number(e.target.defaultValue))
                            change(moveEdge(layout, axis, active, edge, value / 100));
                          e.target.value = e.target.defaultValue;
                        }}
                      />
                    </label>
                  ))}
                </div>
                <div className={styles.tools}>
                  <button
                    disabled={full}
                    className="secondary"
                    onClick={() => {
                      change(insert(layout, axis, active, "split"));
                      selectIndex(active + 1);
                    }}
                  >
                    Split {axis}
                  </button>
                  <button className="secondary" disabled={list.length === 1} onClick={remove}>
                    <X />
                    Remove
                  </button>
                  {emptyBefore && (
                    <button
                      className="secondary"
                      disabled={full}
                      onClick={() => change(insert(layout, axis, active, "before"))}
                    >
                      <Plus />
                      Add before
                    </button>
                  )}
                  {emptyAfter && (
                    <button
                      className="secondary"
                      disabled={full}
                      onClick={() => {
                        change(insert(layout, axis, active, "after"));
                        selectIndex(active + 1);
                      }}
                    >
                      <Plus />
                      Add after
                    </button>
                  )}
                </div>
                <small>
                  Split to add a missing {axis} inside the selection. New labels start blank.
                  Removing a {axis} leaves a gap.
                </small>
              </>
            )}
          </section>
        </div>
      </fieldset>
      <div className={styles.summary}>
        <p>
          {doc.batchId
            ? "Saving changes row alignment for matching printed lines and stores the field map and cell text separately from review decisions."
            : "Save this page to keep corrections and export its layout."}
        </p>
        {doc.version > 0 && (
          <a href={doc.url + "/export?version=" + doc.version}>Export saved JSON</a>
        )}
      </div>
      <datalist id="schema-fields">
        {fields.map((f) => (
          <option key={f} value={f} />
        ))}
      </datalist>
      <details className={styles.mappings}>
        <summary>
          All field mappings · {mapped} of {columns.length} mapped
        </summary>
        <p>
          Keep the original wording and map it to a known or custom field. Leave unresolved fields
          blank.
        </p>
        <div className={styles.mapRow}>
          <span>#</span>
          <strong>Observed header</strong>
          <strong>Mapped field</strong>
        </div>
        {columns.map((c, i) => (
          <div className={styles.mapRow} key={c.id}>
            <button
              className="secondary"
              aria-label={"Locate column " + (i + 1)}
              onClick={() => {
                choose(rowIndex, i);
                setMode("column");
                view.current?.scrollIntoView({ block: "center" });
              }}
            >
              {i + 1}
            </button>
            <input
              disabled={busy}
              aria-label={"Original wording " + (i + 1)}
              value={c.label}
              maxLength={300}
              onChange={(e) => updateColumn(i, { label: e.target.value })}
            />
            <input
              disabled={busy}
              aria-label={"Field mapping " + (i + 1)}
              value={c.field}
              list="schema-fields"
              maxLength={120}
              onChange={(e) => updateColumn(i, { field: e.target.value })}
            />
          </div>
        ))}
      </details>
    </div>
  );
}

export default function LayoutPage(props: Props) {
  return (
    <>
      <Title>Layouts &amp; templates</Title>
      {props.document ? <Editor {...props} document={props.document} /> : <Library {...props} />}
    </>
  );
}
