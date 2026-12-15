import { useEffect, useRef, type ReactNode } from "react";
import { ArrowRight, ScanLine } from "lucide-react";
import { Hidden, Alert, Token, useSession } from "./ui";
import { type Change, type Edit, type View, useLease } from "../lib/review";
function History({ items, expanded = false }: { items: Change[]; expanded?: boolean }) {
  const { user } = useSession();
  const finals = items.filter((h) => ["confirmed", "corrected", "unreadable"].includes(h.action));
  const latest = finals.at(-1),
    mine = finals.filter((h) => h.reviewer === user.email).at(-1);
  const changes = items.map((h, i) => (
    <small key={i}>
      {h.action} “{h.value ?? "—"}” by {h.reviewer} · {h.at.slice(0, 16).replace("T", " ")} UTC
    </small>
  ));
  return (
    <>
      {mine && latest && latest.reviewer !== user.email && latest.value !== mine.value && (
        <div className="changed">{"Changed by " + latest.reviewer}</div>
      )}
      {expanded
        ? items.length
          ? changes
          : "No decisions yet"
        : items.length > 0 && (
            <details>
              <summary>History ({items.length})</summary>
              {changes}
            </details>
          )}
    </>
  );
}
function Evidence({ batch, page, line, year }: { batch: number; page: number; line: number; year: number }) {
  const url = "/batches/" + batch + "/pages/" + page;
  if (year !== 1950)
    return (
      <div className="evidence">
        <div className="line">
          <ScanLine />
          {year} census page · Line {line}
        </div>
        <div className="scan">
          <img alt="Full census page" src={url + "/crop?line=" + line} />
        </div>
        <a href={url + "/image"} target="_blank" rel="noreferrer">
          Open original scan
        </a>
      </div>
    );
  return (
    <div className="evidence">
      <div className="line">
        <ScanLine />
        Complete census row · Line {line}
      </div>
      <div className="crop">
        <img alt={"Complete census row " + line} src={url + "/crop?line=" + line} />
      </div>
      <details>
        <summary>Open full page for more context</summary>
        <div className="scan">
          <img loading="lazy" src={url + "/image"} alt="Full census page" />
        </div>
      </details>
    </div>
  );
}
export function ReadOnly({ view: v }: { view: View }) {
  const { row: r, line_number: line } = v;
  return (
    <>
      <div className="split heading">
        <div>
          <div className="kicker">
            {"Page " + r.page_number + " · Line " + line + " · Read-only"}
          </div>
          <h1>Current row values</h1>
          <p>
            {r.holder_email
              ? r.holder_email + " is reviewing this row now."
              : "Nobody is reviewing this row right now."}
          </p>
        </div>
        <a
          className="button"
          href={"/batches/" + v.batch.id + "/rows/" + r.page_number + "/" + line}
        >
          Open to edit
        </a>
      </div>
      <Evidence batch={v.batch.id} year={v.batch.census_year} page={v.page_id} line={line} />
      <div className="panel scroll">
        <table>
          <thead>
            <tr>
              <th>Field</th>
              <th>Current value</th>
              <th>AI reading</th>
              <th>History</th>
            </tr>
          </thead>
          <tbody>
            {r.fields.map((f) => (
              <tr key={f.candidate_id}>
                <td>{f.field_name}</td>
                <td>
                  <b>{f.value ?? "—"}</b>
                </td>
                <td>{f.ai_value ?? "—"}</td>
                <td>
                  <History items={f.history} expanded />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
export function Editor({
  edit,
  children,
  left,
}: {
  edit: Edit;
  children: ReactNode;
  left: number;
}) {
  const { claim: c, histories, all_fields } = edit;
  const { run_id, page_id, line_number: line } = c.lease_key;
  const warning = useLease(c);
  const form = useRef<HTMLFormElement>(null);
  useEffect(() => {
    const values = form.current?.querySelectorAll<HTMLInputElement>("[data-review-value]");
    values?.[0]?.focus({ preventScroll: true });
    function onKey(e: KeyboardEvent) {
      if (e.key !== "Enter" || e.isComposing) return;
      if (e.ctrlKey || e.metaKey) {
        e.preventDefault();
        form.current?.requestSubmit();
        return;
      }
      if (!values || !(e.target instanceof HTMLInputElement)) return;
      const index = Array.from(values).indexOf(e.target);
      if (index < 0) return;
      e.preventDefault();
      const next =
        values[index + 1] ?? form.current?.querySelector<HTMLButtonElement>("button[type=submit]");
      next?.focus();
    }
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);
  return (
    <>
      <div className="split heading">
        <div>
          <div className="kicker">{"Page " + c.page_number + " · Line " + line}</div>
          <h1>{c.reopened ? "Reopen this finished row." : "Review census row"}</h1>
          <p>
            {left} rows left · {c.fields.length} field{c.fields.length === 1 ? "" : "s"} on this row
          </p>
        </div>
        {children}
      </div>
      {c.reopened && (
        <Alert ok>
          These are the current saved values. Saving adds a new decision under your name and keeps
          the history.
        </Alert>
      )}
      <form
        ref={form}
        className="row-review-form"
        method="post"
        action={"/review/rows/" + run_id + "/" + page_id + "/" + line}
      >
        <Token />
        <Hidden
          values={{ tab_id: c.tab_id, lease_token: c.token, submission_id: c.submission_id }}
        />
        <div className="sticky">
          <Alert>{warning}</Alert>
          <Evidence batch={edit.batch.id} year={edit.batch.census_year} page={page_id} line={line} />
          <div className="line save">
            <label>
              Decision note (optional)
              <input name="rationale" placeholder="One note applies to this row" />
            </label>
            <button type="submit" title="Ctrl or Cmd + Enter">
              Save row &amp; next <ArrowRight />
            </button>
          </div>
        </div>
        <div className="fields">
          {c.fields.map((f) => {
            const id = f.candidate_id,
              confidence = f.ai_value ? f.confidence : "low";
            return (
              <article key={id} className="panel field">
                <Hidden values={{ candidate_id: id, ["version_" + id]: f.version }} />
                <div className="split">
                  <label htmlFor={"value-" + id}>{f.field_name}</label>
                  <span className={"badge " + confidence}>{confidence}</span>
                </div>
                <input
                  id={"value-" + id}
                  data-review-value=""
                  autoComplete="off"
                  name={"value_" + id}
                  defaultValue={f.value ?? ""}
                />
                <select name={"resolution_" + id} aria-label={"Resolution for " + f.field_name}>
                  <option value="value">Use this reading</option>
                  <option value="unreadable">Mark unreadable</option>
                  {f.can_defer && <option value="deferred">Defer this field</option>}
                </select>
                <small>
                  {f.reasons.join(" · ") ||
                    (c.reopened ? "Finished · " + f.status : "Quality-control sample")}
                </small>
                {f.value !== f.ai_value ? (
                  <small>AI reading · {f.ai_value ?? "—"}</small>
                ) : (
                  f.raw_value !== f.ai_value && <small>Raw · {f.raw_value ?? "—"}</small>
                )}
                <History items={histories[id] || []} />
              </article>
            );
          })}
        </div>
      </form>
      <details className="panel">
        <summary>All AI readings for this row</summary>
        <div className="grid">
          {all_fields.map((f) => (
            <div key={f.field_name}>
              <small>{f.field_name}</small>
              <div>{f.normalized_value ?? "—"}</div>
            </div>
          ))}
        </div>
      </details>
    </>
  );
}
