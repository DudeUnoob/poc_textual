import { useEffect, useState, type KeyboardEvent } from "react";
import { ArrowRight, Check, FolderOpen, Plus, Search } from "lucide-react";
import {
  Avatar,
  Crumbs,
  Live,
  Progress,
  Title,
  Token,
  useSession,
  useStream,
} from "../components/ui";
import { useCommands, useKeysList } from "../components/command";
import { Plate } from "../components/plate";
import { ColumnNames } from "../components/columns";
import { CENSUS, placeOf, type Counts, type Described, type Known } from "../lib/types";
export { getServerSideProps } from "../lib/server";

type Summary = Counts &
  Described & {
    batch_id: number;
    name: string;
    status: "extracting" | "in_review" | "reviewed" | "not_started";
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
  known_columns: Known[];
  /** What the address asked to see, by kind of record and by year or period. */
  record: string;
  when: string;
  tab: "mine" | "all";
  resume_id?: number;
  resume_page?: number;
  now: string;
};
const count = (n: number, one: string, many = one + "s") => n + " " + (n === 1 ? one : many);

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
    if (n > 0) return count(n, unit) + " ago";
  }
  return "just now";
}

function Resume({ b, page, now }: { b: Summary; page?: number; now: string }) {
  const [strip, setStrip] = useState(!!b.last_page_id && !!b.last_line);
  const { user } = useSession();
  const others = b.present.filter((email) => email !== user.email);
  return (
    <section className="resume" aria-label="Pick up where you left off">
      {strip && (
        <a className="resume-strip" href={resumeUrl(b)} tabIndex={-1} aria-hidden="true">
          <img
            src={
              "/batches/" + b.batch_id + "/pages/" + b.last_page_id + "/crop?line=" + b.last_line
            }
            alt=""
            onError={() => setStrip(false)}
          />
          <i className="lens" />
        </a>
      )}
      <div className="resume-text">
        <div>
          <p>Pick up where you left off.</p>
          <h2>
            {b.name} {!!page && <span>{"Page " + page + ", line " + b.last_line}</span>}
          </h2>
          <p>
            {b.rows_left + " of " + b.rows_total + " rows left"}
            {b.last_active_at && ", and you stopped " + ago(b.last_active_at, now)}.
            {!!others.length && " Reviewing now: " + others.join(", ") + "."}
          </p>
        </div>
        <a className="button" href={resumeUrl(b)}>
          Continue reviewing <ArrowRight />
        </a>
      </div>
    </section>
  );
}

function BatchRow({ b, hint }: { b: Summary; hint?: string }) {
  const run = b.status === "extracting" ? b.run : null;
  const url = "/batches/" + b.batch_id,
    review = b.status === "in_review";
  const uploader = b.uploaded_by_me
    ? "Uploaded by you"
    : b.uploader_email
      ? "Uploaded by " + b.uploader_email
      : undefined;
  return (
    <li className="batch-card">
      {b.when && <span className="hang batch-when">{b.when}</span>}
      <div className="batch-name">
        <h3>
          <a href={url} data-row="">
            <span style={{ viewTransitionName: "batch-" + b.batch_id }}>{b.name}</span>
          </a>
        </h3>
        <p>
          <span title={uploader}>
            {[b.record_type, placeOf(b) || "Batch #" + b.batch_id].join(" · ")}
          </span>
          {b.my_rows_reviewed > 0 && (
            <span>{" · you reviewed " + count(b.my_rows_reviewed, "row")}</span>
          )}
        </p>
        {b.changed_fields > 0 && (
          <small className="changed">
            {"Changed by " + b.changed_by.join(", ") + " · " + count(b.changed_fields, "field")}
          </small>
        )}
      </div>
      <div className="batch-state">
        {b.status === "not_started" ? (
          <p>{hint ?? "Not started"}</p>
        ) : run ? (
          <>
            <Progress done={run.completed_pages} total={run.total_pages} />
            <p>
              {"Reading, " +
                run.completed_pages +
                " of " +
                count(run.total_pages, "page") +
                " done"}
            </p>
          </>
        ) : b.status === "reviewed" ? (
          <p className="all-done">
            <Check /> {"All " + count(b.rows_total, "row") + " done"}
          </p>
        ) : (
          <>
            <Progress done={b.rows_done} total={b.rows_total} />
            <p>
              {b.rows_done + " of " + b.rows_total + " rows done"}
              {b.deferred > 0 && " · " + b.deferred + " to come back to"}
            </p>
          </>
        )}
      </div>
      <div className="batch-go">
        {b.present.map((email) => (
          <Avatar key={email} email={email} note="is reviewing now" />
        ))}
        <a
          className="button secondary"
          href={review ? resumeUrl(b) : url}
          aria-label={(review ? "Review " : run ? "Watch " : "Open ") + "batch " + b.name}
        >
          {review ? "Review" : run ? "Watch" : "Open"} <ArrowRight />
        </a>
      </div>
    </li>
  );
}

