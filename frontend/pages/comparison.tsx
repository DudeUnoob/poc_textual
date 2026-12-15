import { Title, Back } from "../components/ui";
import type { Batch, Draft, Run } from "../lib/types";
export { getServerSideProps } from "../lib/server";
type Row = {
  page_id: number;
  page_number: number;
  line: number;
  field: string;
  drafts: (Draft | null)[];
};
type Props = {
  batch: Batch;
  review_run: Run | null;
  models: string[];
  runs: (Run | null)[];
  rows: Row[];
  page: number;
  total: number;
  has_next: boolean;
};
export default function Comparison({
  batch,
  models,
  review_run,
  runs,
  rows,
  page,
  total,
  has_next,
}: Props) {
  return (
    <>
      <Title>Compare model drafts</Title>
      <Back batch={batch} />
      <h1>Compare model drafts</h1>
      <p>
        These are original readings before reviewer corrections. Agreement is not proof of correctness.
        Check the handwriting using the page links.
      </p>
      <p className="notice ok">
        {review_run
          ? `Review and export use run #${review_run.id} (${review_run.label}).`
          : "No review draft is ready yet."}
      </p>
      <section className="panel scroll">
        <table>
          <thead>
            <tr>
              <th>Scan and line</th>
              <th>Field</th>
              {models.map((model, i) => (
                <th key={i}>
                  {model + " draft"}
                  <small>
                    {runs[i]
                      ? "Run " + runs[i].id + " · " + runs[i].model + " · " + runs[i].status
                      : "No run queued"}
                  </small>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={[r.page_id, r.line, r.field].join("-")}>
                <td>
                  <a href={"/batches/" + batch.id + "/pages/" + r.page_id + "/image"}>Page {r.page_number}</a> · Line {r.line}
                </td>
                <td>{r.field}</td>
                {r.drafts.map((d, i) => (
                  <td key={i}>
                    {d ? (
                      <>
                        <strong>{d.normalized_value ?? "Blank"}</strong>
                        <small>
                          {d.source_pass === "pearl_two_pass"
                            ? "No model confidence (Pearl)"
                            : "Model confidence: " + d.model_confidence}
                        </small>
                        {d.probability != null && (
                          <small>Self-report {Math.round(d.probability * 100)}%</small>
                        )}
                      </>
                    ) : (
                      "Not returned"
                    )}
                  </td>
                ))}
              </tr>
            ))}
            {!rows.length && (
              <tr>
                <td colSpan={models.length + 2}>
                  No drafts saved yet. Queue runs from the batch page.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </section>
      <div className="split">
        <p>
          Comparison page {page} · {total} field entries
        </p>
        <nav className="line">
          {page > 1 && (
            <a className="button secondary" href={"?page=" + (page - 1)}>
              Previous
            </a>
          )}
          {has_next && (
            <a className="button" href={"?page=" + (page + 1)}>
              Next
            </a>
          )}
        </nav>
      </div>
    </>
  );
}
