import { useEffect, useRef, useState } from "react";
import { ArrowLeft, Check, ChevronLeft, ChevronRight, Download, ScanLine } from "lucide-react";
import { Alert, Title, useSession } from "../components/ui";
import styles from "../styles/transcription.module.css";
export { getServerSideProps } from "../lib/server";

type Reading = { text: string; status: "blank" | "clear" | "uncertain" | "illegible" };
type Decision = { version: number; value: string | null; choice: string };
type Cell = {
  key: string;
  row: number;
  column: number;
  manual: string | null;
  primary: Reading | null;
  second: Reading | null;
  reason: string | null;
  decision: Decision | null;
};
type Run = {
  status: "running" | "complete" | "failed";
  errors: Record<string, string>;
  done: number[];
};
type Row = { top: number; bottom: number; label: string };
type Column = { left: number; right: number; label: string; field: string };
type Props = {
  batchId?: number | null;
  sourceId: number;
  version: number;
  latest: number;
  models: string[];
  run: Run | null;
  panels: number;
  name: string;
  image: string;
  back: string;
  rows: Row[];
  columns: Column[];
  templateVersion: number | null;
};
const modelName = (s: string) => s.split("/").pop();
const literal = (s: string | null) => (s === null ? "Illegible" : s === "" ? "Blank" : s);
const display = (r: Reading | null) =>
  !r ? "Unavailable" : r.status === "illegible" ? "Illegible" : literal(r.text);

function Crop({ src, row, col }: { src: string; row: Row; col: Column }) {
  const ref = useRef<HTMLCanvasElement>(null);
  const [img, setImg] = useState<HTMLImageElement>();
  const [error, setError] = useState(false);
  useEffect(() => {
    const image = new Image();
    image.onload = () => setImg(image);
    image.onerror = () => setError(true);
    image.src = src;
    return () => {
      image.onload = null;
      image.onerror = null;
    };
  }, [src]);
  useEffect(() => {
    const canvas = ref.current;
    if (!img || !canvas) return;
    const w = img.naturalWidth,
      h = img.naturalHeight;
    const x = Math.floor(col.left * w),
      y = Math.floor(row.top * h);
    const cw = Math.ceil(col.right * w) - x,
      ch = Math.ceil(row.bottom * h) - y;
    const scale = Math.min(5, 1400 / cw, 390 / ch);
    canvas.width = Math.max(1, Math.round(cw * scale));
    canvas.height = Math.max(1, Math.round(ch * scale));
    canvas.getContext("2d")?.drawImage(img, x, y, cw, ch, 0, 0, canvas.width, canvas.height);
  }, [img, row, col]);
  return (
    <div className={styles.crop}>
      {error
        ? "Scan unavailable. Check the original before reviewing."
        : !img
          ? "Loading original…"
          : null}
      <canvas hidden={!img} ref={ref} aria-label="Original cell crop" />
    </div>
  );
}