/** Batches stand under what they need next, so the work comes before the archive. */
const stages: [Summary["status"], string][] = [
  ["in_review", "In review"],
  ["extracting", "Being read"],
  ["not_started", "Being set up"],
  ["reviewed", "Finished"],
];

/** The arrow keys walk the names, across the groups. */
function walk(e: KeyboardEvent<HTMLElement>) {
  const by = { ArrowDown: 1, ArrowUp: -1 }[e.key];
  const from = document.activeElement;
  if (!by || e.nativeEvent.isComposing || !from?.matches("[data-row], [data-search]")) return;
  const all = Array.from(document.querySelectorAll<HTMLElement>("[data-search], [data-row]"));
  const next = all[all.indexOf(from as HTMLElement) + by];
  if (!next) return;
  e.preventDefault();
  next.focus();
}

const OTHER = "";

function ImportPanel({
  empty,
  quiet,
  known,
  batches,
}: {
  empty: boolean;
  /** Something else on the page is the next thing to do. */
  quiet: boolean;
  known: Known[];
  batches: Summary[];
}) {
  const latest = [...batches].sort((a, b) => b.batch_id - a.batch_id)[0];
  const [type, setType] = useState(latest?.record_type ?? CENSUS);
  const [when, setWhen] = useState("");
  const [state, setState] = useState("");
  const [county, setCounty] = useState("");
  const [name, setName] = useState("");
  const [files, setFiles] = useState(0);
  const [named, setNamed] = useState(false);
  const census = type === CENSUS;
  const types = [CENSUS, ...new Set(batches.map((b) => b.record_type).filter((t) => t !== CENSUS))];
  const local = batches.filter((b) => b.state === state);
  const near = local.filter((b) => b.county === county && b.when === when);
  const columns = known.find((k) => k.record && k.name === type)?.columns;
  const options = (id: string, values: string[]) => (
    <datalist id={id}>
      {[...new Set(values)]
        .filter(Boolean)
        .sort()
        .map((value) => (
          <option key={value} value={value} />
        ))}
    </datalist>
  );
  const place = (
    label: string,
    field: string,
    list: string,
    limit: number,
    hint: string,
    values: string[],
    change?: (value: string) => void,
  ) => (
    <label>
      {label}
      <input
        name={field}
        list={list}
        maxLength={limit}
        placeholder={census ? hint : "Optional"}
        required={census}
        onChange={(e) => change?.(e.target.value)}
      />
      {options(list, values)}
    </label>
  );
  return (
    <details className="import" open={empty}>
      <summary className={"button" + (empty || quiet ? " secondary" : "")}>
        <Plus /> Import scans
      </summary>
      <form method="post" action="/batches" encType="multipart/form-data">
        <Token />
        <label className="drop">
          <FolderOpen />
          <span>
            {files ? count(files, "file") + " chosen" : "Choose a folder of scans"}
            <small>Any form, register or table. You check the pages before anything is read.</small>
          </span>
          <input
            type="file"
            name="files"
            required
            multiple
            {...{ webkitdirectory: "" }}
            accept="image/*,.tif,.tiff"
            onChange={(e) => {
              const chosen = e.target.files;
              setFiles(chosen?.length ?? 0);
              if (chosen?.length && !named)
                setName(chosen[0].webkitRelativePath.split("/")[0].replaceAll("_", " "));
            }}
          />
        </label>
        <div className="grid pair">
          <label>
            Batch name
            <input
              name="name"
              value={name}
              maxLength={200}
              placeholder="Taken from the folder"
              required
              onChange={(e) => {
                setName(e.target.value);
                setNamed(!!e.target.value);
              }}
            />
          </label>
          <label>
            Kind of record
            <select
              name={type === OTHER ? undefined : "record_type"}
              value={type}
              onChange={(e) => setType(e.target.value)}
            >
              {types.map((t) => (
                <option key={t}>{t}</option>
              ))}
              <option value={OTHER}>Something else</option>
            </select>
          </label>
          {type === OTHER && (
            <label className="wide">
              What is it called?
              <input
                name="record_type"
                maxLength={80}
                placeholder="Passenger list, parish register, invoice"
                required
                autoFocus
              />
            </label>
          )}
        </div>
        <div className="grid" key={census ? "census" : "other"}>
          {census ? (
            <label>
              Census year
              <input
                name="census_year"
                inputMode="numeric"
                pattern="(1[789]|20)[0-9][0-9]"
                title="Four digits, such as 1950"
                maxLength={4}
                placeholder="1950"
                required
                onChange={(e) => setWhen(e.target.value)}
              />
            </label>
          ) : (
            <label>
              Date or period
              <input name="period" maxLength={40} placeholder="Optional" />
            </label>
          )}
          {place(
            census ? "State" : "Region",
            "state",
            "states",
            80,
            "Texas",
            batches.map((b) => b.state),
            setState,
          )}
          {place(
            census ? "County" : "Place",
            "county",
            "counties",
            120,
            "Bastrop",
            local.map((b) => b.county),
            setCounty,
          )}
          {place(
            census ? "Enumeration district" : "Volume or section",
            "enumeration_district",
            "districts",
            80,
            "District or precinct",
            near.map((b) => b.enumeration_district),
          )}
        </div>
        <details className="fold" key={"columns-" + type} open={!census}>
          <summary>{census ? "Columns (known for 1850 to 1950)" : "Columns"}</summary>
          <ColumnNames known={known} start={census ? [] : columns} />
        </details>
        <details className="fold">
          <summary>Source and cleaned spreadsheet (optional)</summary>
          <div className="grid">
            <label>
              Source reference
              <input name="source_reference" placeholder="Collection ID or source" />
            </label>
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
                placeholder="Blank if unknown"
              />
            </label>
          </div>
        </details>
        <div>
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
  known_columns,
  record,
  when,
  tab,
  resume_id,
  resume_page,
  now,
  policy_enabled,
}: Props) {
  const { data, status } = useStream("/stream", initial);
  const ids = new Set(data.mine),
    mine = data.batches
      .filter((b) => ids.has(b.batch_id))
      .sort((a, b) => (b.last_active_at || "").localeCompare(a.last_active_at || ""));
  const [query, find] = useState("");
  // The search stays in the address, so Back returns to the same short list.
  const { visit } = useSession();
  useEffect(() => find(new URLSearchParams(location.search).get("q") ?? ""), [visit]);
  function setQuery(q: string) {
    find(q);
    const url = new URL(location.href);
    if (q) url.searchParams.set("q", q);
    else url.searchParams.delete("q");
    history.replaceState(history.state, "", url);
  }
  const inKind = (b: Summary) =>
    (!record || b.record_type === record) && (!when || b.when === when);
  const own = mine.filter(inKind),
    every = data.batches.filter(inKind);
  const available = tab === "mine" ? own : every;
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  const shown = available.filter((b) => {
    const text = [
      b.name,
      b.county,
      b.state,
      b.enumeration_district,
      b.record_type,
      b.when,
      "#" + b.batch_id,
    ]
      .join(" ")
      .toLowerCase();
    return words.every((word) => text.includes(word));
  });
  const resume = mine.find((b) => b.status === "in_review" && b.rows_left);
  const originals = new Map(initial.batches.map((b) => [b.batch_id, b]));
  const none = !data.batches.length;
  useKeysList("On this page", [
    ["Walk the batches", "↑ ↓"],
    ["Open the batch", "Enter"],
  ]);
  useCommands([
    ...(resume
      ? [
          {
            id: "resume",
            name: "Continue reviewing " + resume.name,
            hint: resume.rows_left + " rows left",
            icon: <ArrowRight />,
            href: resumeUrl(resume),
          },
        ]
      : []),
    {
      id: "import",
      name: "Import scans",
      icon: <Plus />,
      run: () => {
        const panel = document.querySelector<HTMLDetailsElement>(".import");
        if (!panel) return;
        panel.open = true;
        panel.querySelector<HTMLElement>("input[type=file]")?.focus();
      },
    },
  ]);
  // One address for each kind and period, so the menu, the filter and a shared link agree.
  const address = (to: Partial<Record<"tab" | "record" | "when" | "q", string>>) =>
    "/?" +
    new URLSearchParams(
      Object.entries({ tab, record, when, q: query, ...to }).filter(([, value]) => value),
    );
  const types = [...new Set(data.batches.map((b) => b.record_type))].sort();
  const periods = (type: string) =>
    [...new Set(data.batches.filter((b) => b.record_type === type).map((b) => b.when))]
      .filter(Boolean)
      .sort();
  return (
    <div onKeyDown={walk}>
      <Title>Batches</Title>
      {record && <Crumbs />}
      <div className="page-top">
        <div className="head">
          <div>
            <h1>
              {none
                ? "Start with a folder of scans"
                : [record, when].filter(Boolean).join(" · ") || "Batches"}
            </h1>
            {none && (
              <p>
                Bring in any form, register or table. You check the page order, a model reads it,
                and you review the rows.
              </p>
            )}
          </div>
          {!none && <Live status={status} />}
        </div>
        <ImportPanel
          known={known_columns}
          batches={initial.batches}
          empty={!initial.batches.length}
          quiet={!!resume}
        />
      </div>
      {resume && (
        <Resume
          b={resume}
          page={resume.batch_id === resume_id ? resume_page : undefined}
          now={now}
        />
      )}
      {!none && (
        <>
          <div className="finders">
            <nav className="switch" aria-label="Whose batches">
              <a href={address({ tab: "mine" })} aria-current={tab === "mine" ? "page" : undefined}>
                My batches <span>{own.length}</span>
              </a>
              <a href={address({ tab: "all" })} aria-current={tab === "all" ? "page" : undefined}>
                All batches <span>{every.length}</span>
              </a>
            </nav>
            {(types.length > 1 || periods(types[0]).length > 1) && (
              <select
                value={address({})}
                aria-label="Kind of record"
                onChange={(e) => location.assign(e.target.value)}
              >
                <option value={address({ record: "", when: "" })}>All records</option>
                {types.flatMap((type) =>
                  ["", ...periods(type)].map((period) => (
                    <option key={type + period} value={address({ record: type, when: period })}>
                      {[type, period].filter(Boolean).join(" · ")}
                    </option>
                  )),
                )}
              </select>
            )}
            <label className="search">
              <Search />
              <span className="sr">Find a batch</span>
              <input
                type="search"
                value={query}
                placeholder="Find a batch"
                data-search=""
                onChange={(e) => setQuery(e.target.value)}
              />
            </label>
          </div>
          {!available.length ? (
            <section className="blank">
              <Plate scene="empty" />
              <h2>You haven’t uploaded or reviewed a batch yet.</h2>
              <p>Import scans to start one, or help with a batch somebody else started.</p>
              <a className="button secondary" href={address({ tab: "all" })}>
                See all batches
              </a>
            </section>
          ) : !shown.length ? (
            <section className="blank">
              <Plate scene="lost" />
              <h2>No batch matches that.</h2>
              <p>Search looks at names, places, years, kinds of record and batch numbers.</p>
              <a className="button secondary" href={address({ record: "", when: "", q: "" })}>
                Clear filters
              </a>
            </section>
          ) : (
            stages.map(([stage, title]) => {
              const group = shown.filter((b) => b.status === stage);
              return (
                group.length > 0 && (
                  <section key={stage} className="stage" aria-labelledby={"stage-" + stage}>
                    <h2 id={"stage-" + stage}>
                      {title} <span>{group.length}</span>
                    </h2>
                    <ul className="batches">
                      {group.map((b) => {
                        const old = originals.get(b.batch_id);
                        return (
                          <BatchRow
                            key={b.batch_id}
                            b={b}
                            hint={old?.status === b.status ? old.hint : undefined}
                          />
                        );
                      })}
                    </ul>
                  </section>
                )
              );
            })
          )}
        </>
      )}
      {policy_enabled && (
        <p className="aside">
          <a href="/review-policy">How accurate are the readings?</a>
        </p>
      )}
    </div>
  );
}
