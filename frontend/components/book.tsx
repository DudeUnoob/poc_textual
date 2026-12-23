import { useMemo, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, FileUp, Trash2, ZoomIn, ZoomOut } from "lucide-react";
import { ask } from "./confirm";
import { Alert, useGuard, useSession } from "./ui";
import {
  download,
  exactNames,
  findHeader,
  findProblems,
  normalize,
  readProfile,
  repeated,
  rowValues,
  units,
  validVersion,
  valueOf,
  type Book,
  type Profile,
} from "../lib/workbook";

export type Batch = { id: number; name: string; when: string };
type Scan = { id: number; name: string; page: number | null; kind: string; hash: string };
type Anchor = {
  batch: number;
  scan: Scan;
  row: number;
  printed: string;
  side: string;
  line: string;
  result: string;
};
const SHOWN = 10;
const several = (n: number, one: string) => n + " " + one + (n === 1 ? "" : "s");

/** Look at one worksheet beside a scan and note which rows match. */
function Compare({
  batches,
  row,
  anchors,
  setAnchors,
}: {
  batches: Batch[];
  row: number;
  anchors: Anchor[];
  setAnchors: (next: Anchor[]) => void;
}) {
  const [batch, setBatch] = useState(0);
  const [scans, setScans] = useState<Scan[]>([]);
  const [scan, setScan] = useState<Scan>();
  const [printed, setPrinted] = useState("");
  const [side, setSide] = useState("");
  const [line, setLine] = useState("");
  const [near, setNear] = useState(false);
  const [error, setError] = useState("");
  async function choose(id: number) {
    setBatch(id);
    setScans([]);
    setScan(undefined);
    setError("");
    if (!id) return;
    const response = await fetch("/spreadsheets/scans/" + id).catch(() => null);
    if (response?.ok) setScans(await response.json());
    else setError("The scans of this batch could not be listed. Reload the page and try again.");
  }
  return (
    <details className="fold against">
      <summary>Check rows against a scan</summary>
      <div className="stack">
        <p>
          Open the scan this sheet was copied from. Check the first, middle and last rows, and both
          sides of every break in the numbering.
        </p>
        <Alert>{error}</Alert>
        <div className="line">
          <label>
            Batch
            <select value={batch} onChange={(e) => void choose(Number(e.target.value))}>
              <option value={0}>Choose a batch</option>
              {batches.map((b) => (
                <option value={b.id} key={b.id}>
                  {[b.when, b.name].filter(Boolean).join(" · ")}
                </option>
              ))}
            </select>
          </label>
          <label>
            Scan
            <select
              value={scan?.id ?? ""}
              disabled={!scans.length}
              onChange={(e) => setScan(scans.find((p) => p.id === Number(e.target.value)))}
            >
              <option value="">Choose a scan</option>
              {scans.map((p) => (
                <option key={p.id} value={p.id}>
                  {(p.page ? "Page " + p.page + " · " : "") +
                    p.name +
                    (p.kind === "census" ? "" : " · " + p.kind)}
                </option>
              ))}
            </select>
          </label>
        </div>
        {scan && (
          <>
            <div className="book-scan">
              <img
                src={"/batches/" + batch + "/pages/" + scan.id + "/layout/image"}
                alt={"Reference scan " + scan.name}
                style={{ width: near ? "260%" : "100%" }}
              />
            </div>
            <form className="line" onSubmit={(e) => e.preventDefault()}>
              <button type="button" className="secondary" onClick={() => setNear(!near)}>
                {near ? <ZoomOut /> : <ZoomIn />}
                {near ? "Fit" : "Zoom in"}
              </button>
              <label>
                Printed line, or what you matched on
                <input value={line} onChange={(e) => setLine(e.target.value)} />
              </label>
              <label className="short">
                Sheet
                <input value={printed} onChange={(e) => setPrinted(e.target.value)} />
              </label>
              <label className="short">
                Side
                <input value={side} onChange={(e) => setSide(e.target.value)} />
              </label>
              {["Match", "Mismatch"].map((result) => (
                <button
                  key={result}
                  type="button"
                  className="secondary"
                  disabled={!line.trim()}
                  onClick={() => {
                    setAnchors([...anchors, { row, scan, batch, printed, side, line, result }]);
                    setLine("");
                  }}
                >
                  {result} at row {row}
                </button>
              ))}
            </form>
          </>
        )}
        {anchors.length > 0 && (
          <ul className="anchors">
            {anchors.map((a) => (
              <li key={a.scan.id + "-" + a.row + "-" + a.line}>
                <span className={"badge " + (a.result === "Match" ? "done" : "bad")}>
                  {a.result}
                </span>
                <span>
                  {"Row " +
                    a.row +
                    " and " +
                    [a.scan.name, a.printed, a.side, a.line].filter(Boolean).join(", ")}
                </span>
                <button
                  className="plain"
                  aria-label={"Remove the note for row " + a.row}
                  onClick={() => setAnchors(anchors.filter((x) => x !== a))}
                >
                  <Trash2 />
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </details>
  );
}

export function BookEditor({
  book: b,
  file,
  fields,
  batches,
}: {
  book: Book;
  file: File;
  fields: string[];
  batches: Batch[];
}) {
  const { csrf } = useSession();
  const suggested = useMemo(() => findHeader(b, fields), [b, fields]);
  const [header, setHeader] = useState(suggested);
  const [names, setNames] = useState(() => exactNames(b, suggested, fields));
  const [unit, setUnit] = useState("Unknown");
  const [profile, setProfile] = useState("");
  const [version, setVersion] = useState(1);
  const [row, setRow] = useState(Math.min(suggested + 1, b.height));
  const [column, setColumn] = useState(0);
  const [anchors, setAnchors] = useState<Anchor[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const table = useRef<HTMLTableElement>(null);

  const headings = useMemo(() => rowValues(b, header), [b, header]);
  const { problems, numbered } = useMemo(() => findProblems(b, header, names), [b, header, names]);
  const sameHeading = repeated(headings),
    sameName = repeated(names);
  const unnamed = names.filter((n) => !n.trim()).length;
  const cell = b.rows[row]?.[column + 1];
  const first = Math.max(1, Math.min(row - 2, b.height - SHOWN + 1));
  const visible = Array.from({ length: Math.min(b.height, SHOWN) }, (_, i) => first + i);
  const saved: Profile = {
    format: "census-map-v1",
    profile,
    version,
    unit,
    headings,
    fields: names,
  };

  // Names count as kept once they are in a file, and the notes only in the file that holds both.
  const work = JSON.stringify([unit, names]),
    notes = JSON.stringify(anchors);
  const kept = useRef({ work: "", notes: "[]" });
  useGuard(
    () =>
      notes !== kept.current.notes ||
      (work !== kept.current.work &&
        work !== JSON.stringify(["Unknown", exactNames(b, header, fields)])),
  );

  const warnings = [
    b.sheets[b.sheet].state !== "visible" && "This sheet is hidden in the workbook.",
    b.filter && "A filter covers " + b.filter + ", so Excel may hide some of these rows.",
    b.hidden.length > 0 &&
      several(b.hidden.length, "hidden row") +
        " included, such as " +
        b.hidden.slice(0, 8).join(", ") +
        ".",
    b.hiddenColumns.length > 0 && several(b.hiddenColumns.length, "hidden column") + " included.",
    b.merges.length > 0 &&
      several(b.merges.length, "merged range") +
        ", such as " +
        b.merges.slice(0, 4).join(", ") +
        ". This can mean two tables or a two-row header.",
    b.formulaCount > 0 &&
      several(b.formulaCount, "formula") +
        " kept as text, " +
        b.missingCaches +
        " with no result or an error.",
    sameName.size > 0 && "Two columns share the name " + [...sameName].join(", ") + ".",
    !numbered && "No column is named Line Number, so breaks in the numbering can’t be checked.",
  ].filter(Boolean);

  function goTo(n: number) {
    if (Number.isInteger(n) && n >= 1 && n <= b.height) setRow(n);
  }
  function note(i: number) {
    if (sameName.has(normalize(names[i]))) return "Used twice";
    if (sameHeading.has(normalize(headings[i])) && !names[i]) return "Heading appears twice";
    if (names[i].trim() && !fields.includes(names[i])) return "New column";
    return b.hiddenColumns.includes(i + 1) ? "Hidden" : "";
  }
  async function load(input: File) {
    setError("");
    try {
      if (input.size > 500000) throw Error("Choose a names file under 500 KB.");
      const p = readProfile(await input.text(), headings);
      if (
        names.some(Boolean) &&
        !(await ask({
          title: "Replace the column names?",
          body: "The names from " + p.profile + " v" + p.version + " take their place.",
          action: "Replace names",
        }))
      )
        return;
      setNames(p.fields);
      setUnit(p.unit);
      kept.current.work = JSON.stringify([p.unit, p.fields]);
      setProfile(p.profile);
      setVersion(p.version);
    } catch (e) {
      setError(
        e instanceof SyntaxError
          ? "That file does not hold saved column names."
          : (e as Error).message,
      );
    }
  }
  async function excel() {
    setBusy(true);
    setError("");
    try {
      const body = new FormData();
      body.append("file", file);
      body.append("sheet", String(b.sheet));
      body.append(
        "mapping",
        JSON.stringify({
          sha256: b.sha256,
          header,
          unit,
          profile: profile + " v" + version,
          fields: names,
        }),
      );
      const response = await fetch("/spreadsheets/export", {
        method: "POST",
        body,
        headers: { "X-CSRF-Token": csrf },
      });
      if (!response.ok)
        throw Error(
          (await response.json().catch(() => null))?.detail ||
            "The file could not be prepared. Try again.",
        );
      download(await response.blob(), "unaligned-draft.xlsx");
      kept.current.work = work;
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <Alert>{error}</Alert>
      {warnings.length > 0 && (
        <ul className="flags">
          {warnings.map((w) => (
            <li key={String(w)}>{w}</li>
          ))}
        </ul>
      )}
      <div className="book-tools">
        <label>
          Headings are in row
          <select
            value={header}
            onChange={(e) => {
              const n = Number(e.target.value);
              setHeader(n);
              setNames(exactNames(b, n, fields));
              setProfile("");
              goTo(Math.min(n + 1, b.height));
            }}
          >
            {Array.from({ length: b.height }, (_, i) => (
              <option key={i} value={i + 1}>
                {i + 1 === suggested ? i + 1 + " (suggested)" : i + 1}
              </option>
            ))}
          </select>
        </label>
        <label>
          Each row is a
          <select value={unit} onChange={(e) => setUnit(e.target.value)}>
            {units.map((x) => (
              <option key={x} value={x}>
                {x === "Unknown" ? "Not sure" : x}
              </option>
            ))}
          </select>
        </label>
        <label>
          {several(problems.length, "row") + " to look at"}
          <select
            value=""
            disabled={!problems.length}
            onChange={(e) => goTo(Number(e.target.value))}
          >
            <option value="">{problems.length ? "Go to" : "None"}</option>
            {problems.map((p) => (
              <option key={p.row} value={p.row}>
                {"Row " + p.row + ", " + p.issue.toLowerCase()}
              </option>
            ))}
          </select>
        </label>
        <div className="line book-go">
          <button className="secondary" onClick={() => goTo(Math.min(header + 1, b.height))}>
            First
          </button>
          <button className="secondary" onClick={() => goTo(Math.ceil((b.height + header) / 2))}>
            Middle
          </button>
          <button className="secondary" onClick={() => goTo(b.height)}>
            Last
          </button>
          <div className="cluster">
            <button
              className="plain"
              aria-label="Previous row"
              disabled={row === 1}
              onClick={() => goTo(row - 1)}
            >
              <ChevronLeft />
            </button>
            <button
              className="plain"
              aria-label="Next row"
              disabled={row === b.height}
              onClick={() => goTo(row + 1)}
            >
              <ChevronRight />
            </button>
          </div>
        </div>
      </div>

      <div className="split book-names">
        <p>
          {unnamed
            ? names.length -
              unnamed +
              " of " +
              several(names.length, "column") +
              " named from the headings. Name the rest above their values."
            : "Every column has a name."}
        </p>
        {unnamed > 0 && (
          <button
            className="plain"
            onClick={() => {
              const inputs = [
                ...(table.current?.querySelectorAll<HTMLInputElement>("thead input") ?? []),
              ];
              const from = inputs.indexOf(document.activeElement as HTMLInputElement);
              (
                inputs.find((x, i) => i > from && !x.value) ?? inputs.find((x) => !x.value)
              )?.focus();
            }}
          >
            Next unnamed
          </button>
        )}
      </div>
      <div className="book" tabIndex={0} aria-label="Worksheet preview">
        <table ref={table}>
          <thead>
            <tr>
              <th scope="col">Row</th>
              {b.letters.map((l, i) => (
                <th scope="col" key={l} data-on={i === column}>
                  <span title={headings[i] || undefined}>
                    <b>{l}</b> {headings[i].slice(0, 80) || "No heading"}
                  </span>
                  <input
                    aria-label={"Name for column " + l}
                    maxLength={120}
                    value={names[i]}
                    list="spreadsheet-fields"
                    placeholder="Not named"
                    onFocus={() => setColumn(i)}
                    onChange={(e) => setNames(names.with(i, e.target.value))}
                  />
                  <small>{note(i)}</small>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {visible.map((n) => (
              <tr key={n} data-on={row === n} data-header={n === header}>
                <th scope="row">{n}</th>
                {b.letters.map((l, i) => (
                  <td key={l}>
                    <button
                      aria-label={l + n}
                      aria-pressed={row === n && i === column}
                      onClick={() => {
                        setRow(n);
                        setColumn(i);
                      }}
                    >
                      {valueOf(b.rows[n]?.[i + 1]).slice(0, 100)}
                    </button>
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="book-cell" role="status">
        <strong>{b.letters[column] + row}</strong>
        {cell ? (
          <>
            {" holds "}
            <span className="value">{JSON.stringify(cell[0])}</span>
            {cell[1] && (
              <>
                {", shown as "}
                <span className="value">{cell[1]}</span>
              </>
            )}
            {cell[2] && (
              <>
                {", from the formula "}
                <span className="value">{cell[2]}</span>
              </>
            )}
            <small>{" " + b.formats[cell[4]]}</small>
          </>
        ) : (
          " is empty"
        )}
        {problems.find((p) => p.row === row) && (
          <span className="badge look">{problems.find((p) => p.row === row)!.issue}</span>
        )}
      </p>
      <datalist id="spreadsheet-fields">
        {fields.map((f) => (
          <option key={f} value={f} />
        ))}
      </datalist>

      <Compare batches={batches} row={row} anchors={anchors} setAnchors={setAnchors} />

      <section className="book-out" aria-labelledby="take-away">
        <h2 id="take-away">Take it with you</h2>
        <p>
          Nothing here is saved, matched to a scan or added to the project. Download what you need
          before you leave.
        </p>
        <div className="line">
          <button disabled={busy} onClick={excel}>
            {busy ? "Preparing…" : "Spreadsheet with these names (XLSX)"}
          </button>
          <button
            className="secondary"
            disabled={busy}
            onClick={() => {
              download(
                {
                  status: "unaligned",
                  workbook: b,
                  cellOrder: ["raw", "zeroPadded", "formula", "xlsxType", "formatIndex"],
                  header,
                  profile: saved,
                  anchors,
                  problems,
                },
                "unaligned-preview.json",
              );
              kept.current = { work, notes };
            }}
          >
            Everything, with your notes (JSON)
          </button>
        </div>
        <details className="fold">
          <summary>Reuse these names on another sheet</summary>
          <div className="line">
            <label>
              Form or schedule
              <input value={profile} maxLength={120} onChange={(e) => setProfile(e.target.value)} />
            </label>
            <label className="short">
              Version
              <input
                type="number"
                min={1}
                max={9999}
                value={version}
                onChange={(e) => setVersion(Number(e.target.value))}
              />
            </label>
            <button
              className="secondary"
              disabled={!profile.trim() || !validVersion(version)}
              onClick={() => {
                download(saved, "column-profile.json");
                kept.current.work = work;
              }}
            >
              Save the names
            </button>
            <label className="button secondary file">
              <FileUp /> Load saved names
              <input
                type="file"
                accept=".json"
                aria-label="Load saved names"
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) void load(f);
                  e.target.value = "";
                }}
              />
            </label>
          </div>
        </details>
      </section>
    </>
  );
}
