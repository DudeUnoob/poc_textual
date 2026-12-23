import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  ChevronDown,
  ChevronUp,
  Ellipsis,
  ExternalLink,
  LocateFixed,
  Minus,
  Plus,
  Rows3,
  TableProperties,
  Undo2,
} from "lucide-react";
import { Menu } from "./ui";
import { Finder } from "./finder";
import type { Span } from "../lib/review";
import {
  calm,
  interpolate,
  loadStrip,
  useBox,
  useStrip,
  useTabStore,
  type Guide,
  type Point,
} from "../lib/scan";

type Props = {
  batch: number;
  page: number;
  line: number;
  maxLine: number;
  /** The column being read, and where it sits across the strip. */
  field?: string;
  span?: Span;
  /** The line to have ready next. */
  upcoming?: number;
  layoutVersion?: number;
  runId?: number;
  children?: ReactNode;
};

const isGuides = (saved: unknown): saved is Guide[] =>
  Array.isArray(saved) &&
  saved.every((g) => Number.isInteger(g?.line) && Number.isFinite(g.x) && Number.isFinite(g.y));
const isPlaces = (saved: unknown): saved is Record<string, number> =>
  !!saved && typeof saved === "object" && Object.values(saved).every(Number.isFinite);

const placed: Record<string, [string, string]> = {
  layout: [
    "Placed by your template",
    "Rows and columns come from the template saved for this page.",
  ],
  grid: ["Placed by the ruled lines", "The row was found from the lines printed on the form."],
  found: ["Found on the scan", "The rows and columns were worked out from this page alone."],
  estimate: ["Estimated position", "The ruled lines were not found, so this is a guess."],
};

