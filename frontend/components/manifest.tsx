import { useRef, useState, type FormEvent } from "react";
import { Alert, Post, Token } from "./ui";
import type { Batch, Page } from "../lib/types";
import { Files } from "lucide-react";
export type ManifestProps = {
  batch: Batch;
  pages: Page[];
  ready: boolean;
  locked: boolean;
  reason?: string;
};
type Saved = Pick<Page, "page_number" | "kind" | "metadata_confirmed">;
// Confirming saves in place: the row updates here without a page load, so the reviewer
// keeps their scroll position and focus in a long batch. The page reloads only once every
// page is confirmed. Without JavaScript the form posts normally and the server redirects
// back to the batch.
export function Manifest({
  batch,
  pages,
  ready,
  locked,
  reason,
  admin,
}: ManifestProps & { admin: boolean }) {
  const url = "/batches/" + batch.id + "/manifest/";
  const [saved, setSaved] = useState<Record<number, Saved>>({});
  const [errors, setErrors] = useState<Record<number, string>>({});
  const [busy, setBusy] = useState<Record<number, boolean>>({});
  const numberBoxes = useRef(new Map<number, HTMLInputElement>());
  const current = (p: Page): Saved => saved[p.id] ?? p;
  const retained = pages.filter((p) => !p.import_error);
  const confirmedCount = retained.filter((p) => current(p).metadata_confirmed).length;

  async function save(event: FormEvent<HTMLFormElement>, index: number) {
    event.preventDefault();
    const page = pages[index];
    if (busy[page.id]) return;
    const form = event.currentTarget;
    const body = new URLSearchParams();
    new FormData(form).forEach((value, name) => {
      if (typeof value === "string") body.append(name, value);
    });
    setBusy((b) => ({ ...b, [page.id]: true }));
    setErrors((e) => {
      const next = { ...e };
      delete next[page.id];
      return next;
    });
    try {
      const response = await fetch(form.action, {
        method: "POST",
        credentials: "same-origin",
        headers: {
          Accept: "application/json",
          "Content-Type": "application/x-www-form-urlencoded",
        },
        body,
      });
      const data = await response.json().catch(() => null);
      if (!response.ok) {
        setErrors((e) => ({
          ...e,
          [page.id]: data?.error ?? "This page was not saved. Try again.",
        }));
        return;
      }
      setSaved((s) => ({
        ...s,
        [page.id]: {
          page_number: data.page_number,
          kind: data.kind,
          metadata_confirmed: data.metadata_confirmed,
        },
      }));
      // Focus the next row still waiting, or the next row at all. preventScroll keeps the
      // viewport where the reviewer left it.
      const after = pages.slice(index + 1).filter((p) => !p.import_error);
      const isDone = (p: Page) => p.id === page.id || current(p).metadata_confirmed;
      const target = after.find((p) => !isDone(p)) ?? after[0];
      if (target) numberBoxes.current.get(target.id)?.focus({ preventScroll: true });
      const done = retained.filter((p) => isDone(p)).length;
      if (done === retained.length) {
        // Every page is confirmed: readiness and the next steps come from the server, so
        // reload once. The browser restores the scroll position on reload.
        window.location.reload();
      }
    } catch {
      setErrors((e) => ({
        ...e,
        [page.id]:
          "Could not reach the server, so this page was not saved. Your number is still here; press Confirm to try again.",
      }));
    } finally {
      setBusy((b) => ({ ...b, [page.id]: false }));
    }
  }

  return (
    <details className="panel" open={!ready}>
      <summary>
        <Files />
        Page manifest{" "}
        <small>
          {retained.length} retained · {confirmedCount} of {retained.length} confirmed
          {!ready && reason ? " · " + reason : ""}
        </small>
      </summary>
      <p>
        Check the physical order and classify each file. Covers need no page number. Original scans stay
        unchanged.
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
                      <a href={"/pages/" + p.id + "/image"} target="_blank" rel="noreferrer">
                        {p.original_filename}
                      </a>
                    )}
                  </td>
                  <td>
                    <code>{p.hash || "—"}</code>
                  </td>
                  <td>
                    <form
                      method="post"
                      action={"/pages/" + p.id + "/manifest"}
                      noValidate
                      onSubmit={(e) => void save(e, index)}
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
                          defaultValue={now.page_number ?? ""}
                        />
                        <select
                          name="kind"
                          aria-label={"Page type for " + p.original_filename}
                          defaultValue={now.kind}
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
                        <Post to={"/pages/" + p.id + "/remove-error"}>
                          <button className="secondary">Remove rejected file</button>
                        </Post>
                      </>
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
    </details>
  );
}
