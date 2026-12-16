import { useState } from "react";
import { Title, Post, Hidden, Alert, useSession } from "../components/ui";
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
};

function ranges(lines: number[]) {
  const result: string[] = [];
  for (let i = 0; i < lines.length; i++) {
    const first = lines[i];
    while (lines[i + 1] === lines[i] + 1) i++;
    result.push(first === lines[i] ? String(first) : first + "-" + lines[i]);
  }
  return result.join(", ");
}

function Check({ p, url, report }: { p: PageCheck; url: string; report: Report }) {
  const [open, setOpen] = useState(false);
  const [lines, setLines] = useState(ranges(p.expected));
  const [excluded, setExcluded] = useState(ranges(p.excluded));
  const scan = url + "/pages/" + p.page_id + "/image";
  return (
    <section id={"page-" + p.page_id} className="panel">
      <div className="split">
        <h2>Page {p.number}</h2>
        <span>
          {p.approved ? "Line numbers checked" : "Needs a scan check"} · {p.pending} fields pending
        </span>
      </div>
      <p>Returned lines · {ranges(p.observed) || "None"}</p>
      {p.comparison && (
        <div>
          {p.comparison.only_first.length > 0 && (
            <p>Missing from the second reading · {ranges(p.comparison.only_first)}</p>
          )}
          {p.comparison.only_second.length > 0 && (
            <p>Missing from the first reading · {ranges(p.comparison.only_second)}</p>
          )}
          {p.comparison.disagreements.length > 0 && (
            <p>Readings differ on lines · {ranges(p.comparison.disagreements)}</p>
          )}
        </div>
      )}
      {p.missing_lines.length > 0 && <Alert>Missing lines · {ranges(p.missing_lines)}</Alert>}
      {p.partial.length > 0 && <Alert>Incomplete lines · {ranges(p.partial)}</Alert>}
      {p.extra_lines.length > 0 && <Alert>Unexpected lines · {ranges(p.extra_lines)}</Alert>}
      {p.excluded.length > 0 && (
        <p>
          Excluded · {ranges(p.excluded)} · {p.reason}
        </p>
      )}
      <div className="line">
        <button
          type="button"
          className="secondary"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          {open ? "Close scan" : "Check against scan"}
        </button>
        <a href={scan} target="_blank" rel="noreferrer">
          Original scan
        </a>
        {p.pending > 0 && p.observed.length > 0 && (
          <a href={url + "/open-row?page=" + p.number + "&line=" + p.observed[0]}>Open first row</a>
        )}
      </div>
      {open && (
        <>
          <img
            src={scan}
            style={{ width: "100%", marginTop: "1rem" }}
            alt={"Original page " + p.number}
          />
          <p>
            {p.basis} · {p.fields.join(", ")}
          </p>
          <Post to={url + "/coverage/" + p.page_id}>
            <Hidden
              values={{
                run_id: report.run_id,
                scope: p.scope,
                check_id: p.check_id,
              }}
            />
            <div className="line">
              <label>
                All printed positions
                <input
                  name="lines"
                  required
                  value={lines}
                  onChange={(e) => setLines(e.target.value)}
                  placeholder="1-42 or 51-100"
                />
              </label>
              <label>
                Unused positions to exclude
                <input
                  name="excluded"
                  value={excluded}
                  onChange={(e) => setExcluded(e.target.value)}
                  placeholder="Example 29-30"
                />
              </label>
              <label>
                Reason for changes or exclusions
                <input
                  name="reason"
                  maxLength={500}
                  defaultValue={p.reason}
                  required={!!excluded.trim() || lines !== ranges(p.expected) || !!p.reason}
                />
              </label>
            </div>
            <p>
              Missing fields will go to human review. Keep occupied and vacant dwellings. Exclude
              only unused positions with no returned record.
            </p>
            <label className="line">
              <input name="checked" type="checkbox" value="true" required />I checked the positions
              and any differences against this scan.
            </label>
            <button disabled={!report.editable}>Save check and queue missing fields</button>
          </Post>
        </>
      )}
      {p.issues.map((i) => (
        <p key={i}>{i}</p>
      ))}
      {p.unmatched > 0 && (
        <Alert>
          {p.unmatched} form entries have no unique census field. They stay in the form export only.
        </Alert>
      )}
      {p.proposals.length > 0 && (
        <details>
          <summary>Compare saved form corrections ({p.proposals.length})</summary>
          {p.proposals.map((entry) => {
            const resolved = ["confirmed", "corrected", "unreadable", "auto_accepted"].includes(
              entry.status,
            );
            return (
              <div key={entry.id}>
                <p>
                  <strong>
                    Line {entry.line} · {entry.field}
                  </strong>{" "}
                  · Form reads {entry.value === null ? "unreadable" : entry.value || "blank"} ·
                  Census{" "}
                  {resolved
                    ? entry.status === "unreadable"
                      ? "unreadable"
                      : entry.current || "blank"
                    : "awaiting review"}
                </p>
                <small>{entry.tag}</small>
                <Post to={url + "/coverage/" + p.page_id + "/reading"} className="line">
                  <Hidden values={{ token: entry.token }} />
                  <button disabled={!report.editable} name="choice" value="use">
                    Use form reading in census
                  </button>
                  {resolved && (
                    <button
                      className="secondary"
                      disabled={!report.editable}
                      name="choice"
                      value="keep"
                    >
                      Keep census reading
                    </button>
                  )}
                  <a href={url + "/open-row?page=" + p.number + "&line=" + entry.line}>
                    Review this row
                  </a>
                </Post>
              </div>
            );
          })}
        </details>
      )}
    </section>
  );
}

export default function Coverage({ batch, report }: { batch: Batch; report: Report }) {
  const { user } = useSession();
  const url = "/batches/" + batch.id;
  const [onlyOpen, filter] = useState(false);
  return (
    <>
      <Title>Check rows and release</Title>
      <a className="back" href={url}>
        Return to {batch.name}
      </a>
      <div className="heading">
        <div className="kicker">
          Run #{report.run_id ?? "—"} · {report.pages.filter((p) => p.approved).length} of{" "}
          {report.pages.length} scans checked
        </div>
        <h1>Check rows and release</h1>
        <p>
          Compare each scan with the returned lines. A clear review queue alone cannot tell you
          whether a person was skipped.
        </p>
      </div>
      <section className="panel">
        {report.blockers.length ? (
          <Alert>{report.blockers.join(" ")}</Alert>
        ) : (
          <Alert ok>
            {user.role === "admin"
              ? "Checks passed. Confirm the release below."
              : "Checks passed. Ask an administrator to approve this release."}
          </Alert>
        )}
        <div className="line">
          <Post to={url + "/exports"}>
            <button className="secondary">Export draft</button>
          </Post>
          {report.pages.some((p) => p.pending > 0) && (
            <a className="button" href={"/review/rows/next?batch_id=" + batch.id}>
              Review pending fields
            </a>
          )}
          {!report.blockers.length && user.role === "admin" && (
            <Post
              to={url + "/exports"}
              confirm="Approve this snapshot for release? Check that your research protocol has been met."
            >
              <Hidden values={{ mode: "approved", signature: report.signature }} />
              <button>Approve and export</button>
            </Post>
          )}
        </div>
      </section>
      <label className="line">
        <input type="checkbox" checked={onlyOpen} onChange={(e) => filter(e.target.checked)} /> Only
        show pages that need attention
      </label>
      {report.pages
        .filter((p) => !onlyOpen || p.issues.length)
        .map((p) => (
          <Check key={p.page_id} p={p} url={url} report={report} />
        ))}
    </>
  );
}
