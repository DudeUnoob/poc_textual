import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { ArrowLeft, Check } from "lucide-react";
import {
  Alert,
  Hidden,
  Live,
  Title,
  Token,
  useGuard,
  useSession,
  useStream,
} from "../components/ui";
import { Desk, ReadOnly, type Saving } from "../components/row";
import { Plate } from "../components/plate";
import { Refused } from "../components/refusal";
import { ask } from "../components/confirm";
import type { Activity } from "../lib/types";
import type { Busy, Screen, Sheet } from "../lib/review";
import { useHere } from "../lib/nav";
import { untilSaved } from "../lib/views";
export { getServerSideProps } from "../lib/server";

type Fields = Record<string, string | number>;
type ClaimButton = (label: string, fields?: Fields, primary?: boolean) => ReactNode;

/** The page as ticks, one for each line. What is left shows without scrolling to it. */
function PageTicks({ sheet, line, others }: { sheet: Sheet; line: number; others: Activity[] }) {
  const taken = (n: number) => others.some((o) => o.line === n);
  const states = sheet.rows.map((r) =>
    r.line === line
      ? "here"
      : !r.open
        ? "done"
        : taken(r.line)
          ? "taken"
          : r.deferred
            ? "later"
            : "",
  );
  const count = (state: string) => states.filter((s) => s === state).length;
  const label =
    sheet.rows.filter((r) => !r.open).length +
    " of " +
    states.length +
    " lines on this page are done" +
    (count("later") ? ", " + count("later") + " set aside for later" : "") +
    (count("taken") ? ", " + count("taken") + " open with someone else" : "");
  return (
    <span className="ticks" role="img" aria-label={label} title={label}>
      {states.map((state, i) => (
        <i key={sheet.rows[i].line} className={state} />
      ))}
    </span>
  );
}

function Reserved({ screen: s, claim, left }: { screen: Busy; claim: ClaimButton; left: number }) {
  const back = <a href={"/batches/" + s.batch.id}>Back to {s.batch.name}</a>;
  if (s.kind === "all_reserved")
    return (
      <section className="blank">
        <Plate scene="held" />
        <h1>All remaining rows are reserved by others.</h1>
        <p>
          {left} rows left, open with {s.result.reserved_by.join(", ")}. A row frees up about two
          minutes after its reviewer stops working.
        </p>
        <div className="line">
          {claim("Try again", {}, true)}
          {back}
        </div>
      </section>
    );
  const own = s.kind === "own_tab";
  const take = claim(
    own ? "Continue here" : "Retry",
    { page_id: s.page.id, line: s.line_number, ...(own ? { takeover: 1 } : {}) },
    own,
  );
  const skip = (
    <a
      className={own ? "button secondary" : "button"}
      href={
        "/review/rows/next?batch_id=" +
        s.batch.id +
        "&skip_page_id=" +
        s.page.id +
        "&skip_line=" +
        s.line_number
      }
    >
      Go to next row
    </a>
  );
  return (
    <section className="blank">
      <Plate scene="held" />
      <h1>
        {own
          ? "You have this row open in another tab. Continue here?"
          : s.result.holder_email + " is reviewing this row."}
      </h1>
      <p>
        {"Page " + s.page.page_number + " · Line " + s.line_number + ". "}
        {own
          ? "Continuing moves the row here. The other tab can no longer save it."
          : "It frees up about two minutes after they stop working."}
      </p>
      <div className="line">
        {own ? (
          <>
            {take}
            {skip}
          </>
        ) : (
          <>
            {skip}
            {take}
            <a href={s.row_url + "?view=1"}>View read-only</a>
          </>
        )}
      </div>
    </section>
  );
}

