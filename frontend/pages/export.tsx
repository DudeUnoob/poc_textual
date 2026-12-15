import { FileSpreadsheet, FileJson, Download, CheckCircle2 } from "lucide-react";
import { Title } from "../components/ui";
export { getServerSideProps } from "../lib/server";
export default function Export({
  file,
  rows,
  unresolved,
}: {
  file: { id: number; version: number; batch_id: number };
  rows: number;
  unresolved: number;
}) {
  return (
    <section className="panel narrow">
      <Title>Download export</Title>
      <CheckCircle2 size={36} />
      <h1>{"Export v" + String(file.version).padStart(3, "0") + " created"}</h1>
      <p>
        {rows} records · {unresolved} unresolved fields retained
      </p>
      {["xlsx", "csv", "json", "audit"].map((f) => (
        <a
          className="download"
          key={f}
          href={"/exports/" + file.id + "/" + (f === "audit" ? "audit.json" : "reviewed_records." + f)}
        >
          {f === "xlsx" || f === "csv" ? <FileSpreadsheet /> : <FileJson />}
          {f === "audit" ? "Audit log" : f.toUpperCase()}
          <Download />
        </a>
      ))}
      <a className="back" href={"/batches/" + file.batch_id}>
        Return to batch
      </a>
    </section>
  );
}
