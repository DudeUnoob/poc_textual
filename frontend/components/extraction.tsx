import { Play, Square } from "lucide-react";
import type { ProgressData, Run } from "../lib/types";
import { modelName } from "../lib/cells";
import { Alert, Post, Progress } from "./ui";

type Options = {
  layout_count?: number;
  models: { primary: string; comparison: string };
  pipelines: Record<string, { label: string; short: string; description: string }>;
  preselected: string;
};
export type ExtractionProps = Options & {
  current_runs: Run[];
  earlier_runs: Run[];
  run_snapshots: Record<number, ProgressData>;
};
const bare = (model: string) => modelName(model.split("/").at(-1)!);
const words: Record<string, string> = {
  queued: "Waiting to start",
  running: "Reading",
  cancel_requested: "Stopping",
  canceled: "Stopped",
  cancelled: "Stopped",
  completed: "Done",
  failed: "Stopped by a problem",
};
const tone: Record<string, string> = {
  running: "busy",
  queued: "busy",
  completed: "done",
  failed: "bad",
};

/** Where reading stands, for the step heading. */
export function readingState(o: ExtractionProps, live?: Record<number, ProgressData>) {
  const states = o.current_runs.map((r) => live?.[r.id] ?? o.run_snapshots[r.id]);
  const first = states[0];
  const active = states.some((s) => !s.terminal);
  const failed = states.some((s) => s.status === "failed");
  return {
    active,
    failed,
    done: states.length > 0 && !active && !failed && states.some((s) => s.status === "completed"),
    status: !first
      ? "Ready to start"
      : (words[first.status] ?? first.status) +
        " · " +
        first.completed_pages +
        " of " +
        first.total_pages +
        " pages",
  };
}

