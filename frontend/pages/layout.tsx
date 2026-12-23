import { useState } from "react";
import { ChevronRight, FileImage, ScanLine } from "lucide-react";
import { Alert, Title, useSession } from "../components/ui";
import { GridEditor } from "../components/grid";
import { Plan } from "../components/plan";
import { sizeOf, versionOf, type Doc, type Link, type Template } from "../lib/grid";
import { useHere } from "../lib/nav";
import { send } from "../lib/send";
export { getServerSideProps } from "../lib/server";

type Props = {
  document: Doc | null;
  documents: Link[];
  templates: Template[];
  fields: string[];
  years: number[];
  focusLine?: number;
  batchPages?: Link[];
  batchUrl?: string;
};
const MAX_MB = 32;

function Library({ documents, templates, years }: Props) {
  const { csrf } = useSession();
  const [year, setYear] = useState("");
  const [busy, setBusy] = useState(false);
  const [over, setOver] = useState(false);
  const [error, setError] = useState("");
  const here = useHere();
  async function upload(file?: File) {
    if (!file || busy) return;
    if (file.size > MAX_MB * 1024 * 1024) {
      setError("Choose a scan up to " + MAX_MB + " MB.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const body = new FormData();
      body.append("file", file);
      if (year) body.append("census_year", year);
      const { url } = await send<{ url: string }>("/layouts/upload", csrf, body);
      if (here()) location.assign(url);
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }
  return (
    <div className="library">
      <div className="head">
        <div>
          <h1>Templates</h1>
          <p>
            A template says where each column sits on a form and what to call it in the spreadsheet.
          </p>
        </div>
      </div>
      <Alert>{error}</Alert>
      <div className="library-cols">
        <section aria-labelledby="new-form">
          <h2 id="new-form">Start from a scan</h2>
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
              void upload(e.dataTransfer.files[0]);
            }}
          >
            <ScanLine />
            <span>
              {busy ? "Finding the rows and columns" : "Drop a scan here, or choose one"}
              <small>{"JPEG, PNG, TIFF or WebP, up to " + MAX_MB + " MB."}</small>
            </span>
            <input
              type="file"
              accept="image/jpeg,image/png,image/tiff,image/webp"
              disabled={busy}
              aria-label="Upload a scan"
              onChange={(e) => {
                void upload(e.currentTarget.files?.[0]);
                e.currentTarget.value = "";
              }}
            />
          </label>
          <label className="form-kind">
            You name the columns next. For a U.S. census page, pick the year and they are named for
            you:
            <select value={year} disabled={busy} onChange={(e) => setYear(e.target.value)}>
              <option value="">Any other form</option>
              {years.map((y) => (
                <option key={y}>{y}</option>
              ))}
            </select>
          </label>
          {documents.length > 0 && (
            <>
              <h2>Your forms</h2>
              <ul className="forms">
                {documents.map((form) => (
                  <li key={form.url}>
                    <a href={form.url}>
                      <FileImage />
                      <span>{form.name}</span>
                      <ChevronRight />
                    </a>
                  </li>
                ))}
              </ul>
            </>
          )}
        </section>
        <section aria-labelledby="saved-templates">
          <h2 id="saved-templates">Saved templates</h2>
          {templates.length ? (
            <ul className="template-list">
              {templates.map((t) => (
                <li key={t.id}>
                  <Plan layout={t.layout} />
                  <span>
                    <strong>{versionOf(t)}</strong>
                    <small>{sizeOf(t.layout)}</small>
                  </span>
                  {t.url && (
                    <a
                      className="button secondary"
                      href={t.url + "?editTemplate=" + t.id + "&v=" + t.version}
                      aria-label={"Edit " + versionOf(t)}
                    >
                      Edit
                    </a>
                  )}
                </li>
              ))}
            </ul>
          ) : (
            <p className="muted">
              None yet. Open a scan, check its columns, then choose Template and save it under a
              name.
            </p>
          )}
        </section>
      </div>
    </div>
  );
}

export default function LayoutPage(props: Props) {
  return (
    <>
      <Title>{props.document?.name ?? "Templates"}</Title>
      {props.document ? (
        <GridEditor {...props} document={props.document} />
      ) : (
        <Library {...props} />
      )}
    </>
  );
}
