import { useEffect, useRef, useState } from "react";
import { ArrowLeft, Check, ChevronLeft, ChevronRight, Ellipsis, ScanLine } from "lucide-react";
import { Alert, Menu, Progress, Title, useGuard, useSession } from "../components/ui";
import { Plate } from "../components/plate";
import { ask } from "../components/confirm";
import { useKeysList } from "../components/command";
import { modelName } from "../lib/cells";
import { isAway, useHere } from "../lib/nav";
import { send } from "../lib/send";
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
type Filter = "flagged" | "pending" | "reviewed" | "all";
const inFilter: Record<Filter, (c: Cell) => boolean> = {
  flagged: (c) => !!c.reason && !c.decision,
  pending: (c) => !c.decision,
  reviewed: (c) => !!c.decision,
  all: () => true,
};

const written = (s: string | null) => (s === null ? "Can’t read" : s === "" ? "Blank" : s);
const shown = (r: Reading | null) =>
  !r ? "No reading" : r.status === "illegible" ? "Can’t read" : written(r.text);

type Box = { left: number; top: number; width: number; height: number };

/** The cell with a little of the page around it, so a stroke that crosses the rule is not cut off. */
function Crop({ src, row, col }: { src: string; row: Row; col: Column }) {
  const ref = useRef<HTMLCanvasElement>(null);
  const [img, setImg] = useState<HTMLImageElement>();
  const [error, setError] = useState(false);
  const [box, setBox] = useState<Box>();
  useEffect(() => {
    let live = true;
    const image = new Image();
    image.src = src;
    image.decode().then(
      () => live && setImg(image),
      () => live && setError(true),
    );
    return () => {
      live = false;
    };
  }, [src]);
  useEffect(() => {
    const canvas = ref.current;
    if (!img || !canvas) return;
    const w = img.naturalWidth,
      h = img.naturalHeight;
    const width = (col.right - col.left) * w,
      height = (row.bottom - row.top) * h;
    const padX = Math.max(width * 0.12, 10),
      padY = height * 0.45;
    const wide = width + 2 * padX,
      tall = height + 2 * padY;
    const scale = Math.min(5, 1500 / wide, 420 / tall);
    canvas.width = Math.round(wide * scale);
    canvas.height = Math.round(tall * scale);
    canvas
      .getContext("2d")!
      .drawImage(
        img,
        col.left * w - padX,
        row.top * h - padY,
        wide,
        tall,
        0,
        0,
        canvas.width,
        canvas.height,
      );
    const part = (n: number, of: number) => (n / of) * 100;
    setBox({
      left: part(padX, wide),
      top: part(padY, tall),
      width: part(width, wide),
      height: part(height, tall),
    });
  }, [img, row, col]);
  return (
    <div className="cell-photo" aria-busy={!img && !error}>
      {error && <p>The scan did not load. Open the original before you decide.</p>}
      <div hidden={!img}>
        <canvas ref={ref} aria-label="Original cell crop" />
        {box && (
          <i
            className="lens"
            style={Object.fromEntries(Object.entries(box).map(([k, v]) => [k, v + "%"]))}
          />
        )}
      </div>
    </div>
  );
}

function Launch({
  p,
  run,
  ready,
  busy,
  start,
}: {
  p: Props;
  run: Run | null;
  ready: boolean;
  busy: boolean;
  start: () => void;
}) {
  const running = run?.status === "running";
  const left = 2 * p.panels - (run?.done.reduce((a, b) => a + b, 0) ?? 0);
  return (
    <section className="launch">
      <img src={p.image} alt="Saved form preview" />
      <div>
        <h1>
          {running
            ? "Reading the cells"
            : run
              ? "The reading stopped early"
              : "Read every cell twice"}
        </h1>
        <p>
          Two models read the same {p.rows.length * p.columns.length} cells without seeing each
          other’s answers or yours. You check the cells where they differ.
        </p>
        <ul>
          {p.models.map((m, i) => (
            <li key={m}>
              <strong>{modelName(m)}</strong>
              {run && (
                <>
                  <small>
                    {run.done[i]} of {p.panels} sections read
                  </small>
                  <Progress done={run.done[i]} total={p.panels} />
                </>
              )}
              {run?.errors[i] && <Alert>{run.errors[i]}</Alert>}
            </li>
          ))}
        </ul>
        <Alert>{run?.errors.run}</Alert>
        {running ? (
          <p aria-live="polite">You can leave this page. The reading carries on.</p>
        ) : (
          <>
            <div>
              <button disabled={!ready || busy || (!run && p.latest !== p.version)} onClick={start}>
                <ScanLine />
                {busy ? "Starting…" : run ? "Read the rest" : "Send to both models"}
              </button>
            </div>
            <p className="muted">
              This sends pictures of the cells to both providers and can cost money. It takes {left}{" "}
              requests if none need a second try.
            </p>
          </>
        )}
      </div>
    </section>
  );
}

