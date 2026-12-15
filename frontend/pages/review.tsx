import { useState, useEffect, useRef, type ReactNode } from "react";
import { Back, Alert, Hidden, Title, Token, useStream, useSession, Live } from "../components/ui";
import { Editor, ReadOnly } from "../components/row";
import { Refused } from "../components/refusal";
import type { Screen, Busy } from "../lib/review";
import type { Activity } from "../lib/types";
export { getServerSideProps } from "../lib/server";

type ClaimButton = (label: string, fields?: Record<string, number>, primary?: boolean) => ReactNode;
function Reserved({ screen: s, claim, left }: { screen: Busy; claim: ClaimButton; left: number }) {
  const url = "/review/rows/next?batch_id=" + s.batch.id;
  if (s.kind === "all_reserved")
    return (
      <section className="panel busy">
        <h1>All remaining rows are reserved by others.</h1>
        <p>
          {left} rows left. {s.result.reserved_by.join(", ")} are reviewing them. Rows become available
          after about two minutes of inactivity.
        </p>
        <div className="line">
          {claim("Try again", {}, true)}
          <a href={"/batches/" + s.batch.id}>Back to {s.batch.name}</a>
        </div>
      </section>
    );
  const own = s.kind === "own_tab";
  return (
    <section className="panel busy">
      <div className="kicker">{"Page " + s.page.page_number + " · Line " + s.line_number}</div>
      <h1>
        {own
          ? "You have this row open in another tab. Continue here?"
          : s.result.holder_email + " is reviewing this row."}
      </h1>
      <p>
        {own
          ? "Continuing moves the reservation here. The other tab can no longer save this row."
          : "Their reservation expires about two minutes after they stop working."}
      </p>
      <div className="line">
        {claim(
          own ? "Continue here" : "Retry",
          { page_id: s.page.id, line: s.line_number, ...(own ? { takeover: 1 } : {}) },
          own,
        )}
        <a
          className={own ? "button secondary" : "button"}
          href={url + "&skip_page_id=" + s.page.id + "&skip_line=" + s.line_number}
        >
          Go to next row
        </a>
        {!own && <a href={s.row_url + "?view=1"}>View read-only</a>}
      </div>
    </section>
  );
}

export default function Review(initial: Screen) {
  const [s, setScreen] = useState(initial),
    [pending, setPending] = useState(false),
    [error, setError] = useState("");
  const { csrf, user } = useSession();
  const { data, status } = useStream(
    "/batches/" + s.batch.id + "/stream?since=" + encodeURIComponent(s.since),
    s.snap,
  );
  const auto = useRef<HTMLFormElement>(null);
  const started = useRef(false);
  const page = "page" in s ? s.page.id : s.mode === "view" ? s.page_id : null;
  const nearby = (r: Activity) =>
    r.by !== user.email && r.page_id === page && (s.mode !== "form" || r.line !== s.line_number);
  const saved = data.recent_saves.find(nearby);
  const activity = [
    saved && saved.by + " just saved line " + saved.line,
    ...data.reserved.filter(nearby).map((r) => r.by + " is on line " + r.line),
  ]
    .filter(Boolean)
    .join(" · ");
  async function submit(form: HTMLFormElement) {
    if (pending) return;
    const body = new FormData(form);
    setError("");
    setPending(true);
    try {
      const response = await fetch("/review/claim", {
        method: "POST",
        body,
        headers: { Accept: "application/json", "X-CSRF-Token": csrf },
      });
      if (response.status === 401) {
        location.assign("/login");
        return;
      }
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || "Please try again.");
      setScreen(result);
      if (result.mode === "form") history.replaceState(history.state, "", result.row_url);
      window.scrollTo(0, 0);
    } catch (err) {
      setError("Could not open a row. " + (err instanceof Error ? err.message : "Try again."));
    } finally {
      setPending(false);
    }
  }
  useEffect(() => {
    if (auto.current && !started.current) {
      started.current = true;
      auto.current.requestSubmit();
    }
  }, []);
  const claim: ClaimButton = (label, fields = {}, primary = false) => (
    <form
      ref={s.mode === "shell" ? auto : undefined}
      method="post"
      action="/review/claim"
      onSubmit={(e) => {
        e.preventDefault();
        void submit(e.currentTarget);
      }}
    >
      <Token />
      <Hidden values={{ batch_id: s.batch.id, tab_id: s.tab_id, ...fields }} />
      <button disabled={pending} className={primary ? "" : "secondary"}>
        {pending ? "Opening…" : label}
      </button>
    </form>
  );
  return (
    <>
      <Title>
        {(s.mode === "form" ? "Review line " + s.line_number : "Review") + " · " + s.batch.name}
      </Title>
      <div className="split">
        <Back batch={s.batch} />
        <Live status={status} />
      </div>
      <Alert>{error}</Alert>
      <Alert ok>{activity}</Alert>
      {s.mode === "shell" && (
        <section className="panel busy">
          <h1>{s.heading}</h1>
          <p>{data.rows_left} rows left. Opening a row reserves it for this tab.</p>
          {claim("Start reviewing", s.claim_fields, true)}
        </section>
      )}
      {s.mode === "empty" && (
        <section className="panel busy">
          <h1>Review queue is clear</h1>
          <p>
            All queued fields have been resolved or accepted under the calibrated policy. You can reopen
            finished rows from the batch.
          </p>
          <a className="button" href={"/batches/" + s.batch.id}>
            Return to {s.batch.name}
          </a>
        </section>
      )}
      {s.mode === "view" && <ReadOnly view={s} />}
      {s.mode === "form" && (
        <Editor key={s.claim.submission_id} edit={s} left={data.rows_left}>
          {claim("Skip this row", { exclude_page_id: s.page.id, exclude_line: s.line_number })}
        </Editor>
      )}
      {s.mode === "busy" && !("submission" in s) && (
        <Reserved screen={s} claim={claim} left={data.rows_left} />
      )}
      {"submission" in s && <Refused screen={s} />}
    </>
  );
}
