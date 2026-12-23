import { useState, type ReactNode } from "react";
import { ArrowRight, Check, Download } from "lucide-react";
import {
  Alert,
  Back,
  Hidden,
  Live,
  Post,
  Progress,
  Title,
  useSession,
  useStream,
} from "../components/ui";
import { Manifest, type ManifestProps, type Readiness } from "../components/manifest";
import { Extraction, readingState, type ExtractionProps } from "../components/extraction";
import { ColumnNames, Headings } from "../components/columns";
import { kindOf, placeOf, type Activity, type Known, type Snapshot } from "../lib/types";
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
    /** What the next reading asks for. Empty when nobody has said yet. */
    columns: string[];
    /** The batch names its own columns instead of using a known form. */
    own_columns: boolean;
    known_columns: Known[];
    error?: string;
  };

/** Each person once: "ana@example.edu (page 1, lines 3, 8; page 2, line 1)". */
function whoIsWhere(reserved: Activity[]) {
  const people = new Map<string, Map<number, number[]>>();
  for (const { by, page, line } of reserved) {
    const pages = people.get(by) ?? new Map<number, number[]>();
    pages.set(page, [...(pages.get(page) ?? []), line]);
    people.set(by, pages);
  }
  return [...people]
    .map(([by, pages]) => {
      const rows = [...pages].map(
        ([page, lines]) => `page ${page}, line${lines.length > 1 ? "s" : ""} ${lines.join(", ")}`,
      );
      return `${by} (${rows.join("; ")})`;
    })
    .join(", ");
}

function Step({
  name,
  status,
  done,
  now,
  children,
}: {
  name: string;
  status: ReactNode;
  done: boolean;
  now: boolean;
  children: ReactNode;
}) {
  // A step the reviewer is working in stays open when it becomes done.
  const [openedHere] = useState(now);
  return (
    <li className={done ? "done" : now ? "now" : ""}>
      <details open={now || openedHere}>
        <summary>
          <span className="step-mark">{done && <Check aria-label="Done" />}</span>
          <h2>{name}</h2>
          <small>{status}</small>
        </summary>
        <div className="step-body">{children}</div>
      </details>
    </li>
  );
}