export default function Transcription(p: Props) {
  const { csrf } = useSession();
  const here = useHere();
  const base = "/transcriptions/" + p.sourceId + "/" + p.version;
  const [run, setRun] = useState(p.run);
  const [cells, setCells] = useState<Cell[]>([]);
  const [ready, setReady] = useState(false);
  const [filter, setFilter] = useState<Filter>("flagged");
  const [selected, setSelected] = useState("");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState("");
  const running = run?.status === "running",
    complete = run?.status === "complete";

  const tally = (f: Filter) => cells.filter(inFilter[f]).length;
  const list = cells.filter(inFilter[filter]);
  const at = Math.max(
    0,
    list.findIndex((c) => c.key === selected),
  );
  const cell: Cell | undefined = list[at];
  const place = (c: Cell) =>
    "Row " +
    (p.rows[c.row].label || c.row + 1) +
    ", " +
    (p.columns[c.column].field || p.columns[c.column].label || "column " + (c.column + 1));

  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        const response = await fetch(base + "/status", { cache: "no-store" });
        if (!response.ok) throw Error();
        const state: { run: Run | null; cells?: Cell[] } = await response.json();
        if (!active) return;
        setRun(state.run);
        setReady(true);
        setError("");
        if (state.cells) {
          setCells(state.cells);
          setFilter(state.cells.some(inFilter.flagged) ? "flagged" : "all");
        }
        if (state.run?.status === "running") timer = setTimeout(refresh, 1800);
      } catch {
        if (active) setError("Lost touch with the reader. Reload this page to reconnect.");
      }
    }
    void refresh();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [base, running]);

  useGuard(() => !!text.trim());

  async function start() {
    setBusy(true);
    setError("");
    try {
      const next = await send<Run>(base + "/start", csrf, {
        models: p.models,
        resume: run?.status === "failed",
      });
      if (!here()) return;
      if (next.status !== "running") location.reload();
      setRun(next);
      setCells([]);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function go(key: string) {
    if (
      text &&
      !(await ask({
        title: "Leave this cell without saving?",
        body: "What you typed for it is lost.",
        action: "Leave the cell",
        danger: true,
      }))
    )
      return false;
    setSelected(key);
    setText("");
    setSaved("");
    return true;
  }
  async function decide(choice: string) {
    if (!cell || busy || !complete) return;
    setError("");
    setBusy(true);
    try {
      const decision = await send<Decision>(base + "/review", csrf, {
        cell: cell.key,
        version: cell.decision?.version ?? 0,
        choice,
        value: choice === "custom" ? text : null,
      });
      const leaves = filter === "flagged" || filter === "pending";
      const next = list[at + 1] ?? (leaves ? list[0] : cell);
      setCells(cells.map((c) => (c.key === cell.key ? { ...c, decision } : c)));
      setSelected(next.key);
      setText("");
      setSaved(place(cell) + " saved as " + written(decision.value));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  useKeysList("Checking a cell", [
    ["Take the first reading", "1"],
    ["Take the second reading", "2"],
  ]);

  // 1 and 2 take a reading from anywhere on the page except a text box.
  const keys = useRef(decide);
  keys.current = decide;
  const readings = [cell?.primary, cell?.second];
  const has = useRef(readings);
  has.current = readings;
  useEffect(() => {
    function press(e: KeyboardEvent) {
      if (e.ctrlKey || e.metaKey || e.altKey || isAway()) return;
      if (e.target instanceof HTMLElement && e.target.closest("input, textarea, select")) return;
      const i = ["1", "2"].indexOf(e.key);
      if (i >= 0 && has.current[i]) void keys.current(i ? "second" : "primary");
    }
    addEventListener("keydown", press);
    return () => removeEventListener("keydown", press);
  }, []);

  return (
    <div className="reader">
      <Title>{"Cells of " + p.name}</Title>
      <header className="bar">
        <div className="where">
          <a className="back" href={p.back} aria-label="Layout editor">
            <ArrowLeft />
            <span>Layout editor</span>
          </a>
          <strong>{p.name}</strong>
          {saved ? (
            <span className="just-saved" role="status" key={saved}>
              <Check /> {saved}
            </span>
          ) : (
            cells.length > 0 && <span className="left">{tally("flagged")} flagged for review</span>
          )}
        </div>
        <div className="scan-tools">
          {run && !running && (
            <a className="button secondary" href={base + "/csv"}>
              Download CSV
            </a>
          )}
          <Menu className="more" label="More" summary={<Ellipsis />}>
            <a href={p.image} target="_blank" rel="noreferrer">
              Open the whole scan
            </a>
            {run && !running && <a href={base + "/export"}>Every reading and decision (JSON)</a>}
            {p.batchId && (
              <a href={"/batches/" + p.batchId + "/coverage"}>Compare with the batch</a>
            )}
          </Menu>
        </div>
      </header>
      {(error || p.latest !== p.version) && (
        <div className="gridder-notes">
          <Alert>{error}</Alert>
          {p.latest !== p.version && (
            <Alert>
              This page has a newer layout. These readings belong to layout v{p.version}.
            </Alert>
          )}
        </div>
      )}
      {!complete && <Launch p={p} run={run} ready={ready} busy={busy} start={start} />}
      {run && !running && cells.length > 0 && (
        <div className="reader-body">
          <nav className="reader-list" aria-label="Cells">
            <label>
              Show
              <select
                value={filter}
                disabled={busy}
                onChange={(e) => {
                  const to = e.target.value as Filter;
                  void go("").then((left) => left && setFilter(to));
                }}
              >
                <option value="flagged">Flagged ({tally("flagged")})</option>
                <option value="pending">Not reviewed ({tally("pending")})</option>
                <option value="reviewed">Reviewed ({tally("reviewed")})</option>
                <option value="all">All cells ({cells.length})</option>
              </select>
            </label>
            <ol>
              {list.map((c, i) => (
                <li key={c.key}>
                  <button
                    className="plain"
                    aria-pressed={at === i}
                    disabled={busy}
                    onClick={() => void go(c.key)}
                  >
                    <span>{place(c)}</span>
                    <small>{c.decision ? "Reviewed" : (c.reason ?? "Models agree")}</small>
                  </button>
                </li>
              ))}
            </ol>
          </nav>
          {cell ? (
            <section className="reader-cell">
              <div className="split">
                <div>
                  <h1>{place(cell)}</h1>
                  <p className="muted">{cell.reason ?? "The models agree."}</p>
                </div>
                <div className="line">
                  <small>
                    {at + 1} of {list.length}
                  </small>
                  <div className="cluster">
                    <button
                      className="plain"
                      aria-label="Previous cell"
                      disabled={busy || !at}
                      onClick={() => void go(list[at - 1].key)}
                    >
                      <ChevronLeft />
                    </button>
                    <button
                      className="plain"
                      aria-label="Next cell"
                      disabled={busy || at === list.length - 1}
                      onClick={() => void go(list[at + 1].key)}
                    >
                      <ChevronRight />
                    </button>
                  </div>
                </div>
              </div>
              <Crop src={p.image} row={p.rows[cell.row]} col={p.columns[cell.column]} />
              {cell.decision && (
                <Alert ok>
                  Reviewed as <span className="value">{written(cell.decision.value)}</span>
                </Alert>
              )}
              <div className="choices">
                {readings.map((r, i) => (
                  <button
                    key={i}
                    className="secondary choice"
                    disabled={busy || !complete || !r}
                    onClick={() => decide(i ? "second" : "primary")}
                  >
                    <kbd>{i + 1}</kbd>
                    <span>
                      <span className="value">{shown(r ?? null)}</span>
                      <small>
                        {modelName(p.models[i])}
                        {r?.status === "uncertain" && ", not sure"}
                      </small>
                    </span>
                  </button>
                ))}
                {cell.manual != null && (
                  <button
                    className="secondary choice"
                    disabled={busy || !complete}
                    onClick={() => decide("manual")}
                  >
                    <span>
                      <span className="value">{written(cell.manual)}</span>
                      <small>Typed in the layout editor</small>
                    </span>
                  </button>
                )}
              </div>
              {complete ? (
                <form
                  className="own"
                  onSubmit={(e) => {
                    e.preventDefault();
                    if (text.trim()) void decide("custom");
                  }}
                >
                  <label>
                    Neither is right
                    <input
                      className="value"
                      value={text}
                      disabled={busy}
                      maxLength={4000}
                      placeholder="Type what the scan shows"
                      onChange={(e) => setText(e.target.value)}
                    />
                  </label>
                  <button disabled={busy || !text.trim()}>Save correction</button>
                  <button
                    type="button"
                    className="secondary"
                    disabled={busy}
                    onClick={() => decide("blank")}
                  >
                    Blank on the scan
                  </button>
                  <button
                    type="button"
                    className="secondary"
                    disabled={busy}
                    onClick={() => decide("illegible")}
                  >
                    Can’t read it
                  </button>
                </form>
              ) : (
                <p>Finish the reading above before you review these cells.</p>
              )}
            </section>
          ) : (
            <section className="blank">
              <Plate scene="done" />
              <h1>Nothing left here</h1>
              <p>
                {filter === "flagged"
                  ? "Every flagged cell has an answer. The rest are cells where the two models agree."
                  : "No cells match. Choose All cells to look through the page."}
              </p>
              <div className="line">
                <button className="secondary" onClick={() => setFilter("all")}>
                  Show all cells
                </button>
              </div>
            </section>
          )}
        </div>
      )}
    </div>
  );
}
