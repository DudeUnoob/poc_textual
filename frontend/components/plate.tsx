import type { CSSProperties } from "react";

type Row = "blank" | "ink" | "done" | "here" | "held";
const scenes: Record<string, Row[]> = {
  start: ["done", "done", "here", "ink", "ink"],
  done: ["done", "done", "done", "done", "done"],
  held: ["done", "held", "held", "ink", "held"],
  empty: ["blank", "blank", "here", "blank", "blank"],
  lost: ["ink", "ink", "blank", "ink", "ink"],
};
const lengths = [
  [22, 40],
  [32, 26],
  [20, 44],
  [28, 32],
  [36, 20],
];

/** A page of rows, showing what state the work is in. */
export function Plate({ scene }: { scene: keyof typeof scenes }) {
  return (
    <svg className="plate" viewBox="0 0 156 112" aria-hidden="true">
      <rect className="sheet-of" x="8.5" y="4.5" width="139" height="103" rx="9" />
      {[0, 1, 2, 3, 4].map((i) => (
        <path key={i} className="ruled" d={"M9 " + (27.5 + i * 18.5) + "h138"} />
      ))}
      <path className="margin" d="M37.5 5v102M40.5 5v102" />
      {scenes[scene].map((row, i) => {
        const y = 17 + i * 18.5,
          [a, b] = lengths[i];
        const written = (
          <path
            className={row === "here" ? "ink-here" : row === "held" ? "ink-held" : "ink"}
            d={"M50 " + y + "h" + a + "M" + (60 + a) + " " + y + "h" + b}
            strokeWidth="4"
            strokeLinecap="round"
          />
        );
        if (row === "here")
          return (
            <g key={i} className="plate-here">
              <rect className="rule-here" x="3.5" y={y - 8.5} width="149" height="17" rx="4.5" />
              {written}
            </g>
          );
        return (
          <g key={i} style={{ "--n": i } as CSSProperties}>
            {row !== "blank" && written}
            {row === "done" && (
              <path
                className="tick"
                d={"m18 " + y + " 3 3.2 5.5-6.4"}
                fill="none"
                strokeWidth="2.2"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            )}
            {row === "held" && <circle className="held" cx="22" cy={y} r="4" />}
          </g>
        );
      })}
    </svg>
  );
}
