import { useMemo, useState } from "react";
import { Alert, Back, Title, useSession } from "../components/ui";
import s from "../styles/spreadsheets.module.css";
export { getServerSideProps } from "../lib/server";

type Cell = [string | null, string | null, string | null, string, number];
type Book = {
  filename: string;
  sha256: string;
  sheets: { name: string; state: string }[];
  sheet: number;
  rows: Record<number, Record<number, Cell>>;
  letters: string[];
  height: number;
  width: number;
  hidden: number[];
  hiddenColumns: number[];
  filter: string | null;
  merges: string[];
  formats: string[];
  formulaCount: number;
  missingCaches: number;
};
type Batch = { id: number; name: string; year: number };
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
type Props = { fields: string[]; batches: Batch[] };
const units = ["Unknown", "Person", "Household", "Dwelling", "Continuation", "Summary"];
const normalize = (s: string) => s.toLowerCase().trim().replace(/\s+/g, " ");
const value = (cell?: Cell) => cell?.[2] ?? cell?.[1] ?? cell?.[0] ?? "";
const source = (b: Book, n: number) => b.letters.map((_, i) => value(b.rows[n]?.[i + 1]));
const shared = (values: string[]) => {
  const seen = new Set<string>(),
    dups = new Set<string>();
  for (const v of values.map(normalize)) {
    if (v && seen.has(v)) dups.add(v);
    seen.add(v);
  }
  return dups;
};
function saveBlob(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 30000);
}
function saveJson(data: unknown, name: string) {
  saveBlob(new Blob([JSON.stringify(data)], { type: "application/json" }), name + ".json");
}

function suggestHeader(b: Book, fields: string[]) {
  const known = new Set(fields.map(normalize));
  const score = (n: number) =>
    source(b, n).reduce((a, h) => a + (known.has(normalize(h)) ? 6 : /[a-z]/i.test(h) ? 1 : 0), 0);
  let best = 1,
    peak = -1;
  for (let n = 1; n <= Math.min(30, b.height); n++) {
    const v = score(n);
    if (v > peak) {
      best = n;
      peak = v;
    }
  }
  return best;
}

function analyze(b: Book, header: number, map: string[]) {
  const problems: { row: number; issue: string }[] = [];
  const labels = source(b, header);
  const line = map.findIndex((m) => normalize(m) === "line number");
  const hasLine = line >= 0 && map.filter((m) => normalize(m) === "line number").length === 1;
  const seen = new Map<number, number>();
  let last: number | undefined;
  const examples = labels.map(() => [] as string[]);
  const hidden = new Set(b.hidden);
  for (let n = header + 1; n <= b.height; n++) {
    const values = source(b, n),
      nonempty = values.filter((v) => v.trim());
    const issues: string[] = [];
    if (hidden.has(n)) issues.push("Hidden");
    if (!nonempty.length) issues.push("Blank or table break");
    else if (values.every((v, i) => v === labels[i])) issues.push("Repeated header");
    else if (nonempty.slice(0, 2).some((v) => /^(?:grand )?(?:total|subtotal|summary)\b/i.test(v)))
      issues.push("Possible total");
    else {
      values.forEach((v, i) => {
        if (v && examples[i].length < 3 && !examples[i].includes(v)) examples[i].push(v);
      });
      if (hasLine) {
        const label = values[line].trim();
        if (!/^\d{1,6}$/.test(label)) issues.push("Missing or unclear printed line");
        else {
          const num = Number(label);
          if (last !== undefined && num <= last) issues.push("Line restarts or repeats");
          else if (last !== undefined && num !== last + 1) issues.push("Gap in printed lines");
          if (seen.has(num)) issues.push("Line also on row " + seen.get(num));
          seen.set(num, n);
          last = num;
        }
      }
      if (values.some((v) => v.includes("\n"))) issues.push("Multiple lines in one cell");
    }
    if (Object.values(b.rows[n] ?? {}).some((c) => c[2] !== null)) issues.push("Formula");
    if (issues.length) problems.push({ row: n, issue: issues.join(" · ") });
  }
  return { problems, examples, hasLine };
}