/** The row on the scan, full width, with a highlighter that moves to the field being read. */
export function Scan({
  batch,
  page,
  line,
  maxLine,
  field,
  span,
  upcoming,
  layoutVersion,
  runId,
  children,
}: Props) {
  const base = "/batches/" + batch + "/pages/" + page;
  const [offset, shift] = useState(0);
  const [center, setCenter] = useState<Point | null>(null);
  const [zoom, setZoom] = useState(1);
  const [clear, setClear] = useState(false);
  const [guides, storeGuides] = useTabStore<Guide[]>(
    "line-guides:" + base + ":" + (layoutVersion ?? 0),
    [],
    isGuides,
  );
  const [places, storePlaces] = useTabStore<Record<string, number>>(
    "scan-places:" + batch + ":" + (layoutVersion ?? 0),
    {},
    isPlaces,
  );
  const [ratio, setRatio] = useState(0);
  const [viewport, box] = useBox<HTMLDivElement>();
  const dialog = useRef<HTMLDialogElement>(null);
  const byHand = useRef(false);
  const middle = useRef(0);

  function address(n: number, here: boolean) {
    const guide = interpolate(guides, n);
    const point = (here ? center : null) ?? guide;
    return (
      base +
      "/crop?line=" +
      n +
      (runId ? "&run_id=" + runId : "") +
      "&offset=" +
      (here ? offset : 0) +
      (point ? "&center=" + point.y + "&center_x=" + point.x : "") +
      (guide && "spacing" in guide && !(here && center) ? "&spacing=" + guide.spacing : "")
    );
  }
  const url = address(line, true);
  const { strip, ready } = useStrip(url);
  const following = upcoming ? address(upcoming, false) : "";
  useEffect(() => {
    if (ready && following) loadStrip(following).catch(() => {});
  }, [ready, following]);

  const width = Math.max(box.width, box.height * ratio) * zoom;
  const own = field ? places[field] : undefined;
  const target = own ?? (span ? (span[0] + span[1]) / 2 : undefined);
  const settled = useRef(false);
  useEffect(() => {
    const el = viewport.current;
    if (!el || !width) return;
    byHand.current = false;
    el.scrollTo({
      left: (target ?? middle.current) * width - el.clientWidth / 2,
      behavior: settled.current && !calm() ? "smooth" : "auto",
    });
    settled.current = true;
  }, [field, target, width, viewport]);

  // Where the reviewer scrolls to for a column is where that column is found next time.
  const pause = useRef<ReturnType<typeof setTimeout>>(undefined);
  function scrolled() {
    const el = viewport.current;
    if (!el || !byHand.current) return;
    middle.current = (el.scrollLeft + el.clientWidth / 2) / el.scrollWidth;
    clearTimeout(pause.current);
    pause.current = setTimeout(() => {
      if (field && byHand.current) storePlaces({ ...places, [field]: middle.current });
    }, 350);
  }
  useEffect(() => () => clearTimeout(pause.current), [field]);
  const drag = useRef<{ x: number; left: number } | null>(null);

  const guide = interpolate(guides, line);
  const adjusted = !!offset || !!center;
  const [status, why] = !ready
    ? ["Finding the row…", ""]
    : !strip
      ? ["Row not found", "Choose Find on scan to point at it."]
      : adjusted
        ? ["Adjusted view", "You moved this view. Reset it to go back."]
        : guide
          ? ["Page guides", "Placed between the guide lines you marked on this scan."]
          : (placed[strip.mode] ?? placed.estimate);
  const tools = (
    <div className="scan-tools" role="group" aria-label="Scan view">
      <span
        className={"scan-status" + (strip?.mode === "estimate" && !guide ? " guess" : "")}
        aria-live="polite"
        title={why}
      >
        {status}
      </span>
      {(adjusted || zoom !== 1 || own !== undefined) && (
        <button
          type="button"
          className="plain"
          aria-label="Reset scan view"
          title="Reset scan view"
          onClick={() => {
            shift(0);
            setCenter(null);
            setZoom(1);
            storePlaces(
              Object.fromEntries(Object.entries(places).filter(([name]) => name !== field)),
            );
          }}
        >
          <Undo2 />
        </button>
      )}
      <div className="cluster">
        <button
          type="button"
          className="plain"
          aria-label="Move focus up a quarter row"
          title="Up a quarter row"
          disabled={offset <= -5}
          onClick={() => shift(offset - 0.25)}
        >
          <ChevronUp />
        </button>
        <button
          type="button"
          className="plain"
          aria-label="Move focus down a quarter row"
          title="Down a quarter row"
          disabled={offset >= 5}
          onClick={() => shift(offset + 0.25)}
        >
          <ChevronDown />
        </button>
      </div>
      <div className="cluster">
        <button
          type="button"
          className="plain"
          aria-label="Zoom out"
          title="Zoom out"
          disabled={zoom <= 0.75}
          onClick={() => setZoom(zoom - 0.25)}
        >
          <Minus />
        </button>
        <button
          type="button"
          className="plain"
          aria-label="Zoom in"
          title="Zoom in"
          disabled={zoom >= 3}
          onClick={() => setZoom(zoom + 0.25)}
        >
          <Plus />
        </button>
      </div>
      <button type="button" className="secondary find" onClick={() => dialog.current?.showModal()}>
        <LocateFixed />
        Find on scan
      </button>
      <Menu label="More scan tools" summary={<Ellipsis />}>
        <button type="button" aria-pressed={clear} onClick={() => setClear(!clear)}>
          <Rows3 />
          {clear ? "Dim the rows around it" : "Show the rows around it"}
        </button>
        <a href={base + "/layout?line=" + line} target="_blank" rel="noreferrer">
          <TableProperties />
          Set up rows and columns
        </a>
        <a href={base + "/image"} target="_blank" rel="noreferrer">
          <ExternalLink />
          Open the original scan
        </a>
      </Menu>
    </div>
  );

  return (
    <section className="scan" aria-label="Scan evidence">
      <div className="bar">
        {children}
        {tools}
      </div>
      <div
        ref={viewport}
        className="strip"
        tabIndex={0}
        aria-label="Scroll across the row"
        aria-busy={!ready}
        onWheel={() => (byHand.current = true)}
        onTouchMove={() => (byHand.current = true)}
        onKeyDown={() => (byHand.current = true)}
        onScroll={scrolled}
        onPointerDown={(e) => {
          byHand.current = true;
          if (e.pointerType !== "mouse" || e.button || e.target === e.currentTarget) return;
          drag.current = { x: e.clientX, left: e.currentTarget.scrollLeft };
          e.currentTarget.setPointerCapture(e.pointerId);
        }}
        onPointerMove={(e) => {
          if (drag.current)
            e.currentTarget.scrollLeft = drag.current.left + drag.current.x - e.clientX;
        }}
        onPointerUp={() => (drag.current = null)}
        onPointerCancel={() => (drag.current = null)}
      >
        {strip ? (
          <div
            className={"band" + (clear ? " clear" : "") + (ready ? "" : " leaving")}
            style={width ? { width, height: width / ratio } : undefined}
          >
            <img
              draggable={false}
              onLoad={(e) => setRatio(e.currentTarget.naturalWidth / e.currentTarget.naturalHeight)}
              src={strip.src}
              alt={"Complete row " + line}
            />
            {span && (
              <i
                className="lens"
                style={{ left: span[0] * 100 + "%", width: (span[1] - span[0]) * 100 + "%" }}
              />
            )}
          </div>
        ) : (
          <p className="strip-message">
            {ready
              ? "This row could not be found. Choose Find on scan and click it."
              : "Finding the row on the scan…"}
          </p>
        )}
        <noscript>
          <img src={url} alt={"Line " + line + " in the middle of three rows"} />
        </noscript>
      </div>
      <Finder
        dialog={dialog}
        image={base + "/image"}
        line={line}
        maxLine={maxLine}
        guides={guides}
        setGuides={(next) => {
          setCenter(null);
          shift(0);
          return storeGuides(next);
        }}
        pick={(point) => {
          setCenter(point);
          shift(0);
        }}
      />
    </section>
  );
}