function RunForm({
  url,
  pipelines,
  models,
  preselected,
  layout_count,
  again,
}: { url: string; again: boolean } & Options) {
  return (
    <Post to={url + "/runs"} className="stack">
      <div className="line start-reading">
        <label>
          Models to use
          <select name="model_choice">
            <option value="primary">{bare(models.primary) + " reads · " + models.primary}</option>
            <option value="comparison">
              {bare(models.comparison) + " reads · " + models.comparison}
            </option>
            <option value="both">Both read, and differences are marked</option>
          </select>
        </label>
        <button>
          <Play />
          {again ? "Start a new run" : "Start reading"}
        </button>
      </div>
      <details className="fold">
        <summary>More options</summary>
        <div className="stack">
          <label>
            Pipeline for review and export
            <select name="pipeline" defaultValue={preselected}>
              {Object.entries(pipelines).map(([key, p]) => (
                <option key={key} value={key}>
                  {p.label}
                </option>
              ))}
            </select>
          </label>
          {Object.values(pipelines).map((p) => (
            <small key={p.short}>
              <strong>{p.short}</strong>. {p.description}
            </small>
          ))}
          <label className="check">
            <input type="checkbox" name="compare_pipelines" value="true" />
            Also run the other pipeline for comparison
          </label>
          {!!layout_count && (
            <label className="check">
              <input type="checkbox" name="mapped_fields" value="true" />
              <span>
                Read only the columns set up in a template on {layout_count}{" "}
                {layout_count === 1 ? "page" : "pages"}. Other pages keep the standard columns.
              </span>
            </label>
          )}
          <small>
            With both models, the first one supplies the review draft and the other is kept for
            comparison. Every extra combination is a separate billed run.
          </small>
        </div>
      </details>
    </Post>
  );
}
function duration(seconds?: number) {
  if (seconds == null) return "—";
  return (seconds >= 60 ? Math.floor(seconds / 60) + "m " : "") + (seconds % 60) + "s";
}
function label(r: Run, source: number | null, pinned: boolean) {
  return source === r.id
    ? "Feeds the review queue" + (pinned ? " (pinned)" : "")
    : r.comparison
      ? "Comparison draft"
      : r.selected_for_review
        ? "Selected for review"
        : "";
}
function RunCard({ run: r, state: s, note }: { run: Run; state: ProgressData; note: string }) {
  const active = ["running", "queued"].includes(s.status);
  const url = "/runs/" + r.id;
  const stats = {
    "Current page": s.current_page ? s.current_page + " · " + (s.current_filename || "") : "—",
    "Current pass": s.current_pass?.replaceAll("_", " "),
    "API attempt": s.api_attempt ? s.api_attempt + "/" + s.max_api_attempts : "—",
    [s.terminal ? "Run duration" : "Time in current step"]: duration(
      s.terminal ? s.elapsed_seconds : s.step_elapsed_seconds,
    ),
    "Automatic retries": s.retry_count,
    "Review rows ready": s.review_rows,
    "Run attempt": s.job_attempt || 1,
    "Last update": s.last_update,
  };
  return (
    <article className="run-card current-run" data-run-id={r.id}>
      <div className="split">
        <h3 title={r.model}>
          {r.label}
          <small>{" Run #" + r.id + (note ? " · " + note : "")}</small>
        </h3>
        <span className={"badge " + (tone[s.status] ?? "")}>{words[s.status] ?? s.status}</span>
      </div>
      <Progress done={s.percent} total={100} />
      <div className="split">
        <p>{s.message}</p>
        <small>
          {s.completed_pages} of {s.total_pages} pages saved
        </small>
      </div>
      {s.uncertain_billing && (
        <Alert>
          Check the provider’s request history before retrying. A request may already have been
          billed.
        </Alert>
      )}
      {s.possibly_stalled && (
        <Alert>
          Nothing saved for 10 minutes. The request may still be running, so check the activity
          below before you restart the reader.
        </Alert>
      )}
      <Alert>{s.action_required}</Alert>
      <div className="line">
        {s.can_resume && (
          <Post to={url + "/resume"}>
            <button title="Pages already read are skipped">Resume after resolving the issue</button>
          </Post>
        )}
        {active && (
          <Post to={url + "/cancel"}>
            <button className="secondary" title="Pages already read stay available">
              <Square />
              Stop safely
            </button>
          </Post>
        )}
        {(active || s.status === "failed") && r.can_switch && (
          <Post to={url + "/switch-to-fast"}>
            <button
              className="secondary"
              title="Keeps this run and starts a Gemini Flash run by row bands"
            >
              Switch to fast extraction
            </button>
          </Post>
        )}
      </div>
      <details className="fold">
        <summary>Details</summary>
        <dl className="facts">
          {Object.entries(stats).map(([key, value]) => (
            <div key={key}>
              <dt>{key}</dt>
              <dd>{value ?? "—"}</dd>
            </div>
          ))}
          {s.last_saved_page != null && (
            <div>
              <dt>Last saved page</dt>
              <dd>{s.last_saved_page + " · " + s.last_saved_at}</dd>
            </div>
          )}
        </dl>
        <ol className="events">
          {s.events
            .slice(-6)
            .reverse()
            .map((e, i) => (
              <li key={i}>
                <small>{e.at}</small> {e.message || e.type}
              </li>
            ))}
        </ol>
        {s.error && (
          <>
            <strong>Provider error</strong>
            <pre>{s.error}</pre>
          </>
        )}
      </details>
    </article>
  );
}
export function Extraction({
  options: o,
  url,
  source,
  pinned,
  ready,
  live,
  template,
}: {
  options: ExtractionProps;
  url: string;
  source: number | null;
  pinned: boolean;
  ready: boolean;
  live?: Record<number, ProgressData>;
  template?: string;
}) {
  const current = o.current_runs,
    earlier = o.earlier_runs;
  const state = (r: Run) => live?.[r.id] ?? o.run_snapshots[r.id];
  return (
    <>
      {ready && !current.length && <RunForm {...o} again={false} url={url} />}
      {!ready && !current.length && (
        <p>Once the pages and columns are set, one click reads them all.</p>
      )}
      {current.map((r) => (
        <RunCard key={r.id} run={r} state={state(r)} note={label(r, source, pinned)} />
      ))}
      {template && (
        <p>
          Unusual form, or rows landing in the wrong place?{" "}
          <a href={template}>Set up rows and columns</a> once and reuse it on every page like it.
        </p>
      )}
      {!!earlier.length && (
        <details className="fold">
          <summary>{"Earlier readings (" + earlier.length + ")"}</summary>
          {earlier.map((r) => (
            <details key={r.id} className="fold">
              <summary title={r.model}>
                Run #{r.id} · {r.label} · {r.status} · {state(r).completed_pages}/
                {state(r).total_pages} pages {label(r, source, pinned)}
              </summary>
              <p>{state(r).message}</p>
              {state(r).error && <pre>{state(r).error}</pre>}
            </details>
          ))}
        </details>
      )}
      {ready && current.length > 0 && (
        <div className="rerun-panel" hidden={current.some((run) => !state(run).terminal)}>
          <details className="fold">
            <summary>Read the pages again</summary>
            <p>
              Existing drafts and decisions stay on their runs. Once review starts, you choose when
              to switch to the new one.
            </p>
            <RunForm {...o} again url={url} />
          </details>
        </div>
      )}
    </>
  );
}