export default function BatchPage(props: Props) {
  const { batch: b, snap, since, stream_runs, switched, left_behind, error } = props;
  const url = "/batches/" + b.id,
    { user } = useSession();
  // Confirming pages saves in place, so readiness follows each save's answer, not the first render.
  const [{ ready, reason }, setReadiness] = useState<Readiness>({
    ready: props.ready,
    reason: props.reason,
  });
  const retained = props.pages.filter((p) => !p.import_error);
  const [confirmed, setConfirmed] = useState(retained.filter((p) => p.metadata_confirmed).length);
  const { data: s, status } = useStream(
    url + "/stream?since=" + encodeURIComponent(since) + "&runs=" + stream_runs,
    snap,
  );
  const next = s.newer_run_id;
  const reading = readingState(props, s.run_cards);
  const template = retained.find((p) => p.kind === "census") ?? retained[0];
  const reviewed = s.rows_total > 0 && !s.rows_left;
  const { columns, own_columns, known_columns } = props;
  const now = !ready
    ? "pages"
    : s.rows_left
      ? "review"
      : reviewed
        ? "release"
        : columns.length
          ? "reading"
          : "columns";
  const naming = (
    <Post to={url + "/columns"}>
      <ColumnNames known={known_columns} start={own_columns ? columns : []}>
        <button>Use these columns</button>
      </ColumnNames>
    </Post>
  );
  return (
    <div className="narrow">
      <Title>{b.name}</Title>
      <div className="split">
        <Back />
        <Live status={status} />
      </div>
      <div className="head">
        <div>
          <h1>{b.name}</h1>
          <p>
            {[kindOf(b), placeOf(b), b.source_reference, "Batch #" + b.id]
              .filter(Boolean)
              .join(" · ")}
          </p>
        </div>
      </div>
      <Alert>{error}</Alert>
      {s.worker_status && s.worker_status !== "online" && reading.active && (
        <Alert>
          {s.worker_status === "offline"
            ? "The reader is not running."
            : "The reader has gone quiet."}{" "}
          Look at the last page below before you restart it. An older one may still be working.
        </Alert>
      )}
      {switched !== null && (
        <Alert ok>
          Review switched to run #{s.review_run_id}. {switched} reviewed field
          {switched === 1 ? "" : "s"} stayed on the previous run.
        </Alert>
      )}
      <ol className="steps">
        <Step
          name="Pages"
          done={ready}
          now={now === "pages"}
          status={
            confirmed +
            " of " +
            retained.length +
            " confirmed" +
            (!ready && reason ? " · " + reason : "")
          }
        >
          <Manifest
            {...props}
            ready={ready}
            onConfirmed={setConfirmed}
            onReadiness={setReadiness}
            admin={user.role === "admin"}
          />
        </Step>
        <Step
          name="Columns"
          done={columns.length > 0}
          now={now === "columns"}
          status={
            columns.length
              ? columns.length + (own_columns ? " named" : " from the printed form")
              : "Say what to read"
          }
        >
          {own_columns || !columns.length ? (
            <>
              <p>
                These become the columns of the spreadsheet, in this order.
                {reading.done && " Readings already made keep the columns they had."}
              </p>
              {naming}
            </>
          ) : (
            <>
              <Headings columns={columns} />
              <details className="fold">
                <summary>Read other columns instead</summary>
                {naming}
              </details>
            </>
          )}
        </Step>
        <Step
          name="Reading"
          done={reading.done}
          now={now === "reading" || reading.active || reading.failed}
          status={
            reading.active || reading.done || (ready && columns.length)
              ? reading.status
              : ready
                ? "After the columns are named"
                : "After the pages are confirmed"
          }
        >
          <Extraction
            options={props}
            url={url}
            ready={ready && columns.length > 0}
            source={s.review_run_id}
            pinned={!!b.review_run_id}
            live={s.run_cards}
            template={template && url + "/pages/" + template.id + "/layout"}
          />
        </Step>
        <Step
          name="Review"
          done={reviewed}
          now={now === "review" || next != null}
          status={
            s.rows_total
              ? s.rows_done +
                " of " +
                s.rows_total +
                " rows done" +
                (s.deferred ? " · " + s.deferred + " to come back to" : "")
              : "After the first page is read"
          }
        >
          {s.rows_total > 0 ? (
            <>
              <Progress done={s.rows_done} total={s.rows_total} />
              <div className="split">
                <p>
                  {s.reserved.length
                    ? "Reviewing now: " + whoIsWhere(s.reserved)
                    : s.rows_left
                      ? "Nobody is reviewing right now."
                      : "Every row has been checked."}
                </p>
                {s.rows_left > 0 && (
                  <a className="button" href={"/review/rows/next?batch_id=" + b.id}>
                    {"Review " + s.rows_left + (s.rows_left === 1 ? " row" : " rows")}{" "}
                    <ArrowRight />
                  </a>
                )}
              </div>
              <form method="get" action={url + "/open-row"} className="line open-row">
                <span>Go to</span>
                <label>
                  page
                  <input name="page" type="number" min="1" required />
                </label>
                <label>
                  line
                  <input name="line" type="number" min="1" max={b.max_line} required />
                </label>
                <button className="secondary">Open row</button>
              </form>
            </>
          ) : (
            <p>Rows show up here page by page as they are read.</p>
          )}
          {next != null && (
            <div className="new-run">
              <h3>A newer reading is ready</h3>
              <p>{"Review stays on run #" + s.review_run_id + " until someone switches."}</p>
              {next === snap.newer_run_id ? (
                <details className="fold">
                  <summary>{"Switch review to run #" + next}</summary>
                  <Post to={url + "/review-run"} className="stack">
                    <Hidden values={{ run_id: next }} />
                    <p>
                      {left_behind +
                        " reviewed field" +
                        (left_behind === 1 ? "" : "s") +
                        " stay on run " +
                        s.review_run_id +
                        " and won't carry over."}
                    </p>
                    <div>
                      <button>Yes, switch review to run #{next}</button>
                    </div>
                  </Post>
                </details>
              ) : (
                <a href={url}>Reload to switch to run #{next}</a>
              )}
            </div>
          )}
        </Step>
        <Step
          name="Release"
          done={false}
          now={now === "release"}
          status={reviewed ? "Ready to check" : "After every row is reviewed"}
        >
          <p>
            Check that no line is missing, then approve the spreadsheet. A draft can be exported at
            any time.
          </p>
          <div className="line">
            {s.review_run_id != null && (
              <a className={"button" + (reviewed ? "" : " secondary")} href={url + "/coverage"}>
                Check rows &amp; release
              </a>
            )}
            <Post to={url + "/exports"}>
              <button className="secondary">
                <Download />
                Export draft
              </button>
            </Post>
            <a href={url + "/models"}>Compare model drafts</a>
          </div>
        </Step>
      </ol>
      {props.delete_token && (
        <Post
          to={url + "/delete"}
          className="aside"
          confirm={`Permanently delete "${b.name}", its uploaded scans and extraction drafts? This cannot be undone.`}
        >
          <Hidden values={{ created_at: props.delete_token }} />
          <button className="plain danger">Delete draft batch</button>
        </Post>
      )}
    </div>
  );
}
