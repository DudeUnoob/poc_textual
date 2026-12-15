import { Hidden, Token } from "./ui";
import type { Refusal } from "../lib/review";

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
  return (
    <section className="panel busy">
      <div className="kicker">
        Page {s.page.page_number} · Line {s.line_number} · Not saved
      </div>
      <h1>
        {conflict
          ? "This row changed after you opened it."
          : moved
            ? "Review moved to run #" + s.result.to_run_id + "."
            : s.result.holder_email + " is reviewing this row."}
      </h1>
      <p>
        {conflict
          ? "Compare both readings before you choose. Nothing has been overwritten."
          : moved
            ? "Your values are listed below so you can enter them on the new run."
            : "Your values are still here. Retry when the other reviewer finishes or the reservation expires."}
      </p>
      {submission.rationale && <p>Decision note · {submission.rationale}</p>}
      {(conflict || moved) && (
        <div className="scroll">
          <table>
            <thead>
              <tr>
                <th>Field</th>
                <th>Your value</th>
                {conflict && (
                  <>
                    <th>Their value</th>
                    <th>Saved by</th>
                  </>
                )}
              </tr>
            </thead>
            <tbody>
              {fields.map((f) => {
                const other = conflict ? s.conflicts[f.candidate_id] : undefined;
                return (
                  <tr key={f.candidate_id} className={other ? "different" : ""}>
                    <td>{f.field_name}</td>
                    <td>{f.resolution === "value" ? f.value || "(blank)" : f.resolution}</td>
                    {conflict && (
                      <>
                        <td>
                          {other
                            ? ["unreadable", "deferred"].includes(other.theirs_action)
                              ? other.theirs_action
                              : (other.theirs_value ?? "—")
                            : "Unchanged"}
                        </td>
                        <td>
                          {other?.theirs_by &&
                            other.theirs_by +
                              " · " +
                              other.theirs_at.slice(0, 16).replace("T", " ") +
                              " UTC"}
                        </td>
                      </>
                    )}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {conflict ? (
        <div className="two">
          {["keep_mine", "keep_theirs"].map((choice) => (
            <form key={choice} method="post" action={action} data-review-form="">
              <Token />
              <Hidden values={{ ...info, conflict_choice: choice }} />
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
                <>
                  <button>Keep mine</button>
                  <p>Save my values and keep both versions in history.</p>
                </>
              ) : (
                <>
                  <button className="secondary">Keep theirs</button>
                  <p>Discard my changes to this row.</p>
                </>
              )}
            </form>
          ))}
        </div>
      ) : moved ? (
        <div className="line">
          <a className="button" href={next}>
            Review the next row on run #{s.result.to_run_id}
          </a>
          <a href={"/batches/" + s.batch.id}>Back to {s.batch.name}</a>
        </div>
      ) : (
        <form method="post" action={action}>
          <Token />
          <Hidden values={info} />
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
                  {f.resolution !== "value" && " · " + f.resolution}
                  <input name={"value_" + id} defaultValue={f.value} autoComplete="off" />
                </label>
              );
            })}
          </div>
          <div className="line">
            <button>Retry save</button>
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
