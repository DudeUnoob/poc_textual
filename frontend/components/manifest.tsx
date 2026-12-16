import { useRef, useState, type FormEvent } from "react";
import { Alert, Hidden, Post, Token } from "./ui";
import type { Batch, Page } from "../lib/types";
import { Files } from "lucide-react";
export type ManifestProps = {
  batch: Batch;
  pages: Page[];
  ready: boolean;
  locked: boolean;
  reason?: string | null;
};
export type Readiness = { ready: boolean; reason?: string | null };
type Saved = Pick<Page, "page_number" | "kind" | "metadata_confirmed">;
const UNVERIFIED =
  "The connection dropped before the server answered, so this save could not be verified. Your number is still here; press Confirm to save it again.";

// Whether a row's form shows values other than the ones the server last saved.
function differs(form: HTMLFormElement, saved: Saved) {
  const typed = (form.elements.namedItem("page_number") as HTMLInputElement).value.trim();
  const kind = (form.elements.namedItem("kind") as HTMLSelectElement).value;
  return (typed === "" ? null : Number(typed)) !== saved.page_number || kind !== saved.kind;
}

// Confirming saves in place: the row, the summary and the batch's readiness update without
// a page load, so the reviewer keeps their scroll position and focus in a long batch.
// Without JavaScript the form posts normally and the server redirects back to the batch.
export function Manifest({
  batch,
  pages,
  ready,
  locked,
  reason,
  admin,
  onReadiness,
}: ManifestProps & {
  admin: boolean;
  onReadiness: (readiness: Readiness) => void;
}) {
  const url = "/batches/" + batch.id + "/manifest/";
  // Open state is chosen once: a save that makes the batch ready must not close the list
  // the reviewer is working in.
  const [startOpen] = useState(!ready);
  const [saved, setSaved] = useState<Record<number, Saved>>({});
  const [errors, setErrors] = useState<Record<number, string>>({});
  const [unsaved, setUnsaved] = useState<Record<number, boolean>>({});
  // Mirrors of state that overlapping saves read before React re-renders.
  const latest = useRef<Record<number, Saved>>({});
  const pending = useRef(new Set<number>());
  const numberBoxes = useRef(new Map<number, HTMLInputElement>());
  const current = (p: Page): Saved => saved[p.id] ?? p;
  const retained = pages.filter((p) => !p.import_error);
  // Keep inferred values separate so changing an endpoint recomputes the preview.
  const [numbers, setNumbers] = useState<Record<number, string>>({});
  const [kinds, setKinds] = useState<Record<number, string>>({});
  const rows = retained.map((p) => {
    const { page_number, kind, metadata_confirmed } = current(p);
    const value = numbers[p.id] ?? String(page_number ?? "");
    return {
      id: p.id,
      before: [p.id, page_number, kind, metadata_confirmed],
      kind: kinds[p.id] ?? kind,
      number: value === "" ? null : Number(value),
      inferred: false,
    };
  });
  const census = rows.filter((r) => r.kind === "census");
  let anchor = -1;
  let mismatch = false;
  census.forEach((row, i) => {
    if (row.number == null) return;
    if (anchor >= 0 && i > anchor + 1) {
      const first = census[anchor].number!;
      if (Number.isInteger(first) && first > 0 && row.number - first === i - anchor) {
        for (let j = anchor + 1; j < i; j++) {
          census[j].number = first + j - anchor;
          census[j].inferred = true;
        }
      } else mismatch = true;
    }
    anchor = i;
  });
  const preview = new Map(rows.map((r) => [r.id, r]));
  const duplicates =
    new Set(census.map((r) => r.number).filter((n) => n != null)).size <
    census.filter((r) => r.number != null).length;
  const complete =
    census.length > 0 &&
    rows.length === pages.length &&
    !duplicates &&
    rows.every((r) =>
      r.number == null
        ? r.kind === "cover"
        : Number.isInteger(r.number) && r.number > 0 && r.number <= 2147483647,
    );
  const bulk = !locked && rows.length > 1 && (!ready || Object.values(unsaved).some(Boolean)) && (
    <Post to={url + "confirm"} className="line">
      <Hidden values={{ rows: JSON.stringify(rows) }} />
      <button disabled={!complete}>Confirm all pages</button>
      <small>
        {duplicates
          ? "Check duplicate page numbers."
          : mismatch
            ? "The numbers do not match the count of census pages between them."
            : rows.some((r) => r.inferred)
              ? `${rows.filter((r) => r.inferred).length} numbers filled in. Check the order before confirming.`
              : "Enter the first and last page numbers to fill the gaps. Covers are skipped."}
      </small>
    </Post>
  );
  const confirmedCount = retained.filter((p) => current(p).metadata_confirmed).length;
  const showError = (id: number, message?: string) =>
    setErrors((e) => {
      const next = { ...e };
      if (message) next[id] = message;
      else delete next[id];
      return next;
    });

  // Move to the next row still waiting, only while the reviewer is still in the row they
  // saved, and scroll only when that row is out of view. Focus on the body counts as still
  // there: Safari does not focus a button on click.
  function advanceFrom(index: number, form: HTMLFormElement) {
    const active = document.activeElement;
    if (active !== document.body && !form.contains(active)) return;
    const next = pages
      .slice(index + 1)
      .find((p) => !p.import_error && !(latest.current[p.id] ?? p).metadata_confirmed);
    const box = next && numberBoxes.current.get(next.id);
    if (!box) return;
    box.focus({ preventScroll: true });
    const { top, bottom } = box.getBoundingClientRect();
    if (top < 0 || bottom > window.innerHeight) box.scrollIntoView({ block: "nearest" });
  }

  async function save(event: FormEvent<HTMLFormElement>, index: number) {
    event.preventDefault();
    const page = pages[index];
    const form = event.currentTarget;
    if (pending.current.has(page.id)) return;
    const body = new URLSearchParams();
    new FormData(form).forEach((value, name) => {
      if (typeof value === "string") body.append(name, value);
    });
    pending.current.add(page.id);
    showError(page.id);
    try {
      let response: Response;
      try {
        response = await fetch(form.action, {
          method: "POST",
          credentials: "same-origin",
          headers: {
            Accept: "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
          },
          body,
        });
      } catch {
        showError(page.id, UNVERIFIED);
        return;
      }
      const data = await response.json().catch(() => null);
      if (!response.ok) {
        showError(page.id, data?.error ?? "This page was not saved. Try again.");
        return;
      }
      if (!data) {
        showError(page.id, UNVERIFIED);
        return;
      }
      const now: Saved = {
        page_number: data.page_number,
        kind: data.kind,
        metadata_confirmed: data.metadata_confirmed,
      };
      latest.current = { ...latest.current, [page.id]: now };
      setSaved(latest.current);
      // An edit made while the save was in flight is newer than what the server confirmed.
      const changed = differs(form, now);
      setUnsaved((u) => ({ ...u, [page.id]: changed }));
      onReadiness(data.batch);
      advanceFrom(index, form);
    } finally {
      pending.current.delete(page.id);
    }
  }

  return (
    <details className="panel" open={startOpen}>
      <summary>
        <Files />
        Page manifest{" "}
        <small>
          {retained.length} retained · {confirmedCount} of {retained.length} confirmed
          {!ready && reason ? " · " + reason : ""}
        </small>
      </summary>
      <p>
        Check the file order and mark covers first. Enter the first and last census page numbers to
        fill the gaps, then choose Confirm all pages below the list. Original scans stay unchanged.
      </p>
      {locked ? (
        <>
          <Alert>
            Locked: review has started.{" "}
            {admin
              ? "Unlocking is recorded in the audit log."
              : "Ask an admin to unlock the page manifest."}
          </Alert>
          {admin && (
            <Post to={url + "unlock"}>
              <button className="secondary">Unlock page manifest</button>
            </Post>
          )}
        </>
      ) : (
        batch.manifest_unlocked &&
        batch.review_run_id != null && (
          <>
            <Alert>
              An administrator unlocked this manifest. Changes are recorded in the audit log.
            </Alert>
            {admin && (
              <Post to={url + "lock"}>
                <button className="secondary">Lock page manifest again</button>
              </Post>
            )}
          </>
        )
      )}
      <div className="scroll">
        <table>
          <thead>
            <tr>
              <th>File</th>
              <th>SHA-256</th>
              <th>Physical page and type</th>
              <th>State</th>
            </tr>
          </thead>
          <tbody>
            {pages.map((p, index) => {
              const now = current(p);
              return (
                <tr key={p.id}>
                  <td>
                    {p.import_error ? (
                      p.original_filename
                    ) : (
                      <a href={"/batches/" + batch.id + "/pages/" + p.id + "/image"} target="_blank" rel="noreferrer">
                        {p.original_filename}
                      </a>
                    )}
                    {!p.import_error && (
                      <div><a href={"/batches/" + batch.id + "/pages/" + p.id + "/layout"}>Edit layout</a></div>
                    )}
                  </td>
                  <td>
                    <code>{p.hash || "—"}</code>
                  </td>
                  <td>
                    <form
                      method="post"
                      action={"/batches/" + batch.id + "/pages/" + p.id + "/manifest"}
                      onSubmit={(e) => void save(e, index)}
                      onChange={(e) => {
                        // Read the form now: React clears currentTarget before the updater runs.
                        const changed = differs(e.currentTarget, now);
                        setUnsaved((u) => ({ ...u, [p.id]: changed }));
                      }}
                    >
                      <Token />
                      <fieldset disabled={locked} className="line compact">
                        <input
                          ref={(el) => {
                            if (el) numberBoxes.current.set(p.id, el);
                            else numberBoxes.current.delete(p.id);
                          }}
                          type="number"
                          name="page_number"
                          aria-label={"Physical page for " + p.original_filename}
                          min={1}
                          value={
                            preview.get(p.id)?.inferred
                              ? (preview.get(p.id)?.number ?? "")
                              : (numbers[p.id] ?? now.page_number ?? "")
                          }
                          onChange={(e) => {
                            const value = e.currentTarget.value;
                            setNumbers((old) => ({ ...old, [p.id]: value }));
                          }}
                          onInvalid={(e) => {
                            // The browser's own check refused the number: say why on the row
                            // instead of in a tooltip.
                            e.preventDefault();
                            showError(p.id, e.currentTarget.validationMessage);
                          }}
                        />
                        <select
                          name="kind"
                          aria-label={"Page type for " + p.original_filename}
                          defaultValue={now.kind}
                          onChange={(e) => {
                            const value = e.currentTarget.value;
                            setKinds((old) => ({ ...old, [p.id]: value }));
                          }}
                        >
                          <option value="census">Census page</option>
                          <option value="cover">Cover</option>
                        </select>
                        <button className={now.metadata_confirmed ? "secondary" : ""}>
                          {now.metadata_confirmed ? "Save" : "Confirm"}
                        </button>
                      </fieldset>
                      {errors[p.id] && (
                        <small role="alert" className="danger">
                          {errors[p.id]}
                        </small>
                      )}
                    </form>
                  </td>
                  <td>
                    {p.import_error ? (
                      <>
                        <span className="danger">{p.import_error}</span>
                        <Post to={"/batches/" + batch.id + "/pages/" + p.id + "/remove-error"}>
                          <button className="secondary">Remove rejected file</button>
                        </Post>
                      </>
                    ) : preview.get(p.id)?.inferred ? (
                      <span className="badge in_review">Auto-filled</span>
                    ) : now.metadata_confirmed && unsaved[p.id] ? (
                      <span className="badge in_review">Unsaved change</span>
                    ) : now.metadata_confirmed ? (
                      <span className="badge reviewed">Confirmed</span>
                    ) : (
                      <span className="badge in_review">Needs confirmation</span>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {bulk}
    </details>
  );
}
