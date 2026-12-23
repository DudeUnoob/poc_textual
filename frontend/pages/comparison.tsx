import { useEffect, useRef, useState } from "react";
import { Crumbs, Title } from "../components/ui";
import { Plate } from "../components/plate";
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
  show: "differences" | "all";
  compared: boolean;
  differences: number;
  cells: number;
};

/** The reading with the part that differs from the first model's marked. */
function Reading({ draft, against }: { draft: Draft | null; against?: Draft | null }) {
  if (!draft) return <span className="muted">Not returned</span>;
  const value = draft.normalized_value ?? "";
  const other = against?.normalized_value ?? "";
  let start = 0,
    end = value.length,
    far = other.length;
  if (against && value !== other) {
    while (start < Math.min(end, far) && value[start] === other[start]) start++;
    while (end > start && far > start && value[end - 1] === other[far - 1]) {
      end--;
      far--;
    }
  }
  const sure =
    draft.source_pass === "pearl_two_pass"
      ? "No model confidence (Pearl)"
      : draft.probability != null
        ? "Rates itself " + Math.round(draft.probability * 100) + "%"
        : "Model confidence: " + draft.model_confidence;
  return (
    <>
      <span className="value">
        {!value ? (
          <em>blank</em>
        ) : against && value !== other ? (
          <>
            {value.slice(0, start)}
            <mark>{value.slice(start, end)}</mark>
            {value.slice(end)}
          </>
        ) : (
          value
        )}
      </span>
      <small>{sure}</small>
    </>
  );
}

function Crop({ src, alt }: { src: string; alt: string }) {
  const [state, setState] = useState<"ready" | "loading" | "missing">("ready");
  const img = useRef<HTMLImageElement>(null);
  useEffect(() => {
    const { complete, naturalWidth } = img.current!;
    setState(!complete ? "loading" : naturalWidth ? "ready" : "missing");
  }, [src]);
  return (
    <td className={"ink " + state}>
      {state === "missing" ? (
        <small>No crop for this cell</small>
      ) : (
        <img
          ref={img}
          loading="lazy"
          alt={alt}
          src={src}
          onLoad={() => setState("ready")}
          onError={() => setState("missing")}
        />
      )}
    </td>
  );
}

export default function Comparison({
  batch,
  models,
  review_run,
  runs,
  rows,
  page,
  total,
  has_next,
  show,
  compared,
  differences,
  cells,
}: Props) {
  const url = "/batches/" + batch.id;
  const at = (to: number) => "?show=" + show + "&page=" + to;
  return (
    <>
      <Title>Compare model drafts</Title>
      <Crumbs batch={batch} />
      <div className="head">
        <div>
          <h1>{compared ? "Where the models differ" : "Compare model drafts"}</h1>
          <p>
            {review_run
              ? `Review and export use run #${review_run.id} (${review_run.label}).`
              : "No review draft is ready yet."}{" "}
            These are the readings before anyone corrected them. Two models can agree and both be
            wrong, so agreement is not proof of correctness.
          </p>
        </div>
        {compared && (
          <nav className="switch" aria-label="Which cells">
            <a href="?show=differences" aria-current={show === "differences" ? "page" : undefined}>
              Differences <span>{differences}</span>
            </a>
            <a href="?show=all" aria-current={show === "all" ? "page" : undefined}>
              All cells <span>{cells}</span>
            </a>
          </nav>
        )}
      </div>
      {!rows.length ? (
        <section className="blank">
          <Plate scene={compared ? "done" : "empty"} />
          <h2>{compared ? "The models agree on every cell." : "No drafts saved yet."}</h2>
          <p>
            {compared
              ? "That is no guarantee. Review still checks each row against the scan."
              : "Start reading from the batch page, and choose both models to compare them here."}
          </p>
        </section>
      ) : (
        <div className="scroll compare">
          <table>
            <thead>
              <tr>
                <th>Where</th>
                <th>On the scan</th>
                {models.map((model, i) => (
                  <th key={i} title={runs[i]?.model}>
                    {model + " draft"}
                    <small>
                      {runs[i] ? "Run " + runs[i].id + ", " + runs[i].status : "No run queued"}
                    </small>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r, n) => {
                const again = n && rows[n - 1].page_id === r.page_id && rows[n - 1].line === r.line;
                return (
                  <tr key={[r.page_id, r.line, r.field].join("-")} className={again ? "" : "first"}>
                    <th scope="row">
                      <a
                        href={url + "/rows/" + r.page_number + "/" + r.line + "?view=1"}
                        className={again ? "sr" : ""}
                      >
                        {"Page " + r.page_number + ", line " + r.line}
                      </a>
                      <span>{r.field}</span>
                    </th>
                    <Crop
                      alt={r.field + " on page " + r.page_number + ", line " + r.line}
                      src={
                        url +
                        "/pages/" +
                        r.page_id +
                        "/crop?line=" +
                        r.line +
                        "&field=" +
                        encodeURIComponent(r.field)
                      }
                    />
                    {r.drafts.map((d, i) => (
                      <td key={i} data-model={models[i]}>
                        <Reading draft={d} against={i ? r.drafts[0] : undefined} />
                      </td>
                    ))}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {(page > 1 || has_next) && (
        <nav className="line pager" aria-label="Pages of results">
          {page > 1 && (
            <a className="button secondary" href={at(page - 1)}>
              Previous
            </a>
          )}
          <span>
            {(page - 1) * 100 + 1} to {(page - 1) * 100 + rows.length} of {total}
          </span>
          {has_next && (
            <a className="button secondary" href={at(page + 1)}>
              Next
            </a>
          )}
        </nav>
      )}
    </>
  );
}