function Sheet({
  book: b,
  file,
  fields,
  batches,
  csrf,
}: { book: Book; file: File; csrf: string } & Props) {
  const suggested = useMemo(() => suggestHeader(b, fields), [b, fields]);
  const [header, setHeader] = useState(suggested);
  const [unit, setUnit] = useState("Unknown");
  const [profile, setProfile] = useState("");
  const [version, setVersion] = useState(1);
  const headings = useMemo(() => source(b, header), [b, header]);
  const duplicate = shared(headings);
  const suggestions = headings.map((h, i) =>
    !duplicate.has(normalize(h)) && !b.rows[header]?.[i + 1]?.[2]
      ? (fields.find((f) => normalize(f) === normalize(h)) ?? "")
      : "",
  );
  const [map, setMap] = useState<string[]>(() => headings.map(() => ""));
  const [row, setRow] = useState(Math.min(header + 1, b.height));
  const [column, setColumn] = useState(0);
  const [batch, setBatch] = useState(0);
  const [scans, setScans] = useState<Scan[]>([]);
  const [scan, setScan] = useState<Scan>();
  const [anchors, setAnchors] = useState<Anchor[]>([]);
  const [printed, setPrinted] = useState("");
  const [side, setSide] = useState("");
  const [line, setLine] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [zoom, setZoom] = useState(false);
  const { problems, examples, hasLine } = useMemo(() => analyze(b, header, map), [b, header, map]);
  const selection = b.rows[row]?.[column + 1];
  const conflicts = shared(map),
    unmapped = map.filter((m) => !m.trim()).length;
  const extension = map.filter((m) => m.trim() && !fields.includes(m)).length;
  const visibleRows = Array.from(
    { length: Math.min(b.height, 5) },
    (_, i) => Math.max(1, Math.min(row - 2, b.height - 4)) + i,
  );
  const profileData = { format: "census-map-v1", profile, version, unit, headings, fields: map };
  const mapping = {
    sha256: b.sha256,
    header,
    unit,
    profile: profile + " v" + version,
    fields: map,
  };
  const selectRow = (n: number) => {
    if (Number.isInteger(n) && n > 0 && n <= b.height) {
      setRow(n);
      setLine("");
    }
  };
  const message = (e: unknown) => setError((e as Error).message);

  async function loadProfile(input: File) {
    setError("");
    try {
      if (input.size > 500000) throw Error("Select a smaller mapping file.");
      const p = JSON.parse(await input.text());
      if (
        p?.format !== "census-map-v1" ||
        JSON.stringify(p.headings) !== JSON.stringify(headings) ||
        !units.includes(p.unit) ||
        typeof p.profile !== "string" ||
        p.profile.length > 120 ||
        !Number.isInteger(p.version) ||
        p.version < 1 ||
        p.version > 9999 ||
        !Array.isArray(p.fields) ||
        p.fields.length !== b.width ||
        p.fields.some((x: unknown) => typeof x !== "string" || x.length > 120)
      )
        throw Error(
          "Check the version, header spelling, column order and number of fields. This profile cannot be applied.",
        );
      if (
        window.confirm(
          "Use " +
            p.profile +
            " v" +
            p.version +
            " for this sheet? This replaces the current draft mapping.",
        )
      ) {
        setMap(p.fields);
        setUnit(p.unit);
        setProfile(p.profile);
        setVersion(p.version);
      }
    } catch (e) {
      message(e);
    }
  }
  async function chooseBatch(id: number) {
    setError("");
    setBatch(id);
    setScans([]);
    setScan(undefined);
    setPrinted("");
    setSide("");
    setLine("");
    if (!id) return;
    setBusy(true);
    try {
      const res = await fetch("/spreadsheets/scans/" + id);
      if (!res.ok) throw Error("Could not list scans. Check your session.");
      setScans(await res.json());
    } catch (e) {
      message(e);
    } finally {
      setBusy(false);
    }
  }
  async function excel() {
    setBusy(true);
    setError("");
    try {
      const data = new FormData();
      data.append("file", file);
      data.append("sheet", String(b.sheet));
      data.append("mapping", JSON.stringify(mapping));
      const res = await fetch("/spreadsheets/export", {
        method: "POST",
        body: data,
        headers: { "X-CSRF-Token": csrf },
      });
      if (!res.ok)
        throw Error(
          (await res.json().catch(() => null))?.detail || "Could not prepare this draft.",
        );
      saveBlob(await res.blob(), "unaligned-draft.xlsx");
    } catch (e) {
      message(e);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <section className={s.panel}>
        <h2>Check the source</h2>
        <p>
          {b.height} worksheet rows · {b.height - b.hidden.length} visible · {b.hidden.length}{" "}
          hidden · {b.width} columns · {b.hiddenColumns.length} hidden
        </p>
        <p>
          {b.filter
            ? "Filter range " + b.filter + ". Excel may hide rows by filter or by hand."
            : "No sheet filter recorded."}{" "}
          Hidden cells are included.
        </p>
        <div className={s.alerts}>
          {b.sheets[b.sheet].state !== "visible" && <div>This sheet is hidden.</div>}
          {b.merges.length > 0 && (
            <div>
              {b.merges.length} merged ranges including {b.merges.slice(0, 4).join(", ")}. Check for
              multiple tables or header levels.
            </div>
          )}
          {b.formulaCount > 0 && (
            <div>
              {b.formulaCount} formulas · {b.missingCaches} with missing or error results. Cached
              values can be stale. Formulas stay as text.
            </div>
          )}
          {b.hidden.length > 0 && <div>Hidden rows include {b.hidden.slice(0, 8).join(", ")}.</div>}
        </div>
        <div className={s.controls}>
          <label>
            Header row · suggested {suggested}
            <select
              value={header}
              onChange={(e) => {
                const n = Number(e.target.value);
                if (
                  map.some(Boolean) &&
                  !window.confirm("Changing the header clears the draft field mappings.")
                )
                  return;
                setHeader(n);
                setMap(headings.map(() => ""));
                setProfile("");
                selectRow(n);
              }}
            >
              {Array.from({ length: b.height }, (_, i) => (
                <option key={i} value={i + 1}>
                  {i + 1}
                </option>
              ))}
            </select>
          </label>
          <label>
            One row represents
            <select value={unit} onChange={(e) => setUnit(e.target.value)}>
              {units.map((x) => (
                <option key={x}>{x}</option>
              ))}
            </select>
          </label>
          <label>
            Inspect row
            <input
              key={row}
              type="number"
              min={1}
              max={b.height}
              defaultValue={row}
              onBlur={(e) => {
                selectRow(+e.target.value);
                e.target.value = String(row);
              }}
              onKeyDown={(e) => {
                if (e.key === "Enter") e.currentTarget.blur();
              }}
            />
          </label>
          <button className="secondary" onClick={() => selectRow(header)}>
            Header
          </button>
          <button className="secondary" onClick={() => selectRow(header + 1)}>
            First
          </button>
          <button
            className="secondary"
            onClick={() => selectRow(Math.ceil((b.height + header) / 2))}
          >
            Middle
          </button>
          <button className="secondary" onClick={() => selectRow(b.height)}>
            Last
          </button>
        </div>
        <div className={scan ? s.split : ""}>
          <div>
            <div className={s.scroll}>
              <table>
                <thead>
                  <tr>
                    <th>Row</th>
                    {b.letters.map((l, i) => (
                      <th key={l}>
                        {l}
                        {b.hiddenColumns.includes(i + 1) ? " · Hidden" : ""}
                        <br />
                        {headings[i].slice(0, 80) || "—"}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {visibleRows.map((n) => (
                    <tr key={n} data-active={row === n}>
                      <th>
                        {n}
                        {b.hidden.includes(n) ? " · Hidden" : ""}
                      </th>
                      {b.letters.map((l, i) => (
                        <td key={l}>
                          <button
                            aria-label={l + n}
                            aria-pressed={row === n && i === column}
                            onClick={() => {
                              selectRow(n);
                              setColumn(i);
                            }}
                          >
                            {value(b.rows[n]?.[i + 1]).slice(0, 100) || "—"}
                          </button>
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className={s.info}>
              <strong>
                {b.letters[column]}
                {row} · {selection ? b.formats[selection[4]] : "No stored cell"}
              </strong>
              <p>Original value {JSON.stringify(selection?.[0] ?? null)}</p>
              {selection?.[1] && <p>With zero padding {selection[1]}</p>}
              {selection?.[2] && <p>Formula {selection[2]}</p>}
              <small>
                Only simple zero masks are rendered. Other numbers and dates show stored values.
              </small>
            </div>
          </div>
          {scan && (
            <div className={s.scan}>
              <button className="secondary" onClick={() => setZoom(!zoom)}>
                {zoom ? "Fit width" : "Enlarge scan"}
              </button>
              <div>
                <img
                  src={"/batches/" + batch + "/pages/" + scan.id + "/layout/image"}
                  alt={"Reference scan " + scan.name}
                  style={{ width: zoom ? "300%" : "100%" }}
                />
              </div>
            </div>
          )}
        </div>
        <div className={s.controls}>
          <button className="secondary" disabled={row === 1} onClick={() => selectRow(row - 1)}>
            Previous row
          </button>
          <button
            className="secondary"
            disabled={row === b.height}
            onClick={() => selectRow(row + 1)}
          >
            Next row
          </button>
          <label>
            Review {problems.length} flagged rows
            <select value="" onChange={(e) => selectRow(Number(e.target.value))}>
              <option value="">Jump to an issue</option>
              {problems.map((p) => (
                <option key={p.row} value={p.row}>
                  Row {p.row} · {p.issue}
                </option>
              ))}
            </select>
          </label>
        </div>
        <p>{problems.find((p) => p.row === row)?.issue}</p>
        <details>
          <summary>Compare a scan and record a manual anchor</summary>
          <p>
            Inspect the first, middle and last rows, plus both sides of each break. Use dwelling and
            family numbers when printed lines are missing. A mismatch requires another check.
            Nothing is aligned automatically.
          </p>
          <div className={s.controls}>
            <label>
              Batch
              <select
                disabled={busy}
                value={batch}
                onChange={(e) => chooseBatch(Number(e.target.value))}
              >
                <option value={0}>Choose batch</option>
                {batches.map((b) => (
                  <option value={b.id} key={b.id}>
                    {b.year} · {b.name} #{b.id}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Scan in upload order
              <select
                value={scan?.id ?? ""}
                onChange={(e) => {
                  setScan(scans.find((p) => p.id === Number(e.target.value)));
                  setPrinted("");
                  setSide("");
                  setLine("");
                }}
              >
                <option value="">Choose scan</option>
                {scans.map((p, i) => (
                  <option key={p.id} value={p.id}>
                    {i + 1}. {p.name} · {p.kind} · page {p.page ?? "unassigned"}
                  </option>
                ))}
              </select>
            </label>
          </div>
          {scan && (
            <div className={s.controls}>
              <label>
                Printed sheet
                <input value={printed} onChange={(e) => setPrinted(e.target.value)} />
              </label>
              <label>
                Side
                <input value={side} onChange={(e) => setSide(e.target.value)} />
              </label>
              <label>
                Printed line or other evidence
                <input value={line} onChange={(e) => setLine(e.target.value)} />
              </label>
              {["Match", "Mismatch"].map((result) => (
                <button
                  key={result}
                  disabled={!line.trim()}
                  className="secondary"
                  onClick={() =>
                    setAnchors([...anchors, { row, scan, batch, printed, side, line, result }])
                  }
                >
                  {result} at row {row}
                </button>
              ))}
            </div>
          )}
          {anchors.map((a, i) => (
            <p key={i}>
              {a.result} · Row {a.row} · {a.scan.name} · {a.printed} {a.side} · {a.line}{" "}
              <button className="plain" onClick={() => setAnchors(anchors.filter((x) => x !== a))}>
                Remove
              </button>
            </p>
          ))}
        </details>
      </section>

      <section className={s.panel}>
        <h2>Propose field mappings</h2>
        <p>
          {unmapped} unmapped · {extension} custom fields pending approval · {conflicts.size}{" "}
          conflicting targets · {duplicate.size} duplicate headings
        </p>
        <p>
          {!hasLine
            ? "No unique printed line mapping. Keep the original order and use manual anchors."
            : "Line resets and gaps are flagged for manual decisions."}{" "}
          Inspect repeated headers and rows containing multiple people.
        </p>
        <div className={s.controls}>
          <button
            className="secondary"
            onClick={() => setMap(map.map((m, i) => m || suggestions[i]))}
          >
            Fill blank mappings with exact matches
          </button>
          <label>
            Load a saved mapping
            <input
              type="file"
              accept=".json"
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) void loadProfile(f);
                e.target.value = "";
              }}
            />
          </label>
        </div>
        <datalist id="spreadsheet-fields">
          {fields.map((f) => (
            <option key={f} value={f} />
          ))}
        </datalist>
        <div className={s.scroll}>
          <table>
            <thead>
              <tr>
                <th>Source heading</th>
                <th>Sample</th>
                <th>Suggestion</th>
                <th>Proposed field</th>
              </tr>
            </thead>
            <tbody>
              {b.letters.map((l, i) => (
                <tr key={l}>
                  <td>
                    <strong>
                      {l} · {headings[i].slice(0, 150) || "Blank heading"}
                    </strong>
                    {b.hiddenColumns.includes(i + 1) && <p>Hidden</p>}
                    {duplicate.has(normalize(headings[i])) && <p>Duplicate heading</p>}
                  </td>
                  <td>{examples[i].map((x) => x.slice(0, 60)).join(" · ")}</td>
                  <td>{suggestions[i] ? "Exact header · " + suggestions[i] : "Manual decision"}</td>
                  <td>
                    <input
                      aria-label={"Map column " + l}
                      maxLength={120}
                      value={map[i]}
                      list="spreadsheet-fields"
                      placeholder="Unmapped"
                      onChange={(e) => setMap(map.map((m, j) => (i === j ? e.target.value : m)))}
                    />
                    {conflicts.has(normalize(map[i])) && <p>Conflicting target</p>}
                    {map[i] && !fields.includes(map[i]) && <p>Pending extension</p>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
      <section className={s.panel}>
        <h2>Download an unaligned draft</h2>
        <p>
          Use a separate mapping for each schedule. Profiles contain literal headings, column order,
          row type and proposed fields. No rows are matched, converted or imported.
        </p>
        <div className={s.controls}>
          <label>
            Form or schedule
            <input value={profile} maxLength={120} onChange={(e) => setProfile(e.target.value)} />
          </label>
          <label>
            Mapping version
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
            disabled={
              !profile.trim() || !Number.isInteger(version) || version < 1 || version > 9999
            }
            onClick={() => saveJson(profileData, "column-profile")}
          >
            Download mapping
          </button>
        </div>
        <div className={s.controls}>
          <button
            disabled={busy}
            onClick={() =>
              saveJson(
                {
                  status: "unaligned",
                  workbook: b,
                  cellOrder: ["raw", "zeroPadded", "formula", "xlsxType", "formatIndex"],
                  header,
                  profile: profileData,
                  anchors,
                  problems,
                },
                "unaligned-preview",
              )
            }
          >
            Download source &amp; decisions (JSON)
          </button>
          <button disabled={busy} className="secondary" onClick={excel}>
            {busy ? "Working…" : "Download text draft (XLSX)"}
          </button>
        </div>
        <p>
          The JSON includes hidden data, source coordinates, formulas, cached values and anchors.
          The workbook contains the mapping and a literal-text copy of the selected sheet. It is
          reopened and checked before download.
        </p>
        <Alert>{error}</Alert>
      </section>
    </>
  );
}

export default function Spreadsheets(props: Props) {
  const { csrf } = useSession();
  const [current, setCurrent] = useState<{ file: File; book: Book }>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const b = current?.book;
  async function preview(file: File, sheet = -1) {
    if (
      current &&
      !window.confirm(
        "Replace this preview? Download any mapping and anchor decisions you need before switching.",
      )
    )
      return;
    setBusy(true);
    setError("");
    try {
      if (file.size > 12 * 1024 * 1024) throw Error("Choose an XLSX workbook up to 12 MB.");
      const body = new FormData();
      body.append("file", file);
      body.append("sheet", String(sheet));
      const res = await fetch("/spreadsheets/preview", {
        method: "POST",
        body,
        headers: { "X-CSRF-Token": csrf },
      });
      const book = await res.json().catch(() => null);
      if (!res.ok || !book)
        throw Error(book?.detail || "Could not preview this workbook. Check your session.");
      setCurrent({ file, book });
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className={s.root}>
      <Title>Spreadsheet preview</Title>
      <Back />
      <div className="kicker">Local intake</div>
      <h1>Spreadsheet preview</h1>
      <p>
        Check one worksheet at a time. Changes stay in this tab until downloaded. No model calls or
        database changes.
      </p>
      <div className={s.controls}>
        <label>
          Choose a workbook · .xlsx up to 12 MB
          <input
            type="file"
            accept=".xlsx"
            disabled={busy}
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) void preview(f);
              e.target.value = "";
            }}
          />
        </label>
        {b && current && (
          <label>
            Worksheet
            <select
              value={b.sheet}
              disabled={busy}
              onChange={(e) => preview(current.file, +e.target.value)}
            >
              {b.sheets.map((sheet, i) => (
                <option key={i} value={i}>
                  {sheet.name} · {sheet.state}
                </option>
              ))}
            </select>
          </label>
        )}
      </div>
      {busy && <p role="status">Reading the workbook…</p>}
      <Alert>{error}</Alert>
      {current && b && (
        <>
          <strong>
            {b.filename} · {b.sheets.length} sheets ·{" "}
            {b.sheets.filter((sh) => sh.state !== "visible").length} hidden
          </strong>
          <p>SHA-256 · {b.sha256}</p>
          {b.height > 0 && b.width > 0 ? (
            <Sheet
              key={b.sha256 + "-" + b.sheet}
              {...props}
              csrf={csrf}
              book={b}
              file={current.file}
            />
          ) : (
            <Alert>This worksheet is empty. Choose another sheet.</Alert>
          )}
        </>
      )}
    </div>
  );
}
