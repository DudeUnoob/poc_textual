type Row = "blank" | "ink" | "done" | "here" | "held";
const scenes: Record<string, Row[]> = {
  start: ["done", "done", "here", "ink", "ink"],
  done: ["done", "done", "done", "done", "done"],
  held: ["done", "held", "held", "ink", "held"],
  empty: ["blank", "blank", "here", "blank", "blank"],
  lost: ["ink", "ink", "blank", "ink", "ink"],
};
const lengths = [
  [26, 40],
  [34, 28],
  [22, 46],
  [30, 34],
  [38, 24],
];

/** A page of rows, showing what state the work is in. */
export function Plate({ scene }: { scene: keyof typeof scenes }) {
  return (
    <svg className="plate" viewBox="0 0 156 112" aria-hidden="true">
      <rect x="8.5" y="4.5" width="139" height="99" rx="10" fill="#fff" stroke="#d8d8d2" />
      {scenes[scene].map((row, i) => {
        const y = 17 + i * 18.5,
          [a, b] = lengths[i];
        return (
          <g key={i}>
            {i < 4 && <path d={"M9 " + (y + 9.2) + "h138"} stroke="#e8e8e4" />}
            {row === "here" && (
              <rect
                x="14"
                y={y - 7}
                width="128"
                height="14"
                rx="4"
                fill="#ffd43b"
                className="plate-here"
              />
            )}
            {row !== "blank" && (
              <path
                d={"M40 " + y + "h" + a + "M" + (50 + a) + " " + y + "h" + b}
                stroke={row === "here" ? "#17181c" : row === "held" ? "#cfdefa" : "#c3c4c0"}
                strokeWidth="4"
                strokeLinecap="round"
              />
            )}
            {row === "done" && (
              <path
                d={"m20.5 " + y + " 3 3.2 5.5-6.4"}
                fill="none"
                stroke="#1f9457"
                strokeWidth="2.2"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            )}
            {row === "held" && <circle cx="24.5" cy={y} r="4" fill="#1662dd" />}
          </g>
        );
      })}
    </svg>
  );
}
