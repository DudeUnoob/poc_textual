import { useState, type RefObject } from "react";
import { X } from "lucide-react";
import type { Guide, Point } from "../lib/scan";

/** Point at a row on the whole scan, when the strip landed on the wrong one. */
export function Finder({
  dialog,
  image,
  line,
  maxLine,
  guides,
  setGuides,
  pick,
}: {
  dialog: RefObject<HTMLDialogElement | null>;
  image: string;
  line: number;
  maxLine: number;
  guides: Guide[];
  setGuides: (guides: Guide[]) => boolean;
  pick: (point: Point) => void;
}) {
  const [marking, mark] = useState(false);
  const [number, setNumber] = useState(String(line));
  const [error, setError] = useState("");
  function update(next: Guide[]) {
    setError(
      setGuides(next) ? "" : "This browser can’t keep guides. They last until you leave this row.",
    );
  }
  function addGuide(point: Point) {
    const n = +number;
    if (!Number.isInteger(n) || n < 1 || n > maxLine) {
      setError("Enter the line number printed on the form.");
      return;
    }
    const next = [...guides.filter((g) => g.line !== n), { line: n, ...point }].sort(
      (a, b) => a.line - b.line,
    );
    for (let i = 1; i < next.length; i++) {
      const gap = (next[i].y - next[i - 1].y) / (next[i].line - next[i - 1].line);
      if (gap < 0.001 || gap > 0.15) {
        setError("That doesn’t fit the other guides. Line numbers must increase down the page.");
        return;
      }
    }
    update(next);
    setNumber("");
  }
  return (
    <dialog
      ref={dialog}
      className="finder"
      aria-label="Find row on scan"
      onClose={() => {
        mark(false);
        setNumber(String(line));
        setError("");
      }}
    >
      <div className="split">
        <h2>{marking ? "Line up several rows" : "Find line " + line}</h2>
        <button
          type="button"
          className="plain"
          aria-label="Close scan"
          onClick={() => dialog.current?.close()}
        >
          <X />
        </button>
      </div>
      <p>
        {marking
          ? "Type a printed line number, then click the middle of that row. Two guides place every row between them, on this scan and in this tab."
          : "Click the middle of the row. Only the view moves. The line number and your values stay as they are."}
      </p>
      <div className="line">
        <button
          type="button"
          className="secondary"
          onClick={() => (marking ? dialog.current?.close() : mark(true))}
        >
          {marking ? "Done" : "Line up several rows"}
        </button>
        {marking && (
          <label className="line">
            Printed line
            <input
              inputMode="numeric"
              value={number}
              onKeyDown={(e) => {
                if (e.key !== "Enter") return;
                e.preventDefault();
                e.stopPropagation();
              }}
              onChange={(e) => setNumber(e.target.value)}
            />
          </label>
        )}
        {guides.map((g) => (
          <button
            type="button"
            className="secondary"
            key={g.line}
            aria-label={"Remove guide " + g.line}
            onClick={() => update(guides.filter((p) => p !== g))}
          >
            {g.line} <X />
          </button>
        ))}
        {guides.length > 1 && (
          <button type="button" className="plain" onClick={() => update([])}>
            Clear guides
          </button>
        )}
      </div>
      {error && (
        <p role="alert" className="wrong">
          {error}
        </p>
      )}
      <div className="finder-page">
        <img
          loading="lazy"
          alt="Original scan for row selection"
          src={image}
          onClick={(e) => {
            const rect = e.currentTarget.getBoundingClientRect();
            const point = {
              x: (e.clientX - rect.left) / rect.width,
              y: (e.clientY - rect.top) / rect.height,
            };
            if (marking) return addGuide(point);
            pick(point);
            dialog.current?.close();
          }}
        />
        {guides.map((g) => (
          <span key={g.line} style={{ left: g.x * 100 + "%", top: g.y * 100 + "%" }}>
            {g.line}
          </span>
        ))}
      </div>
    </dialog>
  );
}
