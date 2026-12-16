import { FileSpreadsheet, FileJson, Download, CheckCircle2 } from "lucide-react";
import { Title } from "../components/ui";
export { getServerSideProps } from "../lib/server";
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
  return (
    <section className="panel narrow">
      <Title>Download export</Title>
      <CheckCircle2 size={36} />
      <h1>
        {status === "approved"
          ? "Approved release"
          : status === "draft"
            ? "Draft export"
            : "Unverified legacy export"}{" "}
        · v{String(file.version).padStart(3, "0")}
      </h1>
      {status !== "approved" && (
        <p className="notice">
          For checking only. Empty cells may include unfinished work. Check the audit before using
          these data.
        </p>
      )}
      {blockers.map((msg) => (
        <p key={msg}>{msg}</p>
      ))}
      <p>
        {rows} records · {unresolved} pending fields among returned readings
      </p>
      {["xlsx", "csv", "json", "audit"].map((f) => (
        <a
          className="download"
          key={f}
          href={
            "/exports/" + file.id + "/" + (f === "audit" ? "audit.json" : prefix + "_records." + f)
          }
        >
          {f === "xlsx" || f === "csv" ? <FileSpreadsheet /> : <FileJson />}
          {f === "audit" ? "Audit log" : f.toUpperCase()}
          <Download />
        </a>
      ))}
      {status !== "legacy" && (
        <a className="download" href={"/exports/" + file.id + "/" + prefix + "_status.csv"}>
          Cell status by line <Download />
        </a>
      )}
      <a className="back" href={"/batches/" + file.batch_id}>
        Return to batch
      </a>
    </section>
  );
}
