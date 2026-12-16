import { useMemo, useState } from "react";
import { Back, Title } from "../components/ui";
export { getServerSideProps } from "../lib/server";

type Bucket = {
  year: number;
  model: string;
  field: string;
  race: string;
  gender: string;
  probability: number;
  agrees: boolean;
  match: boolean;
  exact: boolean;
  nonblank: boolean;
  count: number;
};
const pct = (value: number) => (Number.isFinite(value) ? (100 * value).toFixed(2) + "%" : "—");
const count = (cells: Bucket[]) => cells.reduce((n, c) => n + c.count, 0);
const unique = <T,>(items: T[]) => Array.from(new Set(items)).sort();

export default function Policy({
  columns,
  rows,
  scans,
}: {
  columns: (keyof Bucket)[];
  rows: (string | number | boolean)[][];
  scans: Record<string, number>;
}) {
  const buckets = useMemo(
    () => rows.map((row) => Object.fromEntries(columns.map((key, i) => [key, row[i]])) as Bucket),
    [columns, rows],
  );
  const years = Object.keys(scans);
  const [year, setYear] = useState(years[0]);
  const models = unique(buckets.filter((c) => String(c.year) === year).map((c) => c.model));
  const [model, setModel] = useState(models[0]);
  const [threshold, setThreshold] = useState(95);
  const [human, setHuman] = useState(100);
  const [pair, setPair] = useState(true);
  const [strict, setStrict] = useState(true);
  const [nonblank, setNonblank] = useState(false);
  const [by, setBy] = useState<"field" | "race" | "gender">("field");
  const selected = buckets.filter(
    (c) => c.year === Number(year) && c.model === model && (!nonblank || c.nonblank),
  );
  const correct = (c: Bucket) => (strict ? c.exact : c.match);
  const skip = (c: Bucket) => c.probability >= threshold / 100 && (!pair || c.agrees);
  function stats(rows: Bucket[]) {
    const total = count(rows),
      kept = rows.filter(skip),
      n = count(kept),
      errors = count(kept.filter((c) => !correct(c)));
    return {
      total,
      n,
      errors,
      baseline: count(rows.filter(correct)) / total,
      precision: (n - errors) / n,
      review: total - n,
      projected: (n - errors + ((total - n) * human) / 100) / total,
    };
  }
  const summary = stats(selected);
  return (
    <div className="policy">
      <Title>Review policy experiment</Title>
      <Back />
      <div className="heading">
        <div className="kicker">Bastrop County · Local pilot</div>
        <h1>Review policy experiment</h1>
        <p>
          Explore how much work a confidence threshold would save and which mistakes would remain.
          No decisions are applied.
        </p>
      </div>
      <section className="panel">
        <div className="policy-controls">
          <label>
            Census year
            <select
              value={year}
              onChange={(e) => {
                setYear(e.target.value);
                setModel(
                  unique(
                    buckets.filter((c) => c.year === Number(e.target.value)).map((c) => c.model),
                  )[0],
                );
              }}
            >
              {years.map((y) => (
                <option key={y}>{y}</option>
              ))}
            </select>
          </label>
          <label>
            Primary reading
            <select value={model} onChange={(e) => setModel(e.target.value)}>
              {models.map((m) => (
                <option key={m}>{m}</option>
              ))}
            </select>
          </label>
          <label>
            Minimum confidence · {threshold}%
            <input
              type="range"
              min="50"
              max="100"
              value={threshold}
              onChange={(e) => setThreshold(+e.target.value)}
            />
          </label>
          <label>
            Assumed reviewer accuracy · {human}%
            <input
              type="range"
              min="90"
              max="100"
              step=".1"
              value={human}
              onChange={(e) => setHuman(+e.target.value)}
            />
          </label>
        </div>
        <div className="line policy-options">
          <label>
            <input type="checkbox" checked={pair} onChange={(e) => setPair(e.target.checked)} />
            Require both readings to agree
          </label>
          <label>
            <input type="checkbox" checked={strict} onChange={(e) => setStrict(e.target.checked)} />
            Exact normalized match
          </label>
          <label>
            <input
              type="checkbox"
              checked={nonblank}
              onChange={(e) => setNonblank(e.target.checked)}
            />
            Nonblank reference cells only
          </label>
        </div>
        <small>
          Only aligned cells labeled high by the primary model with a numeric score can bypass
          review here. Agreement compares normalized values, including shared blanks. Turning off
          exact scoring uses the pilot’s field-specific tolerances.
        </small>
      </section>
      <section className="policy-stats">
        {[
          ["Before review", pct(summary.baseline), summary.total + " scored cells"],
          ["Sent to reviewers", pct(summary.review / summary.total), summary.review + " cells"],
          [
            "Bypass accuracy",
            pct(summary.precision),
            summary.errors + " errors in " + summary.n + " cells",
          ],
          [
            "Projected final",
            pct(summary.projected),
            summary.projected >= 0.99
              ? "At target"
              : summary.projected >= 0.95
                ? "Above floor, below target"
                : "Below 95% floor",
          ],
        ].map(([label, value, detail]) => (
          <div className="panel" key={label}>
            <small>{label}</small>
            <h2>{value}</h2>
            <small>{detail}</small>
          </div>
        ))}
      </section>
      <section className="panel">
        <div className="split">
          <h2>Where errors remain</h2>
          <label>
            Group by{" "}
            <select value={by} onChange={(e) => setBy(e.target.value as typeof by)}>
              <option value="field">Field</option>
              <option value="race">Reference race</option>
              <option value="gender">Reference gender</option>
            </select>
          </label>
        </div>
        <div className="scroll">
          <table>
            <thead>
              <tr>
                {[
                  "Group",
                  "Scored",
                  "Before review",
                  "To review",
                  "Bypassed",
                  "Bypass errors",
                  "Projected final",
                ].map((h) => (
                  <th key={h}>{h}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {unique(selected.map((c) => c[by])).map((key) => {
                const s = stats(selected.filter((c) => c[by] === key));
                return (
                  <tr key={key}>
                    <td>{key}</td>
                    <td>{s.total}</td>
                    <td>{pct(s.baseline)}</td>
                    <td>{s.review}</td>
                    <td>{s.n}</td>
                    <td>{s.errors}</td>
                    <td>{pct(s.projected)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <p>
          Projected final accuracy weights measured bypass accuracy and assumed reviewer accuracy by
          the number of cells in each group. The 95% floor and 99% target are research proposals.
        </p>
        <small>
          Only {scans[year]} scans from one district in {year}. Counts represent cells, including
          repeated fields for each person. These are descriptive results from saved readings. Small
          groups and related rows limit comparisons. Differences can reflect coding and alignment as
          well as handwriting.
        </small>
      </section>
    </div>
  );
}
