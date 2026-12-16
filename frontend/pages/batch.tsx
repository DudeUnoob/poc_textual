import { useState } from "react";
import { ArrowRight, Download, Columns2, Check } from "lucide-react";
import {
  Back,
  Title,
  Post,
  Alert,
  Hidden,
  Live,
  Progress,
  useSession,
  useStream,
} from "../components/ui";
import { Manifest, type ManifestProps, type Readiness } from "../components/manifest";
import { Extraction, type ExtractionProps } from "../components/extraction";
import type { Snapshot } from "../lib/types";
export { getServerSideProps } from "../lib/server";
type Props = ManifestProps &
  ExtractionProps & {
    delete_token: string | null;
    since: string;
    stream_runs: string;
    snap: Snapshot;
    switched: number | null;
    left_behind: number;
    queue_count: number;
    error?: string;
  };
export default function BatchPage(props: Props) {
  const { batch: b, snap, since, stream_runs, switched, left_behind, queue_count, error } = props;
  const url = "/batches/" + b.id,
    { user } = useSession();
  // Confirming pages saves in place, so readiness follows each save's answer, not the first render.
  const [{ ready, reason }, setReadiness] = useState<Readiness>({
    ready: props.ready,
    reason: props.reason,
  });
  const { data: s, status } = useStream(
    url + "/stream?since=" + encodeURIComponent(since) + "&runs=" + stream_runs,
    snap,
  );
  const next = s.newer_run_id,
    run = s.run;
  const first =
    props.pages.find((p) => !p.import_error && p.kind === "census") ??
    props.pages.find((p) => !p.import_error);
  const steps = [
    ["Page manifest", ready ? "Confirmed" : "Needs attention", ready],
    [
      "AI extraction",
      run?.status.replaceAll("_", " ") || "Not started",
      run?.status === "completed",
    ],
    [
      "Human review",
      s.rows_left + " rows · " + (s.queue_count ?? queue_count) + " fields waiting",
      s.rows_total > 0 && !s.rows_left,
    ],
  ] as const;
  return (
    <>
      <Title>{b.name}</Title>
      <div className="split">
        <Back />
        <Live status={status} />
      </div>
      <div className="split heading">
        <div>
          <div className="kicker">
            {b.census_year} · ED {b.enumeration_district} · Batch #{b.id}
          </div>
          <h1>{b.name}</h1>
          <p>
            {b.county}, {b.state}
            {b.source_reference && " · " + b.source_reference}
          </p>
        </div>
        <div className="line">
          {first && (
            <a className="button secondary" href={url + "/pages/" + first.id + "/layout"}>
              Edit rows &amp; fields
            </a>
          )}
          <a className="button secondary" href={url + "/models"}>
            <Columns2 />
            Compare model drafts
          </a>
          {s.review_run_id != null && <a className="button secondary" href={url + "/coverage"}>Check rows &amp; release</a>}
          <Post to={url + "/exports"}>
            <button className="secondary">
              <Download />
              Export draft
            </button>
          </Post>
          {s.rows_left > 0 && (
            <a className="button" href={"/review/rows/next?batch_id=" + b.id}>
              Review {s.rows_left} rows <ArrowRight />
            </a>
          )}
        </div>
      </div>
      <Alert>{error}</Alert>
      {s.worker_status && s.worker_status !== "online" && (
        <Alert>
          {s.worker_status === "offline" ? "No worker heartbeat detected." : "Worker heartbeat overdue."}{" "}
          Check the latest page progress before restarting. Older workers can still be processing.
        </Alert>
      )}
      {switched !== null && (
        <Alert ok>
          Review switched to run #{s.review_run_id}. {switched} reviewed field
          {switched === 1 ? "" : "s"} stayed on the previous run.
        </Alert>
      )}
      {next != null && (
        <section className="panel">
          <h2>New extraction ready</h2>
          <p>Review stays on run #{s.review_run_id} until someone switches.</p>
          {next === snap.newer_run_id ? (
            <details>
              <summary>{"Switch review to run #" + next}</summary>
              <Post to={url + "/review-run"}>
                <Hidden values={{ run_id: next }} />
                <Alert>
                  {left_behind +
                    " reviewed field" +
                    (left_behind === 1 ? "" : "s") +
                    " stay on run " +
                    s.review_run_id +
                    " and won't carry over."}
                </Alert>
                <button>Yes, switch review to run #{next}</button>
              </Post>
            </details>
          ) : (
            <a href={url}>Reload to switch to run #{next}</a>
          )}
        </section>
      )}
      <ol className="steps">
        {steps.map(([name, detail, done], i) => (
          <li key={name}>
            <span className={done ? "complete" : ""}>{done ? <Check /> : i + 1}</span>
            <div>
              {name}
              <small>{detail}</small>
            </div>
          </li>
        ))}
      </ol>
      <Manifest
        {...props}
        ready={ready}
        reason={reason}
        onReadiness={setReadiness}
        admin={user.role === "admin"}
      />
      <Extraction
        options={props}
        url={url}
        ready={ready}
        source={s.review_run_id}
        pinned={!!b.review_run_id}
        live={s.run_cards}
      />
      <section className="panel">
        <div className="split">
          <h2>Human review</h2>
          <strong>
            {s.rows_done}/{s.rows_total} rows done · {s.rows_left} left · {s.deferred} deferred
          </strong>
        </div>
        <Progress done={s.rows_done} total={s.rows_total} />
        <p>
          Reviewing now ·{" "}
          {s.reserved.map((r) => r.by + " (page " + r.page + ", line " + r.line + ")").join(", ") ||
            "Nobody"}
        </p>
        <form method="get" action={url + "/open-row"} className="line open-row">
          <label>
            Physical page
            <input name="page" type="number" min="1" required />
          </label>
          <label>
            Line
            <input
              name="line"
              type="number"
              min="1"
              max={b.census_year === 1950 ? 30 : 100}
              required
            />
          </label>
          <button className="secondary">Open row</button>
        </form>
        <small>Reopening and saving a finished row adds a decision under your name.</small>
      </section>
      {props.delete_token && (
        <Post
          to={url + "/delete"}
          confirm={`Permanently delete "${b.name}", its uploaded scans and extraction drafts? This cannot be undone.`}
        >
          <Hidden values={{ created_at: props.delete_token }} />
          <button className="secondary danger">Delete draft batch</button>
        </Post>
      )}
    </>
  );
}
