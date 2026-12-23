import { ArrowDownToLine } from "lucide-react";
import { Plate } from "../components/plate";
import { Crumbs, Title } from "../components/ui";
export { getServerSideProps } from "../lib/server";
const files = [
  ["xlsx", "XLSX", "For Excel, columns in the order of the cleaned workbook"],
  ["csv", "CSV", "The same table as plain text"],
  ["json", "JSON", "The same records for scripts"],
  ["audit", "Audit log", "Who decided what, and when"],
  ["status", "Cell status by line", "Which cells are reviewed, and which are not"],
];
export default function Export({
  file,
  rows,
  unresolved,
  status,
  blockers,
}: {
  file: { id: number; version: number; batch_id: number };
  rows: number;
  unresolved: number;
  status: "draft" | "approved" | "legacy";
  blockers: string[];
}) {
  const prefix = status === "legacy" ? "reviewed" : status;
  const name: Record<string, string> = {
    audit: "audit.json",
    status: prefix + "_status.csv",
  };
  return (
    <section className="slim">
      <Title>Download export</Title>
      <Crumbs />
      <Plate scene={status === "approved" ? "done" : "start"} />
      <h1>
        {(status === "approved"
          ? "Approved release"
          : status === "draft"
            ? "Draft export"
            : "Unverified legacy export") +
          " · v" +
          String(file.version).padStart(3, "0")}
      </h1>
      <p>
        {rows + " records. "}
        {unresolved
          ? unresolved + " cells have not been reviewed yet."
          : "Every returned cell has been reviewed."}
      </p>
      {status !== "approved" && (
        <p className="notice">
          For checking only. An empty cell can mean blank on the scan, or not finished.
        </p>
      )}
      <ul className="downloads">
        {files
          .filter(([key]) => key !== "status" || status !== "legacy")
          .map(([key, label, about], i) => (
            <li key={key}>
              <a
                className={i ? "" : "main"}
                href={"/exports/" + file.id + "/" + (name[key] ?? prefix + "_records." + key)}
                aria-label={label}
              >
                <b>{label}</b>
                <small>{about}</small>
                <ArrowDownToLine />
              </a>
            </li>
          ))}
      </ul>
      {blockers.length > 0 && (
        <details className="fold">
          <summary>What is left before a release</summary>
          <ul className="events">
            {blockers.map((msg) => (
              <li key={msg}>{msg}</li>
            ))}
          </ul>
        </details>
      )}
      <a href={"/batches/" + file.batch_id}>Return to batch</a>
    </section>
  );
}