export default function Transcription(p: Props) {
  const { csrf } = useSession();
  const base = "/transcriptions/" + p.sourceId + "/" + p.version;
  const [run, setRun] = useState(p.run);
  const [cells, setCells] = useState<Cell[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [selected, setSelected] = useState("");
  const [filter, setFilter] = useState("flagged");
  const [text, setText] = useState("");
  const [notice, setNotice] = useState("");
  const [ready, setReady] = useState(false);
  const total = p.rows.length * p.columns.length;
  const running = run?.status === "running",
    complete = run?.status === "complete";
  const flagged = cells.filter((c) => c.reason && !c.decision);
  const reviewed = cells.filter((c) => c.decision);
  const list =
    filter === "flagged"
      ? flagged
      : filter === "reviewed"
        ? reviewed
        : filter === "pending"
          ? cells.filter((c) => !c.decision)
          : cells;
  const at = Math.max(
    0,
    list.findIndex((c) => c.key === selected),
  );
  const cell = list[at];
  const row = cell && p.rows[cell.row],
    col = cell && p.columns[cell.column];
  const label = (c: Cell) =>
    "Row " +
    (p.rows[c.row].label || String(c.row + 1)) +
    " · " +
    (p.columns[c.column].field || p.columns[c.column].label || "Column " + (c.column + 1));
  const fits = run ? run.done.reduce((a, b) => a + b, 0) : 0;
  async function post(path: string, body: object) {
    const response = await fetch(base + path, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": csrf,
        Accept: "application/json",
      },
      body: JSON.stringify(body),
    });
    const result = await response.json().catch(() => null);
    if (!response.ok || !result)
      throw Error(
        typeof result?.detail === "string"
          ? result.detail
          : "Could not save. Check your sign-in and reload.",
      );
    return result;
  }
  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        const res = await fetch(base + "/status", { cache: "no-store" });
        if (!res.ok) throw Error();
        const state: { run: Run | null; cells?: Cell[] } = await res.json();
        if (!active) return;
        setRun(state.run);
        setReady(true);
        setError("");
        if (state.cells) {
          setCells(state.cells);
          setFilter(state.cells.some((c) => c.reason && !c.decision) ? "flagged" : "all");
        }
        if (state.run?.status === "running") timer = setTimeout(refresh, 1800);
      } catch {
        if (active) {
          setError("Could not check progress. Refresh this page to reconnect.");
        }
      }
    }
    refresh();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [base, running]);
  async function start() {
    setBusy(true);
    setError("");
    try {
      const r = await post("/start", { models: p.models, resume: run?.status === "failed" });
      if (r.status !== "running") location.reload();
      else {
        setRun(r);
        setCells([]);
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  function navigate(key: string) {
    if (text && !window.confirm("Discard the unsaved correction?")) return false;
    setSelected(key);
    setText("");
    setNotice("");
    return true;
  }
  async function decide(choice: string) {
    if (!cell || busy) return;
    if (
      text &&
      choice !== "custom" &&
      !window.confirm("Use this reading instead of your unsaved correction?")
    )
      return;
    setError("");
    setBusy(true);
    try {
      const decision = await post("/review", {
        cell: cell.key,
        version: cell.decision?.version ?? 0,
        choice,
        value: choice === "custom" ? text : null,
      });
      const next = list[at + 1] ?? (filter === "flagged" || filter === "pending" ? list[0] : cell);
      setCells(cells.map((c) => (c.key === cell.key ? { ...c, decision } : c)));
      setSelected(next.key);
      setText("");
      setNotice("Saved " + label(cell) + " · " + literal(decision.value));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className={styles.page}>
      <Title>Handwritten cell transcription</Title>
      <div className="split">
        <a className="back" href={p.back}>
          <ArrowLeft /> Layout editor
        </a>
        <a href={p.image} target="_blank" rel="noreferrer">
          Open original scan
        </a>
      </div>
      <div className="split heading">
        <div>
          <div className="kicker">
            Page v{p.version} {p.templateVersion && " · Template v" + p.templateVersion} · {p.name}
          </div>
          <h1>
            {!run
              ? "Transcribe handwritten cells"
              : complete
                ? "Review cell readings"
                : "Cell transcription"}
          </h1>
          <p>
            {p.rows.length} rows · {p.columns.length} columns · {total} cells including unmapped
            fields
          </p>
        </div>
        {run && !running && (
          <div className="line">
            <a className="button secondary" href={base + "/csv"}>
              <Download /> Draft CSV
            </a>
            <a href={base + "/export"}>Audit JSON</a>
          </div>
        )}
      </div>
      <Alert>{error}</Alert>
      {p.batchId && <p>For census releases, <a href={"/batches/" + p.batchId + "/coverage"}>compare saved corrections</a> on runs using this exact layout revision. Other revisions remain separate.</p>}
      {p.latest !== p.version && (
        <Alert>
          This page now has a newer layout. These readings stay with revision {p.version}.
        </Alert>
      )}
      {!complete && (
        <section className={"panel " + styles.launch}>
          <img src={p.image} alt="Saved form preview" />
          <div>
            <h2>
              {running
                ? "Reading cells independently"
                : run
                  ? "Reading interrupted"
                  : "Two independent readings"}
            </h2>
            <p>
              Each model sees the same numbered cell crops and column labels. Manual entries and the
              other model’s answers stay out of the request.
            </p>
            {p.models.map((m, i) => (
              <div key={i} className={styles.model}>
                <div className="split">
                  <strong>{modelName(m)}</strong>
                  <small>{i ? "Independent check" : "Primary"}</small>
                </div>
                {run && (
                  <>
                    <progress value={run.done[i]} max={p.panels} />
                    <small>
                      {run.done[i]} of {p.panels} panels saved
                    </small>
                  </>
                )}
                {run?.errors[i] && <Alert>{run.errors[i]}</Alert>}
              </div>
            ))}
            <Alert>{run?.errors.run}</Alert>
            {running ? (
              <p aria-live="polite">You can leave this page and return to see progress.</p>
            ) : (
              <>
                <p>
                  Starting sends crops and headings through Portkey to both hosted models. Provider
                  charges may apply. {2 * p.panels - fits} requests planned before retries.
                </p>
                <button
                  disabled={!ready || busy || (!run && p.latest !== p.version)}
                  onClick={start}
                >
                  <ScanLine />
                  {busy ? "Starting…" : run ? "Retry unfinished panels" : "Send to both models"}
                </button>
              </>
            )}
          </div>
        </section>
      )}
      {run && !running && cells.length > 0 && (
        <>
          <div className={styles.stats}>
            <strong>{flagged.length} flagged for review</strong>
            <span>{cells.filter((c) => c.reason === "Disagreement").length} disagreements</span>
            <span>{reviewed.length} reviewed</span>
            <small>Agreements remain drafts until reviewed.</small>
          </div>
          <div className={styles.grid}>
            <div className={"panel " + styles.queue}>
              <label>
                Review queue
                <select
                  disabled={busy}
                  value={filter}
                  onChange={(e) => {
                    if (navigate("")) setFilter(e.target.value);
                  }}
                >
                  <option value="flagged">Flagged ({flagged.length})</option>
                  <option value="pending">Unreviewed ({total - reviewed.length})</option>
                  <option value="all">All cells ({total})</option>
                  <option value="reviewed">Reviewed ({reviewed.length})</option>
                </select>
              </label>
              <div className={styles.list}>
                {list.map((c, i) => (
                  <button
                    className="plain"
                    key={c.key}
                    aria-pressed={at === i}
                    disabled={busy}
                    onClick={() => navigate(c.key)}
                  >
                    <span>{label(c)}</span>
                    <small>{c.decision ? "Reviewed" : c.reason || "Agreement"}</small>
                  </button>
                ))}
              </div>
            </div>
            <section className={"panel " + styles.main}>
              <div role="status" className={styles.notice}>
                {notice}
              </div>
              {cell ? (
                <>
                  <div className="split">
                    <h2>{label(cell)}</h2>
                    <div className="line">
                      <button
                        className="secondary"
                        aria-label="Previous cell"
                        disabled={busy || at === 0}
                        onClick={() => navigate(list[at - 1].key)}
                      >
                        <ChevronLeft />
                      </button>
                      <small>
                        {at + 1} / {list.length}
                      </small>
                      <button
                        className="secondary"
                        aria-label="Next cell"
                        disabled={busy || at === list.length - 1}
                        onClick={() => navigate(list[at + 1].key)}
                      >
                        <ChevronRight />
                      </button>
                    </div>
                  </div>
                  <p>
                    Column {cell.column + 1} · {col.label || "No observed heading"} ·{" "}
                    <strong>{cell.reason || "Agreement"}</strong>
                  </p>
                  <Crop src={p.image} row={row} col={col} />
                  <div className={styles.readings}>
                    {[cell.primary, cell.second].map((r, i) => (
                      <div className={styles.reading} key={i}>
                        <small>
                          {modelName(p.models[i])} · {r?.status ?? "missing"}
                        </small>
                        <strong>{display(r)}</strong>
                        <button
                          className={i ? "secondary" : ""}
                          disabled={busy || !complete || !r}
                          onClick={() => decide(i ? "second" : "primary")}
                        >
                          Use {i ? "second" : "primary"} reading
                        </button>
                      </div>
                    ))}
                  </div>
                  {cell.manual != null && (
                    <div className="split">
                      <span>Saved manual text · {literal(cell.manual)}</span>
                      <button
                        className="secondary"
                        disabled={busy || !complete}
                        onClick={() => decide("manual")}
                      >
                        Keep manual text
                      </button>
                    </div>
                  )}
                  {cell.decision && (
                    <Alert ok>
                      Reviewed · {literal(cell.decision.value)} · revision {cell.decision.version}
                    </Alert>
                  )}
                  {complete ? (
                    <>
                      <label>
                        Corrected text
                        <textarea
                          value={text}
                          disabled={busy}
                          maxLength={4000}
                          rows={2}
                          onChange={(e) => setText(e.target.value)}
                        />
                      </label>
                      <div className="line">
                        <button disabled={busy || !text.trim()} onClick={() => decide("custom")}>
                          <Check /> Save correction
                        </button>
                        <button
                          className="secondary"
                          disabled={busy}
                          onClick={() => decide("blank")}
                        >
                          Mark blank
                        </button>
                        <button
                          className="secondary"
                          disabled={busy}
                          onClick={() => decide("illegible")}
                        >
                          Illegible
                        </button>
                      </div>
                    </>
                  ) : (
                    <p>Retry unfinished panels to enable review.</p>
                  )}
                </>
              ) : (
                <div>
                  <h2>No cells left in this queue</h2>
                  <p>Select All cells to inspect the full transcription.</p>
                </div>
              )}
            </section>
          </div>
          <p>
            Draft CSV uses your decisions first, then existing manual entries, then the primary
            reading. Review status and flags are included. These decisions stay with this form
            revision.
          </p>
        </>
      )}
    </div>
  );
}