export default function Review(initial: Screen) {
  const [s, setScreen] = useState(initial),
    [saving, setSaving] = useState<Saving>("idle"),
    [error, setError] = useState(""),
    [saved, setSaved] = useState<{ page: number; line: number; finished?: number }>();
  const { csrf, user } = useSession();
  const { data, status } = useStream(
    "/batches/" + s.batch.id + "/stream?since=" + encodeURIComponent(initial.since),
    s.snap,
  );
  const unsaved = useRef(false);
  const onEdits = useCallback((edits: boolean) => {
    unsaved.current = edits;
  }, []);
  useGuard(() => unsaved.current);
  const here = useHere();

  /** Post a review form and return the answer, or nothing when signed out. */
  async function post(url: string, body: FormData) {
    const answer = fetch(url, {
      method: "POST",
      body,
      headers: { Accept: "application/json", "X-CSRF-Token": csrf },
    });
    const response = await untilSaved(answer);
    if (response.status === 401) {
      if (!here()) return;
      unsaved.current = false;
      location.assign("/login");
      return;
    }
    const result = await response.json();
    if (!response.ok && !result.mode) throw new Error(result.detail || "Please try again.");
    return result;
  }
  function show(screen: Screen) {
    // The answer came after the reviewer went to another page, whose address is not ours to change.
    if (!here()) return;
    unsaved.current = false;
    setScreen(screen);
    if (screen.mode === "form") history.replaceState(history.state, "", screen.row_url);
  }
  const why = (err: unknown) =>
    err instanceof Error && !(err instanceof TypeError)
      ? err.message
      : "Check your connection and try again.";

  async function claimRow(fields: Fields) {
    if (saving !== "idle") return;
    if (
      unsaved.current &&
      !(await ask({
        title: "Leave this row without saving?",
        body: "What you typed on it is lost.",
        action: "Leave the row",
        danger: true,
      }))
    )
      return;
    const body = new FormData();
    for (const [name, value] of Object.entries({
      batch_id: s.batch.id,
      tab_id: tab.current,
      ...fields,
    }))
      body.set(name, String(value));
    setError("");
    setSaving("opening");
    try {
      const result = await post("/review/claim", body);
      if (result) show(result);
    } catch (err) {
      setError("Could not open a row. " + why(err));
    } finally {
      setSaving("idle");
    }
  }
  const onward: Fields =
    s.mode === "form" ? { exclude_page_id: s.page.id, exclude_line: s.line_number } : {};
  async function save(form: FormData, action: string) {
    if (s.mode !== "form") return;
    setError("");
    setSaving("saving");
    let stage = "Not saved. ";
    try {
      const result = await post(action, form);
      if (!result || !here()) return;
      if (!result.saved) return show(result);
      stage = "Saved, but the next row did not open. ";
      const later = [...form].some(([k, v]) => k.includes("resolution") && v === "deferred");
      const last = !later && s.sheet.rows.every((r) => !r.open || r.line === s.line_number);
      setSaved({
        page: s.page.id,
        line: s.line_number,
        finished: last ? s.claim.page_number : undefined,
      });
      const body = new FormData();
      for (const [name, value] of Object.entries({
        batch_id: s.batch.id,
        tab_id: s.tab_id,
        ...onward,
      }))
        body.set(name, String(value));
      const next = await post("/review/claim", body);
      if (next) show(next);
    } catch (err) {
      setError(stage + why(err));
    } finally {
      setSaving("idle");
    }
  }

  const auto = useRef<HTMLFormElement>(null);
  const started = useRef(false);
  // A reload is still the same tab, so it keeps the row it had reserved.
  const tab = useRef(s.tab_id);
  useEffect(() => {
    try {
      tab.current = sessionStorage.getItem("review-tab") ?? tab.current;
      sessionStorage.setItem("review-tab", tab.current);
    } catch {
      // Storage is blocked. The reviewer is asked where to continue instead.
    }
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
        void claimRow(fields);
      }}
    >
      <Token />
      <Hidden values={{ batch_id: s.batch.id, tab_id: s.tab_id, ...fields }} />
      <button disabled={saving !== "idle"} className={primary ? "" : "secondary"}>
        {label}
      </button>
    </form>
  );

  const page = "page" in s ? s.page.id : s.mode === "view" ? s.page_id : null;
  const others = data.reserved.filter((r) => r.by !== user.email && r.page_id === page);
  const where = (
    <div className="where">
      <a className="back" href={"/batches/" + s.batch.id} aria-label={s.batch.name}>
        <ArrowLeft />
        <span>{s.batch.name}</span>
      </a>
      {s.mode === "form" && (
        <>
          <h1>{"Page " + s.claim.page_number + " · Line " + s.line_number}</h1>
          <PageTicks sheet={s.sheet} line={s.line_number} others={others} />
          <span
            className="left"
            title={data.rows_done + " of " + data.rows_total + " rows in the batch are done"}
          >
            {data.rows_left + " left"}
          </span>
          {saved?.finished && saved.page !== s.page.id && (
            <span className="just-saved finished" key={"page" + saved.page} role="status">
              <Check />
              {"Page " + saved.finished + " finished"}
            </span>
          )}
          {saved && saved.page === s.page.id && saved.line !== s.line_number && (
            <span className="just-saved" key={saved.line} role="status">
              <Check />
              {"Line " + saved.line + " saved"}
              <button
                type="button"
                className="plain"
                onClick={() => void claimRow({ page_id: saved.page, line: saved.line })}
              >
                Reopen
              </button>
            </span>
          )}
        </>
      )}
      <Live status={status} />
    </div>
  );
  if (s.mode === "form")
    return (
      <>
        <Title>{"Review line " + s.line_number + " · " + s.batch.name}</Title>
        <Desk
          edit={s}
          others={others}
          saving={saving}
          savedLine={saved?.page === s.page.id ? saved.line : undefined}
          error={error}
          save={(form, action) => void save(form, action)}
          open={(line) => void claimRow({ page_id: s.page.id, line })}
          skip={claim("Skip this row", onward)}
          onEdits={onEdits}
        >
          {where}
        </Desk>
      </>
    );
  if (s.mode === "view")
    return (
      <>
        <Title>{"Review · " + s.batch.name}</Title>
        <ReadOnly view={s}>{where}</ReadOnly>
      </>
    );
  return (
    <div className="wrap">
      <Title>{"Review · " + s.batch.name}</Title>
      <div className="bar">{where}</div>
      <Alert>{error}</Alert>
      {s.mode === "shell" && (
        <section className="blank">
          <Plate scene="start" />
          <h1>{s.heading}</h1>
          <p>
            {data.rows_left} rows left. The row you open is reserved for you while you work on it.
          </p>
          {claim("Start reviewing", s.claim_fields, true)}
        </section>
      )}
      {s.mode === "empty" && (
        <section className="blank">
          <Plate scene={data.rows_left ? "held" : "done"} />
          <h1>{data.rows_left ? "One row is still open" : "Review queue is clear"}</h1>
          <p>
            {data.rows_left
              ? "Everything else is checked. The row you just left still needs an answer before a release."
              : "Every row has been checked. The next step is to check for missing lines and release the page."}
          </p>
          <div className="line">
            {data.rows_left ? (
              <a className="button" href={"/review/rows/next?batch_id=" + s.batch.id}>
                Go back to it
              </a>
            ) : (
              <a className="button" href={"/batches/" + s.batch.id + "/coverage"}>
                Check rows &amp; release
              </a>
            )}
            <a href={"/batches/" + s.batch.id}>Back to {s.batch.name}</a>
          </div>
        </section>
      )}
      {s.mode === "busy" && !("submission" in s) && (
        <Reserved screen={s} claim={claim} left={data.rows_left} />
      )}
      {"submission" in s && <Refused screen={s} />}
    </div>
  );
}
