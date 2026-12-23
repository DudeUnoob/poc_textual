import { useState, type ReactNode } from "react";
import { FileSpreadsheet } from "lucide-react";
import { useSession } from "./ui";
import { send } from "../lib/send";
import { findHeader, rowValues, type Book } from "../lib/workbook";
import type { Known } from "../lib/types";

const listed = (text: string) =>
  text
    .split(/[\t\r\n]+/)
    .map((name) => name.trim())
    .filter(Boolean);

/** The heading row as it will stand in the spreadsheet. */
export function Headings({ columns }: { columns: string[] }) {
  return (
    <ol className="headings" tabIndex={0} aria-label="Columns in order">
      {columns.map((name, i) => (
        <li key={i + name}>{name}</li>
      ))}
    </ol>
  );
}

/** Name the columns: type them, paste a heading row, or take them from a workbook or template. */
export function ColumnNames({
  known,
  start = [],
  children,
}: {
  known: Known[];
  start?: string[];
  children?: ReactNode;
}) {
  const { csrf } = useSession();
  const [text, setText] = useState(start.join("\n"));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const columns = listed(text);
  async function read(file?: File) {
    if (!file) return;
    setBusy(true);
    setError("");
    try {
      const body = new FormData();
      body.append("file", file);
      body.append("sheet", "-1");
      const book = await send<Book>("/spreadsheets/preview", csrf, body);
      const names = known.flatMap((k) => k.columns);
      const found = rowValues(book, findHeader(book, names)).filter((name) => name.trim());
      if (!found.length) throw Error("No heading row was found in that workbook.");
      setText(found.map((name) => name.trim().replace(/\s+/g, " ")).join("\n"));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const group = (label: string, record: boolean) => {
    const items = known.map((k, i) => ({ ...k, i })).filter((k) => k.record === record);
    return (
      items.length > 0 && (
        <optgroup label={label}>
          {items.map((k) => (
            <option key={k.i} value={k.i}>
              {k.name + " (" + k.columns.length + ")"}
            </option>
          ))}
        </optgroup>
      )
    );
  };
  return (
    <div className="columns">
      <label>
        Columns to read
        <textarea
          name="columns"
          rows={6}
          value={text}
          spellCheck={false}
          placeholder={"Surname\nGiven name\nAge"}
          onChange={(e) => setText(e.target.value.replace(/\t/g, "\n"))}
        />
        <small>One on each line, or paste the heading row from Excel.</small>
      </label>
      <div className="line">
        <label className="button secondary file" aria-busy={busy}>
          <FileSpreadsheet />
          {busy ? "Reading…" : "Take from a spreadsheet"}
          <input
            type="file"
            accept=".xlsx"
            disabled={busy}
            aria-label="Take the columns from a spreadsheet"
            onChange={(e) => {
              void read(e.target.files?.[0]);
              e.target.value = "";
            }}
          />
        </label>
        {known.length > 0 && (
          <select
            value=""
            aria-label="Use columns you already have"
            onChange={(e) => setText(known[Number(e.target.value)].columns.join("\n"))}
          >
            <option value="" disabled>
              Use columns you already have
            </option>
            {group("Last used", true)}
            {group("Templates", false)}
          </select>
        )}
        {children}
      </div>
      {error && (
        <p role="alert" className="wrong">
          {error}
        </p>
      )}
      {columns.length > 0 && <Headings columns={columns} />}
    </div>
  );
}
