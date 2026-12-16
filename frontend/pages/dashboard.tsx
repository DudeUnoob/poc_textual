import { useState } from "react";
import { ArrowRight, FolderUp, FolderOpen, Plus, MapPin, Files } from "lucide-react";
import { Token, Title, useStream, useSession, initials, Progress, Live } from "../components/ui";
import type { Counts } from "../lib/types";
export { getServerSideProps } from "../lib/server";

const labels = {
  extracting: "Extracting",
  in_review: "In review",
  reviewed: "Reviewed",
  not_started: "Not started",
};
type Summary = Counts & {
  batch_id: number;
  name: string;
  status: keyof typeof labels;
  county: string;
  state: string;
  census_year: number;
  enumeration_district: string;
  uploaded_by_me: boolean;
  uploader_email?: string;
  my_rows_reviewed: number;
  last_page_id?: number;
  last_line?: number;
  last_active_at?: string;
  changed_by: string[];
  changed_fields: number;
  hint?: string;
};
type Props = {
  policy_enabled?: boolean;
  initial: { batches: Summary[]; mine: number[] };
  years: number[];
  tab: string;
  resume_id?: number;
  resume_page?: number;
  now: string;
};
function resumeUrl(b: Summary) {
  const preferred =
    b.last_page_id && b.last_line
      ? "&prefer_page_id=" + b.last_page_id + "&prefer_line=" + b.last_line
      : "";
  return "/review/rows/next?batch_id=" + b.batch_id + preferred;
}
function ago(at: string, now: string) {
  const seconds = (Date.parse(now + "Z") - Date.parse(at + "Z")) / 1000;
  for (const [unit, length] of [
    ["day", 86400],
    ["hour", 3600],
    ["minute", 60],
  ] as const) {
    const n = Math.floor(seconds / length);
    if (n > 0) return n + " " + unit + (n === 1 ? "" : "s") + " ago";
  }
  return "just now";
}
function BatchCard({ b, hint }: { b: Summary; hint?: string }) {
  const run = b.status === "extracting" ? b.run : null;
  const url = "/batches/" + b.batch_id,
    review = b.status === "in_review";
  const done = run?.completed_pages ?? b.rows_done,
    total = run?.total_pages ?? b.rows_total;
  return (
    <article className="panel batch-card">
      <div className="split">
        <h2>
          <a href={url}>{b.name}</a>
        </h2>
        <span className={"badge " + b.status}>{labels[b.status]}</span>
      </div>
      <p className="line">
        <MapPin />
        {b.census_year} · {b.county}, {b.state} · ED {b.enumeration_district} · Batch #{b.batch_id}
      </p>
      <small>
        {b.uploaded_by_me
          ? "Uploaded by you"
          : b.uploader_email
            ? "Uploaded by " + b.uploader_email
            : "Uploader not recorded"}
        {b.my_rows_reviewed > 0 &&
          " · you reviewed " + b.my_rows_reviewed + (b.my_rows_reviewed === 1 ? " row" : " rows")}
      </small>
      {b.changed_fields > 0 && (
        <div className="changed">
          {"Changed by " +
            b.changed_by.join(", ") +
            " · " +
            b.changed_fields +
            (b.changed_fields === 1 ? " field" : " fields")}
        </div>
      )}
      <div className="metrics">
        <Progress done={done} total={total} />
        <div className="split">
          <span>
            <b>{done}</b> / {total} {run ? "pages" : "rows done"}
          </span>
          {!run && (
            <span>
              {b.rows_left} left · {b.deferred} deferred
            </span>
          )}
        </div>
      </div>
      <div className="split foot">
        <div className="line">
          {b.present.map((email) => (
            <span key={email} className="avatar" title={email}>
              {initials(email)}
            </span>
          ))}
          {!review && <small>{hint}</small>}
        </div>
        <a className="button secondary" href={review ? resumeUrl(b) : url}>
          {review ? "Continue" : run ? "Watch" : "Open"} <ArrowRight />
        </a>
      </div>
    </article>
  );
}
const dimensions = [
  ["census_year", "Year"],
  ["state", "State"],
  ["county", "County"],
  ["enumeration_district", "District"],
  ["batch_id", "Batch"],
] as const;
type Dimension = (typeof dimensions)[number][0];

