import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { Maximize2, Minus, Plus } from "lucide-react";
import { calm } from "../lib/scan";
import {
  isNamed,
  limit,
  moveEdge,
  nearest,
  percent,
  rangesOf,
  snap,
  type Axis,
  type Edge,
  type Layout,
  type Mode,
} from "../lib/grid";

type Drag = { edge: Edge; from: Layout; pointer: number };
const NUDGE = 0.0005;
const SNAP_PX = 7;

/** The scan with its ruling drawn on top. Edges are dragged here and nowhere else. */
export function GridScan({
  src,
  layout,
  rules,
  mode,
  row,
  col,
  busy,
  onImage,
  onError,
  onPick,
  onGrab,
  onMove,
}: {
  src: string;
  layout: Layout;
  /** What detection found. Dragged edges snap to it. */
  rules: Layout;
  mode: Mode;
  row: number;
  col: number;
  busy: boolean;
  onImage: (image: HTMLImageElement) => void;
  onError: () => void;
  onPick: (row: number, col: number) => void;
  /** Called once before an edge starts to move. */
  onGrab: () => void;
  onMove: (layout: Layout) => void;
}) {
  const view = useRef<HTMLDivElement>(null);
  const page = useRef<HTMLDivElement>(null);
  const photo = useRef<HTMLImageElement>(null);
  const drag = useRef<Drag | null>(null);
  const [zoom, setZoom] = useState(1);
  const [ready, setReady] = useState(false);
  const { rows, columns } = layout;
  const axis: Axis = mode === "row" ? "row" : "column";
  const active = axis === "row" ? row : col;
  const list = rangesOf(layout, axis);

  function loaded(image: HTMLImageElement) {
    setReady(true);
    onImage(image);
  }
  // The server sends the image with the page, so it can finish before React is listening.
  useEffect(() => {
    if (photo.current?.complete && photo.current.naturalWidth) loaded(photo.current);
  }, []);

  useEffect(() => {
    const box = view.current,
      sheet = page.current;
    if (!box || !sheet || !ready) return;
    const a = rows[row],
      b = columns[col];
    const x = ((b.left + b.right) / 2) * sheet.clientWidth,
      y = ((a.top + a.bottom) / 2) * sheet.clientHeight;
    box.scrollTo({
      left: x - box.clientWidth / 2,
      top: mode === "column" ? box.scrollTop : y - box.clientHeight / 2,
      behavior: calm() ? "auto" : "smooth",
    });
    // Follow the selection, not every small change of an edge.
  }, [row, col, zoom, mode, ready]);

  function pick(e: PointerEvent) {
    if (!e.isPrimary || e.button !== 0) return;
    const box = page.current!.getBoundingClientRect();
    onPick(
      nearest(rangesOf(layout, "row"), (e.clientY - box.top) / box.height),
      nearest(rangesOf(layout, "column"), (e.clientX - box.left) / box.width),
    );
  }
  function pull(e: PointerEvent) {
    const d = drag.current;
    if (!d || d.pointer !== e.pointerId) return;
    const box = page.current!.getBoundingClientRect();
    const [at, size] =
      axis === "row" ? [e.clientY - box.top, box.height] : [e.clientX - box.left, box.width];
    const value = e.altKey ? at / size : snap(rangesOf(rules, axis), at / size, SNAP_PX / size);
    onMove(moveEdge(d.from, axis, active, d.edge, value));
  }
  function nudge(e: KeyboardEvent, edge: Edge) {
    const step = { ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 }[e.key];
    if (!step || busy) return;
    e.preventDefault();
    onGrab();
    onMove(
      moveEdge(
        layout,
        axis,
        active,
        edge,
        list[active][edge] + step * NUDGE * (e.shiftKey ? 10 : 1),
      ),
    );
  }
  const sides = axis === "row" ? ["Top", "Bottom"] : ["Left", "Right"];

  return (
    <section className="plotter" aria-label="Scan">
      <div className="plotter-view" ref={view} tabIndex={0} aria-label="Scroll scan">
        <div className="plotter-page" ref={page} style={{ width: percent(zoom) }}>
          <img
            ref={photo}
            alt="Original form"
            src={src}
            draggable={false}
            onLoad={(e) => loaded(e.currentTarget)}
            onError={onError}
            onPointerDown={pick}
          />
          {rows.map((r, i) => (
            <span
              key={r.id}
              className="rule-row"
              data-on={i === row && mode === "row"}
              style={{ top: percent(r.top), height: percent(r.bottom - r.top) }}
            >
              {mode === "row" && <b>{r.label || "?"}</b>}
            </span>
          ))}
          {columns.map((c, i) => (
            <span
              key={c.id}
              className="rule-col"
              data-on={i === col && mode === "column"}
              data-named={isNamed(c)}
              style={{ left: percent(c.left), width: percent(c.right - c.left) }}
            >
              {mode === "column" && <b>{c.field || i + 1}</b>}
            </span>
          ))}
          {mode === "cell" ? (
            <span
              className="rule-cell"
              style={{
                left: percent(columns[col].left),
                width: percent(columns[col].right - columns[col].left),
                top: percent(rows[row].top),
                height: percent(rows[row].bottom - rows[row].top),
              }}
            />
          ) : (
            ([0, 1] as const).map((edge) => (
              <span
                key={edge}
                role="slider"
                tabIndex={0}
                aria-label={sides[edge] + " edge of " + axis + " " + (active + 1)}
                aria-orientation={axis === "row" ? "vertical" : "horizontal"}
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={+(list[active][edge] * 100).toFixed(2)}
                className="grip"
                data-axis={axis}
                data-edge={edge}
                style={{ [axis === "row" ? "top" : "left"]: percent(list[active][edge]) }}
                onKeyDown={(e) => nudge(e, edge)}
                onPointerDown={(e) => {
                  if (!e.isPrimary || busy || e.button !== 0) return;
                  e.currentTarget.setPointerCapture(e.pointerId);
                  drag.current = { edge, from: layout, pointer: e.pointerId };
                  onGrab();
                }}
                onPointerMove={pull}
                onLostPointerCapture={() => {
                  drag.current = null;
                }}
              />
            ))
          )}
        </div>
      </div>
      <div className="plotter-tools">
        <p>
          {mode === "cell"
            ? "Click a cell to read it."
            : `Click a ${axis}, then drag an edge. It snaps to the printed rule. Hold Alt to place it freely.`}
        </p>
        <div className="cluster" role="group" aria-label="Zoom">
          <button
            type="button"
            className="plain"
            aria-label="Zoom out"
            disabled={zoom <= 1}
            onClick={() => setZoom(limit(zoom - 0.5, 1, 6))}
          >
            <Minus />
          </button>
          <button
            type="button"
            className="plain"
            aria-label="Fit width"
            title="Fit width"
            onClick={() => setZoom(1)}
          >
            {zoom === 1 ? <Maximize2 /> : Math.round(zoom * 100) + "%"}
          </button>
          <button
            type="button"
            className="plain"
            aria-label="Zoom in"
            disabled={zoom >= 6}
            onClick={() => setZoom(limit(zoom + 0.5, 1, 6))}
          >
            <Plus />
          </button>
        </div>
      </div>
    </section>
  );
}
