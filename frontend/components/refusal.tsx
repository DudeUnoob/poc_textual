import { Hidden, Token } from "./ui";
import { Plate } from "./plate";
import { said, when } from "../lib/cells";
import type { Refusal } from "../lib/review";

const marks: Record<string, string> = {
  blank: "blank on the scan",
  unreadable: "can’t read it",
  deferred: "come back later",
};

/** A save that was turned away. What was typed is always on screen. */
export function Refused({ screen: s }: { screen: Refusal }) {
  const { submission, fields, tab_id, action, row_url } = s;
  const conflict = s.mode === "conflict",
    moved = !conflict && s.kind === "moved";
  const next = "/review/rows/next?batch_id=" + s.batch.id;
  const info = {
    tab_id,
    lease_token: submission.token,
    submission_id: submission.submission_id,
    rationale: submission.rationale,
  };
  const added = submission.added?.map((a) => (
    <Hidden
      key={a.column}
      values={{ added_field: a.column, added_resolution: a.resolution, added_value: a.value }}
    />
  ));
  const listed = [
    ...fields,
    ...(submission.added ?? []).map((a) => ({
      candidate_id: 0,
      field_name: a.column,
      resolution: a.resolution,
      value: a.value ?? "",
    })),
  ].sort((a, b) => s.order.indexOf(a.field_name) - s.order.indexOf(b.field_name));
  const typed = (f: { resolution: string; value: string }) =>
    f.resolution === "value" ? said(f.value) : marks[f.resolution];
  return (
    <section className="refused">
      <Plate scene={conflict || moved ? "lost" : "held"} />
      <h1>
        {conflict
          ? "This row changed after you opened it."
          : moved
            ? "Review moved to run #" + s.result.to_run_id + "."
            : s.result.holder_email + " is reviewing this row."}
      </h1>
      <p>
        Page {s.page.page_number}, line {s.line_number} is not saved yet.{" "}
        {conflict
          ? "Compare the two versions and pick one. Nothing has been overwritten."
          : moved
            ? "Your values are below, so you can enter them on the new run."
            : "Your values are still here. Try again when they finish, or in about two minutes."}
      </p>
      {submission.rationale && <p>Your note: {submission.rationale}</p>}
      {(conflict || moved) && (
        <div className="scroll">
          <table>
            <thead>
              <tr>
                <th>Column</th>
                <th>Yours</th>
                {conflict && <th>Theirs</th>}
              </tr>
            </thead>
            <tbody>
              {listed.map((f) => {
                const other = conflict ? s.conflicts[f.candidate_id] : undefined;
                const theirs = other
                  ? (marks[other.theirs_action] ?? said(other.theirs_value))
                  : f.candidate_id
                    ? typed(f)
                    : "not filled in";
                const differs = conflict && theirs !== typed(f);
                return (
                  <tr key={f.field_name} className={differs ? "different" : ""}>
                    <th scope="row">{f.field_name}</th>
                    <td className="value">{typed(f)}</td>
                    {conflict && (
                      <td className="value">
                        {differs ? theirs : <em>same</em>}
                        {differs && other?.theirs_by && (
                          <small>{other.theirs_by + " · " + when(other.theirs_at)}</small>
                        )}
                      </td>
                    )}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {conflict ? (
        <div className="line">
          {["keep_mine", "keep_theirs"].map((choice) => (
            <form key={choice} method="post" action={action} data-review-form="">
              <Token />
              <Hidden values={{ ...info, conflict_choice: choice }} />
              {added}
              {fields.map((f) => {
                const id = f.candidate_id;
                return (
                  <Hidden
                    key={id}
                    values={{
                      candidate_id: id,
                      ["version_" + id]: s.conflicts[id]?.current_version ?? f.version,
                      ["resolution_" + id]: f.resolution,
                      ["value_" + id]: f.value,
                    }}
                  />
                );
              })}
              {choice === "keep_mine" ? (
                <button>Keep mine</button>
              ) : (
                <button className="secondary">Keep theirs</button>
              )}
            </form>
          ))}
          <small>Both versions stay in the history either way.</small>
        </div>
      ) : moved ? (
        <div className="line">
          <a className="button" href={next}>
            Review the next row on run #{s.result.to_run_id}
          </a>
          <a href={"/batches/" + s.batch.id}>Back to {s.batch.name}</a>
        </div>
      ) : (
        <form method="post" action={action} className="stack">
          <Token />
          <Hidden values={info} />
          {added}
          <div className="grid">
            {fields.map((f) => {
              const id = f.candidate_id;
              return (
                <label key={id}>
                  <Hidden
                    values={{
                      candidate_id: id,
                      ["version_" + id]: f.version,
                      ["resolution_" + id]: f.resolution,
                    }}
                  />
                  {f.field_name}
                  {f.resolution !== "value" && " · " + marks[f.resolution]}
                  <input name={"value_" + id} defaultValue={f.value} autoComplete="off" />
                </label>
              );
            })}
          </div>
          <div className="line">
            <button>Retry</button>
            <a
              className="button secondary"
              href={next + "&skip_page_id=" + s.page.id + "&skip_line=" + s.line_number}
            >
              Go to next row
            </a>
            <a href={row_url + "?view=1"}>View read-only</a>
          </div>
        </form>
      )}
    </section>
  );
}
