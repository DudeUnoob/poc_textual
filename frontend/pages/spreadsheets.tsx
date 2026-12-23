import { useState } from "react";
import { FileSpreadsheet, FileUp } from "lucide-react";
import { Alert, Title, useSession } from "../components/ui";
import { BookEditor, type Batch } from "../components/book";
import { ask } from "../components/confirm";
import { send } from "../lib/send";
import type { Book } from "../lib/workbook";
export { getServerSideProps } from "../lib/server";

const MAX_MB = 12;

export default function Spreadsheets({ fields, batches }: { fields: string[]; batches: Batch[] }) {
  const { csrf } = useSession();
  const [open, setOpen] = useState<{ file: File; book: Book }>();
  const [busy, setBusy] = useState(false);
  const [over, setOver] = useState(false);
  const [error, setError] = useState("");
  const b = open?.book;
  async function read(file?: File, sheet = -1) {
    if (!file || busy) return;
    if (
      open &&
      !(await ask({
        title: "Close this sheet?",
        body: "Names and notes you haven’t downloaded are lost.",
        action: "Close the sheet",
        danger: true,
      }))
    )
      return;
    setBusy(true);
    setError("");
    try {
      if (file.size > MAX_MB * 1024 * 1024)
        throw Error("Choose an .xlsx workbook up to " + MAX_MB + " MB.");
      const body = new FormData();
      body.append("file", file);
      body.append("sheet", String(sheet));
      setOpen({ file, book: await send<Book>("/spreadsheets/preview", csrf, body) });
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const picker = (
    <input
      type="file"
      accept=".xlsx"
      disabled={busy}
      aria-label="Choose a workbook"
      onChange={(e) => {
        void read(e.target.files?.[0]);
        e.target.value = "";
      }}
    />
  );
  const tucked = b?.sheets.filter((s) => s.state !== "visible").length;
  return (
    <div className="books">
      <Title>Check a spreadsheet</Title>
      <div className="head">
        <div>
          <h1>{b?.filename ?? "Check a spreadsheet"}</h1>
          <p title={b && "SHA-256 " + b.sha256}>
            {b
              ? b.sheets.length +
                (b.sheets.length === 1 ? " sheet" : " sheets") +
                (tucked ? ", " + tucked + " hidden" : "") +
                ". This one has " +
                b.height +
                " rows and " +
                b.width +
                " columns."
              : "See what a cleaned workbook holds, name its columns and compare rows with a scan. It is never changed or stored."}
          </p>
        </div>
        {open && b && (
          <div className="line">
            <label className="book-sheet">
              <span className="sr">Worksheet</span>
              <select
                value={b.sheet}
                disabled={busy}
                onChange={(e) => void read(open.file, +e.target.value)}
              >
                {b.sheets.map((sheet, i) => (
                  <option key={sheet.name} value={i}>
                    {sheet.name + (sheet.state === "visible" ? "" : " (hidden)")}
                  </option>
                ))}
              </select>
            </label>
            <label className="button secondary file">
              <FileUp /> Open another
              {picker}
            </label>
          </div>
        )}
      </div>
      <Alert>{error}</Alert>
      {!open && (
        <label
          className="drop"
          data-over={over}
          aria-busy={busy}
          onDragOver={(e) => {
            e.preventDefault();
            setOver(true);
          }}
          onDragLeave={() => setOver(false)}
          onDrop={(e) => {
            e.preventDefault();
            setOver(false);
            void read(e.dataTransfer.files[0]);
          }}
        >
          <FileSpreadsheet />
          <span>
            {busy ? "Reading the workbook" : "Drop a workbook here, or choose one"}
            <small>Excel .xlsx, up to {MAX_MB} MB.</small>
          </span>
          {picker}
        </label>
      )}
      {open &&
        b &&
        (b.height && b.width ? (
          <BookEditor
            key={b.sha256 + "-" + b.sheet}
            book={b}
            file={open.file}
            fields={fields}
            batches={batches}
          />
        ) : (
          <Alert>This sheet is empty. Choose another one above.</Alert>
        ))}
    </div>
  );
}
