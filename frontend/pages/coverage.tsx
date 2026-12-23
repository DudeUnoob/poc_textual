import { useState } from "react";
import { Check as Tick, TriangleAlert } from "lucide-react";
import { Alert, Crumbs, Hidden, Post, Title, ranges, useSession } from "../components/ui";
import { Plate } from "../components/plate";
import type { Batch } from "../lib/types";
export { getServerSideProps } from "../lib/server";

type PageCheck = {
  page_id: number;
  number: number;
  scope: string;
  check_id: number;
  basis: string;
  expected: number[];
  observed: number[];
  excluded: number[];
  missing_lines: number[];
  extra_lines: number[];
  partial: number[];
  approved: boolean;
  pending: number;
  reason: string;
  issues: string[];
  fields: string[];
  missing_count: number;
  comparison?: { only_first: number[]; only_second: number[]; disagreements: number[] };
  unmatched: number;
  proposals: {
    id: number;
    line: number;
    field: string;
    value: string | null;
    current: string | null;
    status: string;
    token: string;
    tag: string;
  }[];
};
type Report = {
  run_id: number | null;
  pages: PageCheck[];
  blockers: string[];
  signature: string;
  editable: boolean;
  /** Columns reviewers added, and on how many of the lines they were filled in. */
  added: { field: string; filled: number; lines: number }[];
};

/** One square per printed line, so a skipped person is a hole you can see. */
function LineMap({ p, url }: { p: PageCheck; url: string }) {
  const lines = [...new Set([...p.expected, ...p.observed, ...p.excluded])].sort((a, b) => a - b);
  const state = (n: number) =>
    p.excluded.includes(n)
      ? ["excluded", "left out"]
      : p.missing_lines.includes(n)
        ? ["missing", "not returned by the reader"]
        : p.extra_lines.includes(n)
          ? ["missing", "not expected on this page"]
          : p.partial.includes(n)
            ? ["partial", "some cells not returned"]
            : ["", "returned"];
  return (
    <ol className="line-map" aria-label={"Lines on page " + p.number}>
      {lines.map((n) => {
        const [kind, words] = state(n);
        return (
          <li key={n} className={kind} title={"Line " + n + ": " + words}>
            {p.observed.includes(n) ? (
              <a href={url + "/rows/" + p.number + "/" + n}>{n}</a>
            ) : (
              <span>{n}</span>
            )}
          </li>
        );
      })}
    </ol>
  );
}

function Check({ p, url, report }: { p: PageCheck; url: string; report: Report }) {
  const [lines, setLines] = useState(ranges(p.expected));
  const [excluded, setExcluded] = useState(ranges(p.excluded));
  const [open, setOpen] = useState(false);
  const scan = url + "/pages/" + p.page_id + "/image";
  const facts = [
    p.missing_lines.length && "Missing lines · " + ranges(p.missing_lines),
    p.partial.length && "Incomplete lines · " + ranges(p.partial),
    p.extra_lines.length && "Unexpected lines · " + ranges(p.extra_lines),
    p.comparison?.only_first.length &&
      "The second model skipped lines " + ranges(p.comparison.only_first),
    p.comparison?.only_second.length &&
      "Only the second model returned lines " + ranges(p.comparison.only_second),
    p.comparison?.disagreements.length &&
      "The models differ on lines " + ranges(p.comparison.disagreements),
    p.unmatched &&
      p.unmatched +
        " template entries match no column here. They stay in the template export only.",
  ].filter((fact): fact is string => !!fact);
  return (
    <li id={"page-" + p.page_id} className="page-check">
      <span className={"step-mark " + (p.approved ? "done" : "look")} aria-hidden="true">
        {p.approved ? <Tick /> : <TriangleAlert />}
      </span>
      <div className="split">
        <h2>Page {p.number}</h2>
        <span className={"badge " + (p.approved ? "done" : "look")}>
          {p.approved ? "Line numbers checked" : "Needs a scan check"}
        </span>
      </div>
      <LineMap p={p} url={url} />
      {facts.length > 0 && (
        <ul className="look-list">
          {facts.map((fact) => (
            <li key={fact}>{fact}</li>
          ))}
        </ul>
      )}
      {p.excluded.length > 0 && (
        <p>{"Left out: " + ranges(p.excluded) + (p.reason ? ". " + p.reason : "")}</p>
      )}
      {p.pending > 0 && p.observed.length > 0 && (
        <p>
          {p.pending} {p.pending === 1 ? "cell is" : "cells are"} not reviewed yet.{" "}
          <a href={url + "/open-row?page=" + p.number + "&line=" + p.observed[0]}>
            Open the first row
          </a>
        </p>
      )}
      <details className="fold" onToggle={(e) => setOpen(e.currentTarget.open)}>
        <summary>Check against scan</summary>
        <div className="scan-check">
          <a href={scan} target="_blank" rel="noreferrer">
            {open && <img src={scan} alt={"Original page " + p.number} />}
            <span className="sr">Original scan</span>
          </a>
          <Post to={url + "/coverage/" + p.page_id} className="stack">
            <Hidden values={{ run_id: report.run_id, scope: p.scope, check_id: p.check_id }} />
            <label>
              Printed lines on this page
              <input
                name="lines"
                required
                value={lines}
                onChange={(e) => setLines(e.target.value)}
                placeholder="1-42 or 51-100"
              />
            </label>
            <label>
              Unused lines to leave out
              <input
                name="excluded"
                value={excluded}
                onChange={(e) => setExcluded(e.target.value)}
                placeholder="29-30"
              />
            </label>
            <label>
              Why, if you changed anything
              <input
                name="reason"
                maxLength={500}
                defaultValue={p.reason}
                required={!!excluded.trim() || lines !== ranges(p.expected) || !!p.reason}
              />
            </label>
            <p>
              Leave out only lines nobody wrote on. Vacant dwellings count as used. Cells the reader
              missed go back into the review queue.
            </p>
            <label className="check">
              <input name="checked" type="checkbox" value="true" required />I compared the lines
              with this scan.
            </label>
            <button disabled={!report.editable}>Save this check</button>
            <small title={p.fields.join(", ")}>
              {p.basis} · {p.fields.length} columns
            </small>
          </Post>
        </div>
      </details>
      {p.issues.length > 0 && <small>{"Before release: " + p.issues.join(" ")}</small>}
      {p.proposals.length > 0 && (
        <details className="fold">
          <summary>{"Compare saved form corrections (" + p.proposals.length + ")"}</summary>
          <ul className="proposals">
            {p.proposals.map((entry) => {
              const resolved = ["confirmed", "corrected", "unreadable", "auto_accepted"].includes(
                entry.status,
              );
              return (
                <li key={entry.id}>
                  <p>
                    <strong>
                      Line {entry.line}, {entry.field}
                    </strong>
                    <small>{entry.tag}</small>
                  </p>
                  <p>
                    Template:{" "}
                    <span className="value">
                      {entry.value === null ? "unreadable" : entry.value || "blank"}
                    </span>
                    . Review:{" "}
                    <span className="value">
                      {resolved
                        ? entry.status === "unreadable"
                          ? "unreadable"
                          : entry.current || "blank"
                        : "not reviewed"}
                    </span>
                  </p>
                  <Post to={url + "/coverage/" + p.page_id + "/reading"} className="line">
                    <Hidden values={{ token: entry.token }} />
                    <button
                      className="secondary"
                      disabled={!report.editable}
                      name="choice"
                      value="use"
                    >
                      Use the template reading
                    </button>
                    {resolved && (
                      <button
                        className="secondary"
                        disabled={!report.editable}
                        name="choice"
                        value="keep"
                      >
                        Keep the reviewed value
                      </button>
                    )}
                    <a href={url + "/open-row?page=" + p.number + "&line=" + entry.line}>
                      Review this row
                    </a>
                  </Post>
                </li>
              );
            })}
          </ul>
        </details>
      )}
    </li>
  );
}

