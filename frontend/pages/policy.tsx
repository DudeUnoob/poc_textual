import { modelName } from "../lib/cells";
import { useMemo, useState, type CSSProperties } from "react";
import { Crumbs, Title } from "../components/ui";
import { Reasons } from "../components/sureness";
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
      <Title>How accurate are the readings?</Title>
      <Crumbs />
      <div className="head">
        <div>
          <h1>How accurate are the readings?</h1>
          <p>
            A pilot on Bastrop scans that people had already cleaned. Choose how sure a model must
            be before its cell could skip review, and see which mistakes would get through. Nothing
            here changes any data.
          </p>
        </div>
      </div>
      <section>
        <div className="grid">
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
            Model
            <select value={model} onChange={(e) => setModel(e.target.value)}>
              {models.map((m) => (
                <option key={m} value={m}>
                  {modelName(m)}
                </option>
              ))}
            </select>
          </label>
          <label>
            {"Skip review at " + threshold + "% sure or more"}
            <input
              type="range"
              min="50"
              max="100"
              value={threshold}
              style={{ "--at": (threshold - 50) * 2 + "%" } as CSSProperties}
              onChange={(e) => setThreshold(+e.target.value)}
            />
          </label>
          <label>
            {"Reviewers are right " + human + "% of the time"}
            <input
              type="range"
              min="90"
              max="100"
              step=".1"
              value={human}
              style={{ "--at": (human - 90) * 10 + "%" } as CSSProperties}
              onChange={(e) => setHuman(+e.target.value)}
            />
          </label>
        </div>
        <div className="line policy-options">
          <label className="check">
            <input type="checkbox" checked={pair} onChange={(e) => setPair(e.target.checked)} />
            Both models must agree
          </label>
          <label className="check">
            <input type="checkbox" checked={strict} onChange={(e) => setStrict(e.target.checked)} />
            Count near misses as wrong
          </label>
          <label className="check">
            <input
              type="checkbox"
              checked={nonblank}
              onChange={(e) => setNonblank(e.target.checked)}
            />
            Ignore cells that are blank on the scan
          </label>
        </div>
        <small>
          Only cells the model rated “high” with a number can skip review. Two shared blanks count
          as agreement. With near misses allowed, the pilot’s own tolerance for each column applies.
        </small>
      </section>
      <dl className="policy-stats">
        {[
          ["Right before review", pct(summary.baseline), "of " + summary.total + " cells"],
          ["Still need a person", pct(summary.review / summary.total), summary.review + " cells"],
          [
            "Right when skipped",
            pct(summary.precision),
            summary.errors + " mistakes in " + summary.n + " cells",
          ],
          [
            "Right at the end",
            pct(summary.projected),
            summary.projected >= 0.99
              ? "At target"
              : summary.projected >= 0.95
                ? "Above floor, below target"
                : "Below 95% floor",
          ],
        ].map(([label, value, detail]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{value}</dd>
            <dd className="detail">{detail}</dd>
          </div>
        ))}
      </dl>
      <section>
        <div className="split">
          <h2>Where mistakes would remain</h2>
          <label>
            Group by{" "}
            <select value={by} onChange={(e) => setBy(e.target.value as typeof by)}>
              <option value="field">Field</option>
              <option value="race">Reference race</option>
              <option value="gender">Reference gender</option>
            </select>
          </label>
        </div>
        <div className="scroll" role="region" aria-label="Where mistakes would remain" tabIndex={0}>
          <table>
            <thead>
              <tr>
                {[
                  "Group",
                  "Cells",
                  "Right before review",
                  "Need a person",
                  "Skipped",
                  "Mistakes skipped",
                  "Right at the end",
                ].map((h, i) => (
                  <th key={h} className={i ? "num" : ""}>
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {unique(selected.map((c) => c[by])).map((key) => {
                const s = stats(selected.filter((c) => c[by] === key));
                return (
                  <tr key={key}>
                    <th scope="row">{key}</th>
                    {[s.total, pct(s.baseline), s.review, s.n, s.errors, pct(s.projected)].map(
                      (value, i) => (
                        <td key={i} className="num">
                          {value}
                        </td>
                      ),
                    )}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <p>
          “Right at the end” combines the measured mistakes in skipped cells with the reviewer
          accuracy you assume above. The 95% floor and 99% target are proposals, not project policy.
        </p>
        <small>
          Only {scans[year]} scans from one district in {year}. Cells repeat for each person, and
          small groups swing a lot. A difference can come from how a value was coded or lined up, as
          well as from handwriting.
        </small>
      </section>
      <section className="policy-why">
        <h2>How a model says how sure it is</h2>
        <Reasons />
      </section>
    </div>
  );
}
