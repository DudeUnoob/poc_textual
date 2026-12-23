import { isNamed, type Layout } from "../lib/grid";

/** A template drawn at thumbnail size from its own ruling. Named columns are filled in. */
export function Plan({ layout }: { layout: Layout }) {
  const { rows, columns } = layout;
  const top = 6 + rows[0].top * 44,
    bottom = 6 + rows[rows.length - 1].bottom * 44;
  const every = Math.max(1, Math.ceil(rows.length / 10));
  return (
    <svg className="plan" viewBox="0 0 84 56" aria-hidden="true">
      <rect className="sheet-of" x=".5" y=".5" width="83" height="55" rx="3.5" />
      {columns.map((c) => (
        <rect
          key={c.id}
          x={4 + c.left * 76}
          y={top - 4}
          width={Math.max(0.5, (c.right - c.left) * 76 - 0.6)}
          height="4"
          className={isNamed(c) ? "is-named" : "not-named"}
        />
      ))}
      <path
        d={
          rows
            .filter((_, i) => i % every === 0)
            .map((r) => `M4 ${6 + r.top * 44}h76`)
            .join("") + `M4 ${bottom}h76`
        }
        className="ruled"
        strokeWidth=".6"
      />
      <path
        d={columns.map((c) => `M${4 + c.right * 76} ${top}V${bottom}`).join("")}
        className="ruled col"
        strokeWidth=".6"
      />
    </svg>
  );
}