export default function Coverage({ batch, report }: { batch: Batch; report: Report }) {
  const { user } = useSession();
  const url = "/batches/" + batch.id;
  const [onlyOpen, filter] = useState(false);
  const clear = !report.blockers.length;
  const checked = report.pages.filter((p) => p.approved).length;
  const shown = report.pages.filter((p) => !onlyOpen || p.issues.length);
  const partly = report.added.filter((a) => a.filled < a.lines);
  return (
    <>
      <Title>Check rows and release</Title>
      <Crumbs batch={batch} />
      <div className="head">
        <div>
          <h1>Check rows and release</h1>
          <p>
            Each square is a printed line. An empty review queue can’t tell you that someone was
            skipped, but a gap here can.
          </p>
        </div>
      </div>
      {clear ? (
        <Alert ok>
          {user.role === "admin"
            ? "Checks passed. You can approve the release."
            : "Checks passed. Ask an administrator to approve this release."}
        </Alert>
      ) : (
        <Alert>{report.blockers.join(" ")}</Alert>
      )}
      {partly.length > 0 && (
        <p className="partly">
          {partly
            .map((a) => a.field + " is filled in on " + a.filled + " of " + a.lines)
            .join(", ")}{" "}
          lines. Reviewers added it, so the reader never looked for it. The other lines export empty
          and the status file marks them <code>not_checked</code>.
        </p>
      )}
      <div className="split release">
        <label className="check">
          <input type="checkbox" checked={onlyOpen} onChange={(e) => filter(e.target.checked)} />
          Only pages that need attention
          <small>
            {checked} of {report.pages.length} checked
          </small>
        </label>
        <div className="line">
          <Post to={url + "/exports"}>
            <button className="secondary">Export draft</button>
          </Post>
          {report.pages.some((p) => p.pending > 0) && (
            <a className="button" href={"/review/rows/next?batch_id=" + batch.id}>
              Review pending cells
            </a>
          )}
          {clear && user.role === "admin" && (
            <Post
              to={url + "/exports"}
              confirm={{
                title: "Approve this release?",
                body: "Check that your research protocol has been met. The approval is recorded under your name.",
                action: "Approve and export",
                safe: true,
              }}
            >
              <Hidden values={{ mode: "approved", signature: report.signature }} />
              <button>Approve and export</button>
            </Post>
          )}
        </div>
      </div>
      {shown.length ? (
        <ol className="page-checks">
          {shown.map((p) => (
            <Check key={p.page_id} p={p} url={url} report={report} />
          ))}
        </ol>
      ) : (
        <section className="blank">
          <Plate scene={report.pages.length ? "done" : "empty"} />
          <h2>{report.pages.length ? "Every page is checked." : "Nothing has been read yet."}</h2>
        </section>
      )}
    </>
  );
}
