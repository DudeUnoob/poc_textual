import { useEffect, useRef, useState, type ReactNode } from "react";
import { ArrowRight } from "lucide-react";
import { Hidden, Alert, Token, useSession } from "./ui";
import { type Change, type Edit, type View, useLease } from "../lib/review";
import { Evidence } from "./evidence";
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
  const [activeField, setActiveField] = useState<string>();
  const initialFocus = useRef(true);
  const shared =
    c.fields[0]?.reasons.filter(
      (reason) => c.fields.length > 1 && c.fields.every((f) => f.reasons.includes(reason)),
    ) ?? [];
  const compared = c.fields.filter((f) => edit.other?.agrees[f.field_name] !== undefined);
  const differences = compared.filter((f) => !edit.other?.agrees[f.field_name]).length;
  const form = useRef<HTMLFormElement>(null);
  useEffect(() => {
    const values = form.current?.querySelectorAll<HTMLInputElement>("[data-review-value]");
    values?.[0]?.focus({ preventScroll: true });
    initialFocus.current = false;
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
      {edit.expectsComparison && compared.length < c.fields.length && (
        <Alert>Second reading missing for {c.fields.length - compared.length} fields. Check the scan.</Alert>
      )}
      {edit.other && (
        <p className="model-key">
          {differences} {differences === 1 ? "difference" : "differences"} across {compared.length}{" "}
          shared fields with {edit.other.model} (run #{edit.other.id}). Amber marks disagreements.
          Confidence is the model’s own estimate.
        </p>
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
          <Evidence
            batch={edit.batch.id}
            year={edit.batch.census_year}
            page={page_id}
            line={line}
            field={activeField}
            layoutVersion={edit.pageLayout?.version}
            runId={run_id}
            position={activeField ? edit.pageLayout?.fields[activeField]?.position : undefined}
          />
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
        {shared.length > 0 && (
          <div className="row-warning">
            {shared.map((reason) => (
              <p key={reason}>{reason}</p>
            ))}
          </div>
        )}
        <div className="fields">
          {c.fields.map((f) => {
            const id = f.candidate_id,
              confidence = f.confidence,
              score = all_fields.find((d) => d.field_name === f.field_name)?.probability,
              mapping = edit.pageLayout?.fields[f.field_name],
              agrees = edit.other?.agrees[f.field_name],
              differs = agrees === false,
              reasons = f.reasons.filter((reason) => !shared.includes(reason));
            return (
              <article key={id} className={"panel field" + (differs ? " disagrees" : "")}>
                <Hidden values={{ candidate_id: id, ["version_" + id]: f.version }} />
                <div className="split">
                  <label htmlFor={"value-" + id}>{f.field_name}</label>
                  <span className={"badge " + confidence} title="Confidence estimated by the model">
                    {confidence}
                    {score != null ? " · " + Math.round(score * 100) + "%" : ""}
                  </span>
                </div>
                {mapping?.header && <small>Scan heading · {mapping.header}</small>}
                {mapping?.reading != null && (
                  <small>Layout transcription · {mapping.reading || "blank"}</small>
                )}
                <input
                  id={"value-" + id}
                  data-review-value=""
                  onPointerDown={() => setActiveField(f.field_name)}
                  onFocus={() => {
                    if (!initialFocus.current) setActiveField(f.field_name);
                  }}
                  autoComplete="off"
                  name={"value_" + id}
                  defaultValue={f.value ?? ""}
                />
                <select name={"resolution_" + id} aria-label={"Resolution for " + f.field_name}>
                  <option value="value">Use this reading</option>
                  <option value="blank">Mark blank on scan</option>
                  <option value="unreadable">Mark unreadable</option>
                  {f.can_defer && <option value="deferred">Defer this field</option>}
                </select>
                {reasons.length ? (
                  <small>{reasons.join(" · ")}</small>
                ) : c.reopened ? (
                  <small>Finished · {f.status}</small>
                ) : f.status === "sample_review" ? (
                  <small>Quality-control sample</small>
                ) : null}
                {f.value !== f.ai_value ? (
                  <small>AI reading · {f.ai_value ?? "—"}</small>
                ) : (
                  f.raw_value !== f.ai_value && <small>Raw · {f.raw_value ?? "—"}</small>
                )}
                {agrees !== undefined && (
                  <small className={differs ? "second-reading" : ""}>
                    {differs ? "Second reading differs" : "Second reading agrees"}
                  </small>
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
