import { useEffect, useRef, useState } from "react";
import { ChevronUp, ChevronDown, LocateFixed, Minus, Plus, RotateCcw, X } from "lucide-react";

type Props = {
  batch: number;
  page: number;
  line: number;
  year: number;
  field?: string;
  position?: number;
  layoutVersion?: number;
  runId?: number;
};
type Point = { x: number; y: number };
type Guide = Point & { line: number };

// Never extrapolate across the footer, a gap in numbering or a different page.
function interpolate(guides: Guide[], line: number) {
  for (let i = 1; i < guides.length; i++) {
    const a = guides[i - 1],
      b = guides[i];
    if (line < a.line || line > b.line) continue;
    const t = (line - a.line) / (b.line - a.line);
    return {
      x: a.x + t * (b.x - a.x),
      y: a.y + t * (b.y - a.y),
      spacing: (b.y - a.y) / (b.line - a.line),
    };
  }
  return guides.find((g) => g.line === line);
}

// Approximate horizontal centers only steer the viewport. Never cut off columns.
const anchors: Record<number, Record<string, number>> = {
  1850: {
    "Dwelling Number": 0.1,
    "Family Number": 0.14,
    Surname: 0.27,
    "Given Name": 0.27,
    Age: 0.37,
    Gender: 0.4,
    Race: 0.42,
    Occupation: 0.51,
    "Birth Place": 0.74,
  },
  1880: {
    Surname: 0.23,
    "Given Name": 0.23,
    Race: 0.3,
    Gender: 0.32,
    Age: 0.34,
    "Relation to Head of House": 0.39,
    "Marital Status": 0.44,
    Occupation: 0.53,
    Birthplace: 0.81,
    "Father's Birthplace": 0.89,
    "Mother's Birthplace": 0.94,
  },
  1910: {
    Street: 0.05,
    "Dwelling Number": 0.08,
    "Family Number": 0.09,
    Surname: 0.16,
    "Given Name": 0.16,
    Relationship: 0.25,
    Gender: 0.28,
    Race: 0.29,
    Age: 0.31,
    "Marital Status": 0.32,
    Birthplace: 0.41,
    "Father's Birthplace": 0.49,
    "Mother's Birthplace": 0.57,
    Occupation: 0.68,
    Industry: 0.76,
  },
  1950: {
    "Street Name": 0.11,
    "House Number": 0.13,
    "Dwelling Number": 0.17,
    Surname: 0.25,
    "Given Name": 0.25,
    "Relation to Head of House": 0.34,
    Race: 0.38,
    Gender: 0.41,
    Age: 0.44,
    "Marital Status": 0.46,
    "Birth Place": 0.51,
    Occupation: 0.76,
    Industry: 0.86,
    "Worker Class": 0.93,
  },
};

