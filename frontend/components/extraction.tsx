import { ScanLine, Square, Play } from "lucide-react";
import type { Run, ProgressData } from "../lib/types";
import { Progress, Post, Alert } from "./ui";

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
      <div className="two">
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
        <label>
          Models to use
          <select name="model_choice">
            <option value="primary">Primary · {models.primary}</option>
            <option value="comparison">Comparison · {models.comparison}</option>
            <option value="both">Both models</option>
          </select>
        </label>
      </div>
      <label className="compare-pipelines">
        <input type="checkbox" name="compare_pipelines" value="true" />
        Also run the other pipeline for comparison
      </label>
      {!!layout_count && (
        <label className="compare-pipelines">
          <input type="checkbox" name="mapped_fields" value="true" />
          Use only mapped fields on {layout_count} pages with saved layouts. Other pages keep the
          standard census fields. This run keeps a snapshot of the mappings.
        </label>
      )}
      {Object.values(pipelines).map((p) => (
        <small key={p.short}>
          <strong>{p.short}</strong> · {p.description}
        </small>
      ))}
      <small>
        With both models, the primary model supplies the review draft. Each additional combination
        creates a separate comparison draft. A pinned review stays on its current run until you switch.
        Check the scan before accepting a reading.
      </small>
      <div>
        <button>
          <Play />
          {again ? "Start a new run" : "Start extraction"}
        </button>
      </div>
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
  };
  return (
    <article className="run-card current-run" data-run-id={r.id}>
      <div className="split">
        <div>
          <h3 title={r.model}>
            Run #{r.id} · {r.label}
          </h3>
          <small>{note}</small>
        </div>
        <span className={"badge " + s.status}>{s.status.replaceAll("_", " ")}</span>
      </div>
      <p>{s.message}</p>
        {s.last_saved_page != null && <small>Last saved page {s.last_saved_page} · {s.last_saved_at}</small>}
        {s.uncertain_billing && <Alert>Check the provider’s request history before retrying. A request may already have been billed.</Alert>}
      {s.possibly_stalled && (
        <Alert>
          No new checkpoint in 10 minutes. Check recent activity before restarting the worker. The
          request may still be running.
        </Alert>
      )}
      <Progress done={s.percent} total={100} />
      <div className="split">
        <span>
          {s.completed_pages}/{s.total_pages} pages saved
        </span>
        <b>{s.percent}%</b>
      </div>
      <dl className="run-metrics">
        {Object.entries(stats).map(([key, value]) => (
          <div key={key}>
            <dt>{key}</dt>
            <dd>{value ?? "—"}</dd>
          </div>
        ))}
      </dl>
      <small>
        Run attempt {s.job_attempt || 1} · Last update {s.last_update || "—"}
      </small>
      <Alert>{s.action_required}</Alert>
      {s.can_resume && (
        <Post to={url + "/resume"} className="line">
          <button>Resume after resolving the issue</button>
          <small>Completed pages will be skipped.</small>
        </Post>
      )}
      {(active || s.status === "failed") && r.can_switch && (
        <Post to={url + "/switch-to-fast"} className="line">
          <button className="secondary">Switch to fast extraction</button>
          <small>Preserves this run and starts a legacy Gemini Flash row-band run.</small>
        </Post>
      )}
      {active && (
        <Post to={url + "/cancel"} className="line">
          <button className="secondary">
            <Square />
            Stop safely
          </button>
          <small>Completed pages stay available.</small>
        </Post>
      )}
      <details>
        <summary>Recent activity and technical details</summary>
        <ol>
          {s.events
            .slice(-6)
            .reverse()
            .map((e, i) => (
              <li key={i}>
                {e.at} · {e.message || e.type}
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
}: {
  options: ExtractionProps;
  url: string;
  source: number | null;
  pinned: boolean;
  ready: boolean;
  live?: Record<number, ProgressData>;
}) {
  const current = o.current_runs,
    earlier = o.earlier_runs;
  const state = (r: Run) => live?.[r.id] ?? o.run_snapshots[r.id];
  return (
    <section className="panel">
      <h2 className="line">
        <ScanLine />
        Extraction
      </h2>
      <p>
        {ready
          ? "Progress is saved after each page. Retries and worker restarts keep completed pages."
          : "Finish the page manifest to start extraction."}
      </p>
      {ready && !current.length && <RunForm {...o} again={false} url={url} />}
      {current.map((r) => (
        <RunCard key={r.id} run={r} state={state(r)} note={label(r, source, pinned)} />
      ))}
      {!!earlier.length && (
        <details>
          <summary>Previous extraction runs ({earlier.length})</summary>
          {earlier.map((r) => (
            <details key={r.id}>
              <summary title={r.model}>
                Run #{r.id} · {r.label} · {r.status} · {state(r).completed_pages}/{state(r).total_pages}{" "}
                pages {label(r, source, pinned)}
              </summary>
              <p>{state(r).message}</p>
              {state(r).error && <pre>{state(r).error}</pre>}
            </details>
          ))}
        </details>
      )}
      {ready && current.length > 0 && (
        <details className="rerun-panel" hidden={current.some((run) => !state(run).terminal)}>
          <summary>Start another extraction</summary>
          <p>
            Existing drafts and decisions stay on their runs. Once review starts, you can switch to a
            new run explicitly.
          </p>
          <RunForm {...o} again url={url} />
        </details>
      )}
    </section>
  );
}
