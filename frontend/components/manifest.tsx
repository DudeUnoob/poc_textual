import { useRef, useState, type FormEvent } from "react";
import { ListOrdered } from "lucide-react";
import { Alert, Hidden, Post, Token } from "./ui";
import type { Batch, Page } from "../lib/types";
import { untilSaved } from "../lib/views";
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
  admin,
  onConfirmed,
  onReadiness,
}: Omit<ManifestProps, "reason"> & {
  admin: boolean;
  onConfirmed: (count: number) => void;
  onReadiness: (readiness: Readiness) => void;
}) {
  const url = "/batches/" + batch.id + "/manifest/";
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
  // Most folders are already in order, so numbering them is one press.
  const inOrder =
    !locked && !census.some((r) => r.number != null) && census.length > 1 ? (
      <button
        type="button"
        className="secondary"
        onClick={() =>
          setNumbers({
            ...numbers,
            [census[0].id]: "1",
            [census.at(-1)!.id]: String(census.length),
          })
        }
      >
        <ListOrdered />
        {"Number them 1 to " + census.length}
      </button>
    ) : null;
  const bulk = !locked && rows.length > 1 && (!ready || Object.values(unsaved).some(Boolean)) && (
    <Post to={url + "confirm"} className="bulk">
      <Hidden values={{ rows: JSON.stringify(rows) }} />
      <small>
        {duplicates
          ? "Two pages have the same number."
          : mismatch
            ? "The first and last numbers don’t match how many pages are between them."
            : rows.some((r) => r.inferred)
              ? `${rows.filter((r) => r.inferred).length} numbers filled in. Look down the list, then confirm.`
              : "Type the first and last page numbers and the ones between fill in."}
      </small>
      {inOrder}
      <button disabled={!complete}>Confirm all pages</button>
    </Post>
  );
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
    box.scrollIntoView({ block: "nearest" });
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
        const answer = fetch(form.action, {
          method: "POST",
          credentials: "same-origin",
          headers: {
            Accept: "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
          },
          body,
        });
        response = await untilSaved(answer);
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
      onConfirmed(
        pages.filter((p) => !p.import_error && (latest.current[p.id] ?? p).metadata_confirmed)
          .length,
      );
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
    <>
      <p>
        Match each scan to the page number printed on it, and mark covers. The scans themselves are
        never changed.
      </p>
      {locked ? (
        <>
          <Alert>
            Locked: review has started.{" "}
            {admin
              ? "Unlocking is recorded in the audit log."
              : "Ask an admin to unlock the pages."}
          </Alert>
          {admin && (
            <Post to={url + "unlock"}>
              <button className="secondary">Unlock the pages</button>
            </Post>
          )}
        </>
      ) : (
        batch.manifest_unlocked &&
        batch.review_run_id != null && (
          <>
            <Alert>
              An administrator unlocked the pages. Changes are recorded in the audit log.
            </Alert>
            {admin && (
              <Post to={url + "lock"}>
                <button className="secondary">Lock the pages again</button>
              </Post>
            )}
          </>
        )
      )}
      <div className="scroll">
        <table>
          <thead>
            <tr>
              <th>Scan</th>
              <th>Page number and type</th>
              <th>
                <span className="sr">State</span>
              </th>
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
                      <a
                        href={"/batches/" + batch.id + "/pages/" + p.id + "/image"}
                        target="_blank"
                        rel="noreferrer"
                        title={"Open the scan. SHA-256 " + p.hash}
                      >
                        {p.original_filename}
                      </a>
                    )}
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
                      <fieldset disabled={locked} className="page-fields">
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
                          <option value="census">Page to read</option>
                          <option value="cover">Cover</option>
                        </select>
                        <button className="secondary">
                          {now.metadata_confirmed ? "Save" : "Confirm"}
                        </button>
                      </fieldset>
                      {errors[p.id] && (
                        <small role="alert" className="wrong">
                          {errors[p.id]}
                        </small>
                      )}
                    </form>
                  </td>
                  <td>
                    {p.import_error ? (
                      <>
                        <span className="wrong">{p.import_error}</span>
                        <Post to={"/batches/" + batch.id + "/pages/" + p.id + "/remove-error"}>
                          <button className="secondary">Remove rejected file</button>
                        </Post>
                      </>
                    ) : preview.get(p.id)?.inferred ? (
                      <span className="badge look">Filled in</span>
                    ) : now.metadata_confirmed && unsaved[p.id] ? (
                      <span className="badge look">Unsaved change</span>
                    ) : now.metadata_confirmed ? (
                      <span className="badge done">Confirmed</span>
                    ) : (
                      <span className="badge">Needs confirmation</span>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {bulk}
    </>
  );
}