export function Evidence({
  batch,
  page,
  line,
  year,
  field,
  position: mappedPosition,
  layoutVersion,
  runId,
}: Props) {
  const base = "/batches/" + batch + "/pages/" + page;
  const [offset, shift] = useState(0);
  const [center, setCenter] = useState<Point | null>(null);
  const storageKey = "line-guides:" + base + ":" + (layoutVersion ?? 0);
  const [guides, setGuides] = useState<Guide[]>([]);
  const [mark, setMark] = useState(false);
  const [number, setNumber] = useState(String(line));
  const [error, setError] = useState("");
  useEffect(() => {
    try {
      const saved = JSON.parse(sessionStorage.getItem(storageKey) || "[]");
      if (
        Array.isArray(saved) &&
        saved.every(
          (g) => Number.isInteger(g?.line) && Number.isFinite(g.x) && Number.isFinite(g.y),
        )
      )
        setGuides(saved);
    } catch {
      /* Private browsing can restrict tab storage. */
    }
  }, [storageKey]);
  function updateGuides(next: Guide[]) {
    setGuides(next);
    setCenter(null);
    shift(0);
    setError("");
    try {
      sessionStorage.setItem(storageKey, JSON.stringify(next));
    } catch {
      setError("Tab storage unavailable. Guides apply to this view only.");
    }
  }
  const guide = interpolate(guides, line);
  const point = center ?? guide;
  const [zoom, setZoom] = useState(year === 1910 || year === 1950 ? 2 : 1.5);
  const [follow, setFollow] = useState(true);
  const [showContext, setShowContext] = useState(false);
  const [band, setBand] = useState<{ url: string; src?: string; mode?: string }>();
  const dialog = useRef<HTMLDialogElement>(null);
  const viewport = useRef<HTMLDivElement>(null);
  const url =
    base +
    "/crop?line=" +
    line +
    (runId ? "&run_id=" + runId : "") +
    "&offset=" +
    offset +
    (point ? "&center=" + point.y + "&center_x=" + point.x : "") +
    (!center && guide && "spacing" in guide ? "&spacing=" + guide.spacing : "");
  const current = band?.url === url ? band : null;

  useEffect(() => {
    const controller = new AbortController();
    let src: string | undefined;
    fetch(url, { signal: controller.signal, credentials: "same-origin" })
      .then(async (response) => {
        if (!response.ok || !response.headers.get("content-type")?.includes("image/"))
          throw Error();
        const blob = await response.blob();
        if (controller.signal.aborted) return;
        src = URL.createObjectURL(blob);
        setBand({ url, src, mode: response.headers.get("X-Row-Alignment") ?? "estimate" });
      })
      .catch(() => {
        if (!controller.signal.aborted) setBand({ url });
      });
    return () => {
      controller.abort();
      if (src) URL.revokeObjectURL(src);
    };
  }, [url]);

  useEffect(() => {
    const position = mappedPosition ?? (field && anchors[year]?.[field]);
    const el = viewport.current;
    if (el && follow && typeof position === "number") {
      el.scrollLeft = position * el.scrollWidth - el.clientWidth / 2;
    }
  }, [field, follow, year, mappedPosition, current?.src]);

  function magnify(next: number) {
    const strip = viewport.current;
    if (strip) {
      const midpoint = (strip.scrollLeft + strip.clientWidth / 2) / strip.scrollWidth;
      requestAnimationFrame(() => {
        strip.scrollLeft = midpoint * strip.scrollWidth - strip.clientWidth / 2;
      });
    }
    requestAnimationFrame(() => {
      if (strip) strip.scrollTop = (strip.scrollHeight - strip.clientHeight) / 2;
    });
    setZoom(next);
  }

  return (
    <section className="evidence" aria-label="Scan evidence">
      <div className="split scan-tools">
        <div className="line">
          <strong>
            {year} · Line {line}
          </strong>
          <span aria-live="polite">
            {!current
              ? "Locating row…"
              : !current.src
                ? "Check the full scan"
                : current.mode === "layout"
                  ? "Saved layout · verify the printed number"
                  : current.mode === "grid"
                    ? "Grid aligned · verify the printed number"
                    : current.mode === "manual"
                      ? guide && !center && !offset
                        ? "Page guides · verify the printed number"
                        : "Adjusted view"
                      : "Estimated position · verify on scan"}
          </span>
        </div>
        <div className="line controls">
          <button
            type="button"
            aria-label="Zoom out"
            disabled={zoom <= 1}
            onClick={() => magnify(zoom - 0.5)}
          >
            <Minus />
          </button>
          <span>{Math.round(zoom * 100)}%</span>
          <button
            type="button"
            aria-label="Zoom in"
            disabled={zoom >= 4}
            onClick={() => magnify(zoom + 0.5)}
          >
            <Plus />
          </button>
          <button
            type="button"
            aria-label="Move focus up a quarter row"
            title="Move up a quarter row"
            disabled={offset <= -5}
            onClick={() => shift(offset - 0.25)}
          >
            <ChevronUp />
          </button>
          <button
            type="button"
            aria-label="Move focus down a quarter row"
            title="Move down a quarter row"
            disabled={offset >= 5}
            onClick={() => shift(offset + 0.25)}
          >
            <ChevronDown />
          </button>
          <button
            type="button"
            aria-label="Reset scan view"
            title="Reset scan view"
            onClick={() => {
              shift(0);
              setCenter(null);
              setZoom(1);
              viewport.current?.scrollTo(0, 0);
            }}
          >
            <RotateCcw />
          </button>
          <button
            type="button"
            onClick={() => {
              setMark(false);
              setNumber(String(line));
              setError("");
              dialog.current?.showModal();
            }}
          >
            <LocateFixed />
            Find on scan
          </button>
        </div>
      </div>
      <div ref={viewport} className="crop" tabIndex={0} aria-label="Scroll across the census row">
        {current?.src ? (
          <div
            className={"row-band" + (showContext ? " clear" : "")}
            style={{ width: zoom * 100 + "%", minWidth: zoom * 960 }}
          >
            <img
              onLoad={() => {
                const strip = viewport.current;
                if (strip) strip.scrollTop = (strip.scrollHeight - strip.clientHeight) / 2;
              }}
              src={current.src}
              alt={"Complete census row " + line}
            />
          </div>
        ) : (
          <div className="scan-message">
            {current
              ? "Row unavailable. Choose Find on scan to select it manually."
              : "Reading the scan…"}
          </div>
        )}
        <noscript>
          <img src={url} alt={"Census line " + line + " in the middle of three rows"} />
        </noscript>
      </div>
      <div className="split scan-foot">
        <button
          type="button"
          aria-pressed={showContext}
          onClick={() => setShowContext(!showContext)}
        >
          {showContext ? "Highlight target row" : "Show adjacent rows clearly"}
        </button>
        {(anchors[year] || mappedPosition != null) && field && (
          <button type="button" aria-pressed={follow} onClick={() => setFollow(!follow)}>
            {follow ? "Following field" : "Follow field"}
          </button>
        )}
        <a
          href={base + "/layout?line=" + line}
          target="_blank"
          rel="noreferrer"
          title="Opens in a new tab. Reopen this row to see new mappings."
        >
          Edit rows &amp; fields
        </a>
        <a href={base + "/image"} target="_blank" rel="noreferrer">
          Open original scan
        </a>
      </div>
      <dialog ref={dialog} className="scan-picker" aria-label="Find row on scan">
        <div className="split">
          <strong>Find line {line}</strong>
          <button
            type="button"
            className="secondary"
            aria-label="Close scan"
            onClick={() => dialog.current?.close()}
          >
            <X />
          </button>
        </div>
        <div className="line guide-tools">
          <button
            type="button"
            aria-pressed={mark}
            onClick={() => {
              if (mark) dialog.current?.close();
              setMark(!mark);
              setError("");
            }}
          >
            {mark ? "Finish marking guides" : "Calibrate multiple rows"}
          </button>
          {mark && (
            <label>
              Printed line{" "}
              <input
                inputMode="numeric"
                value={number}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    e.stopPropagation();
                  }
                }}
                onChange={(e) => setNumber(e.target.value)}
              />
            </label>
          )}
          {guides.map((g) => (
            <button
              type="button"
              key={g.line}
              aria-label={"Remove guide " + g.line}
              onClick={() => updateGuides(guides.filter((p) => p !== g))}
            >
              {g.line} ×
            </button>
          ))}
          {guides.length > 0 && (
            <button type="button" onClick={() => updateGuides([])}>
              Clear guides
            </button>
          )}
        </div>
        <p>
          {mark
            ? "Enter a line number and click its center. Repeat at the same column for another line. Guides estimate evenly spaced rows between them on this scan in this tab only. Add more where spacing changes."
            : "Click the middle of the row to center this view. The line number and saved data stay unchanged."}
        </p>
        {error && <p role="alert">{error}</p>}
        <div className="guide-image">
          <img
            loading="lazy"
            alt="Original scan for row selection"
            src={base + "/image"}
            onClick={(e) => {
              const rect = e.currentTarget.getBoundingClientRect();
              const p = {
                x: (e.clientX - rect.left) / rect.width,
                y: (e.clientY - rect.top) / rect.height,
              };
              if (mark) {
                const n = +number;
                if (!Number.isInteger(n) || n < 1 || n > (year === 1950 ? 30 : 100)) {
                  setError("Enter a valid printed line number.");
                  return;
                }
                const next = [...guides.filter((g) => g.line !== n), { line: n, ...p }].sort(
                  (a, b) => a.line - b.line,
                );
                for (let i = 1; i < next.length; i++) {
                  const a = next[i - 1],
                    b = next[i];
                  const gap = (b.y - a.y) / (b.line - a.line);
                  if (gap < 0.001 || gap > 0.15) {
                    setError(
                      "Check the spacing and order. Line numbers must increase down this section.",
                    );
                    return;
                  }
                }
                updateGuides(next);
                setNumber("");
                return;
              }
              setCenter(p);
              shift(0);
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
    </section>
  );
}
