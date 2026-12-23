import { useEffect, useRef, useState } from "react";

export type Point = { x: number; y: number };
export type Guide = Point & { line: number };

// Never extrapolate across the footer, a gap in numbering or a different page.
export function interpolate(guides: Guide[], line: number) {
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

/** Tab storage that survives a full or blocked store. */
export function useTabStore<T>(key: string, empty: T, valid: (saved: unknown) => saved is T) {
  const [value, setValue] = useState(empty);
  useEffect(() => {
    try {
      const saved: unknown = JSON.parse(sessionStorage.getItem(key) ?? "null");
      if (valid(saved)) setValue(saved);
    } catch {
      /* Private browsing can restrict tab storage. */
    }
    // The key alone decides what is loaded.
  }, [key]);
  /** Returns false when the value will only last as long as this screen. */
  function store(next: T) {
    setValue(next);
    try {
      sessionStorage.setItem(key, JSON.stringify(next));
      return true;
    } catch {
      return false;
    }
  }
  return [value, store] as const;
}

type Strip = { src: string; mode: string };
const strips = new Map<string, Promise<Strip>>();
const KEPT = 6;

/** Fetch a row strip once and keep the last few, so the next line is ready before it is needed. */
export function loadStrip(url: string): Promise<Strip> {
  const known = strips.get(url);
  if (known) return known;
  const strip = fetch(url, { credentials: "same-origin" }).then(async (response) => {
    if (!response.ok || !response.headers.get("content-type")?.includes("image/")) throw Error();
    return {
      src: URL.createObjectURL(await response.blob()),
      mode: response.headers.get("X-Row-Alignment") ?? "estimate",
    };
  });
  strips.set(url, strip);
  strip.catch(() => strips.delete(url));
  for (const [old, waiting] of strips) {
    if (strips.size <= KEPT) break;
    strips.delete(old);
    void waiting.then((s) => URL.revokeObjectURL(s.src)).catch(() => {});
  }
  return strip;
}

/** The strip for this address. The previous one stays on screen until the new one arrives. */
export function useStrip(url: string) {
  const [shown, show] = useState<{ url: string; strip?: Strip }>();
  useEffect(() => {
    let current = true;
    loadStrip(url).then(
      (strip) => current && show({ url, strip }),
      () => current && show({ url }),
    );
    return () => {
      current = false;
    };
  }, [url]);
  return { strip: shown?.strip, ready: shown?.url === url };
}

export function useBox<T extends HTMLElement>() {
  const ref = useRef<T>(null);
  const [box, setBox] = useState({ width: 0, height: 0 });
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const watch = new ResizeObserver(() =>
      setBox({ width: el.clientWidth, height: el.clientHeight }),
    );
    watch.observe(el);
    return () => watch.disconnect();
  }, []);
  return [ref, box] as const;
}
export const calm = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
