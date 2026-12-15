import { Alert, Post } from "./ui";
import type { Batch, Page } from "../lib/types";
import { Files } from "lucide-react";
export type ManifestProps = {
  batch: Batch;
  pages: Page[];
  ready: boolean;
  locked: boolean;
  reason?: string;
};
export function Manifest({
  batch,
  pages,
  ready,
  locked,
  reason,
  admin,
}: ManifestProps & { admin: boolean }) {
  const url = "/batches/" + batch.id + "/manifest/";
  return (
    <details className="panel" open={!ready}>
      <summary>
        <Files />
        Page manifest{" "}
        <small>
          {pages.filter((p) => !p.import_error).length} retained · {ready ? "Confirmed" : reason}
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
            {pages.map((p) => (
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
                  <Post to={"/pages/" + p.id + "/manifest"}>
                    <fieldset disabled={locked} className="line compact">
                      <input
                        type="number"
                        name="page_number"
                        aria-label={"Physical page for " + p.original_filename}
                        min={1}
                        defaultValue={p.page_number ?? ""}
                      />
                      <select
                        name="kind"
                        aria-label={"Page type for " + p.original_filename}
                        defaultValue={p.kind}
                      >
                        <option value="census">Census page</option>
                        <option value="cover">Cover</option>
                      </select>
                      <button className={p.metadata_confirmed ? "secondary" : ""}>
                        {p.metadata_confirmed ? "Save" : "Confirm"}
                      </button>
                    </fieldset>
                  </Post>
                </td>
                <td>
                  {p.import_error ? (
                    <>
                      <span className="danger">{p.import_error}</span>
                      <Post to={"/pages/" + p.id + "/remove-error"}>
                        <button className="secondary">Remove rejected file</button>
                      </Post>
                    </>
                  ) : p.metadata_confirmed ? (
                    <span className="badge reviewed">Confirmed</span>
                  ) : (
                    <span className="badge in_review">Needs confirmation</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}