function ImportPanel({
  empty,
  years,
  batches,
}: {
  empty: boolean;
  years: number[];
  batches: Summary[];
}) {
  const [year, setYear] = useState("1950");
  const [state, setState] = useState("");
  const [county, setCounty] = useState("");
  const local = batches.filter((b) => b.state === state);
  const districts = local.filter((b) => b.county === county && String(b.census_year) === year);
  const [folder, setFolder] = useState("");
  return (
    <details className="panel import" open={empty}>
      <summary>
        {empty ? <FolderUp /> : <Plus />}
        {empty ? "Import your first scan batch" : "Import another batch"}
      </summary>
      <p>
        Choose a folder of authorized census images. You’ll confirm page order and mark covers
        before extraction.
      </p>
      <form method="post" action="/batches" encType="multipart/form-data" className="grid">
        <Token />
        <label>
          Batch name
          <input name="name" maxLength={200} placeholder="Bastrop ED 11-1" required />
        </label>
        <label>
          Census year
          <select
            name="census_year"
            value={year}
            onChange={(e) => setYear(e.target.value)}
            required
          >
            {years.map((y) => (
              <option key={y}>{y}</option>
            ))}
          </select>
          {year === "1890" && (
            <small>Core population fields only. No project ground truth for 1890.</small>
          )}
        </label>
        <label>
          State
          <input
            name="state"
            list="states"
            maxLength={80}
            placeholder="Texas"
            required
            onChange={(e) => setState(e.target.value)}
          />
          <datalist id="states">
            {[...new Set(batches.map((b) => b.state))].sort().map((s) => (
              <option key={s} value={s} />
            ))}
          </datalist>
        </label>
        <label>
          County
          <input
            name="county"
            list="counties"
            maxLength={120}
            placeholder="Bastrop"
            required
            onChange={(e) => setCounty(e.target.value)}
          />
          <datalist id="counties">
            {[...new Set(local.map((b) => b.county))].sort().map((c) => (
              <option key={c} value={c} />
            ))}
          </datalist>
        </label>
        <label>
          Enumeration district
          <input
            name="enumeration_district"
            list="districts"
            maxLength={80}
            placeholder="District or precinct"
            required
          />
          <datalist id="districts">
            {[...new Set(districts.map((b) => b.enumeration_district))].sort().map((d) => (
              <option key={d} value={d} />
            ))}
          </datalist>
        </label>
        <label>
          Source reference <small>(optional)</small>
          <input name="source_reference" placeholder="Collection ID or source" />
        </label>
        <details className="wide">
          <summary>Optional ground-truth mapping</summary>
          <div className="grid">
            <label>
              Workbook path
              <input name="ground_truth_path" placeholder="data/ground_truth/...xlsx" />
            </label>
            <label>
              Worksheet
              <input name="ground_truth_sheet" placeholder="Bastrop 11-1" />
            </label>
            <label>
              Starting physical page
              <input
                name="ground_truth_page"
                type="number"
                min="1"
                placeholder="Leave blank if unknown"
              />
            </label>
          </div>
        </details>
        <label className="folder wide">
          <FolderOpen size={26} />
          {folder || "Choose image folder"}
          <input
            type="file"
            name="files"
            required
            multiple
            {...{ webkitdirectory: "" }}
            accept="image/*,.tif,.tiff"
            onChange={(e) => {
              const files = e.target.files;
              setFolder(
                files?.length
                  ? files[0].webkitRelativePath.split("/")[0] + " · " + files.length + " files"
                  : "",
              );
            }}
          />
        </label>
        <div className="wide">
          <button>
            Import and check pages <ArrowRight />
          </button>
        </div>
      </form>
    </details>
  );
}
export default function Dashboard({
  initial,
  years,
  tab,
  resume_id,
  resume_page,
  now,
  policy_enabled,
}: Props) {
  const { data, status } = useStream("/stream", initial),
    { user } = useSession();
  const ids = new Set(data.mine),
    mine = data.batches
      .filter((b) => ids.has(b.batch_id))
      .sort((a, b) => (b.last_active_at || "").localeCompare(a.last_active_at || ""));
  const [filters, setFilters] = useState<Partial<Record<Dimension, string>>>({});
  const available = tab === "mine" ? mine : data.batches;
  const matches = (b: Summary, until = dimensions.length as number) =>
    dimensions.slice(0, until).every(([key]) => !filters[key] || String(b[key]) === filters[key]);
  const shown = available.filter((b) => matches(b));
  const resume = mine.find((b) => matches(b) && b.status === "in_review" && b.rows_left);
  const others = resume?.present.filter((email) => email !== user.email);
  const originals = new Map(initial.batches.map((b) => [b.batch_id, b]));
  return (
    <>
      <Title>Scan batches</Title>
      <div className="split">
        <div>
          <div className="kicker">U.S. Census · 1850–1950</div>
          <h1>Scan batches</h1>
        </div>
        <div className="line">
          <a className="button secondary" href="/spreadsheets">Check a spreadsheet</a>
          <a className="button secondary" href="/layouts">
            Layouts &amp; templates
          </a>
          {policy_enabled && <a href="/review-policy">Review policy experiment</a>}
          <Live status={status} />
        </div>
      </div>
      {resume && (
        <section className="panel resume split">
          <div>
            <small>Pick up where you left off.</small>
            <h2>
              {resume.name}
              {resume.batch_id === resume_id && resume_page
                ? " · Page " + resume_page + ", line " + resume.last_line
                : ""}
            </h2>
            <p>
              {resume.last_active_at && "You stopped " + ago(resume.last_active_at, now) + " · "}
              {resume.rows_left} of {resume.rows_total} rows left
            </p>
            {!!others?.length && <small>Reviewing now · {others.join(", ")}</small>}
            <Progress done={resume.rows_done} total={resume.rows_total} />
          </div>
          <a className="button" href={resumeUrl(resume)}>
            Continue reviewing <ArrowRight />
          </a>
        </section>
      )}
      {data.batches.length > 0 && (
        <>
          <nav className="tabs" aria-label="Batches">
            <a href="/?tab=mine" aria-current={tab === "mine" ? "page" : undefined}>
              My batches <span>{mine.length}</span>
            </a>
            <a href="/?tab=all" aria-current={tab === "all" ? "page" : undefined}>
              All batches <span>{data.batches.length}</span>
            </a>
          </nav>
          {available.length > 0 && (
            <div className="grid batch-filters" role="group" aria-label="Filter batches">
              {dimensions.map(([key, label], index) => {
                const options = new Map(
                  available
                    .filter((b) => matches(b, index))
                    .map(
                      (b) =>
                        [
                          String(b[key]),
                          key === "batch_id" ? b.name + " (#" + b.batch_id + ")" : String(b[key]),
                        ] as const,
                    ),
                );
                return (
                  <label key={key}>
                    {label}
                    <select
                      value={filters[key] || ""}
                      onChange={(e) => {
                        const next = { ...filters, [key]: e.target.value };
                        for (const [child] of dimensions.slice(index + 1)) delete next[child];
                        setFilters(next);
                      }}
                    >
                      <option value="">All</option>
                      {[...options]
                        .sort((a, b) => a[1].localeCompare(b[1], "en", { numeric: true }))
                        .map(([id, name]) => (
                          <option key={id} value={id}>
                            {name}
                          </option>
                        ))}
                    </select>
                  </label>
                );
              })}
              <button type="button" className="secondary" onClick={() => setFilters({})}>
                Clear filters
              </button>
            </div>
          )}
          {!!available.length && !shown.length && <p>No batches match these filters.</p>}
          {!available.length && (
            <div className="panel empty">
              <Files />
              <p>You haven’t uploaded or reviewed a batch yet.</p>
              <a href="/?tab=all">See all batches</a>
            </div>
          )}
          <div className="cards">
            {shown.map((b) => {
              const old = originals.get(b.batch_id);
              return (
                <BatchCard
                  key={b.batch_id}
                  b={b}
                  hint={old?.status === b.status ? old.hint : undefined}
                />
              );
            })}
          </div>
        </>
      )}
      <ImportPanel years={years} batches={data.batches} empty={!initial.batches.length} />
    </>
  );
}
