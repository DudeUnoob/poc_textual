import { useCallback, useEffect, useRef, useState, type ComponentType } from "react";
import { flushSync } from "react-dom";
import Router from "next/router";
import { ask, unask } from "../components/confirm";
import { changed, isOld, isOvertaken, keep, keyOf, meet, placeOf, read, recall } from "./views";
import type { Place, Props, View } from "./views";

// TypeScript does not describe the Navigation API yet. This is the part used here.
type NavigateEvent = Event & {
  canIntercept: boolean;
  hashChange: boolean;
  downloadRequest: string | null;
  formData: FormData | null;
  navigationType: "push" | "replace" | "reload" | "traverse";
  destination: { url: string; key: string; sameDocument: boolean };
  intercept(options: {
    handler: () => Promise<void>;
    focusReset: "after-transition" | "manual";
    scroll: "after-transition" | "manual";
  }): void;
};
type Outcome = { committed: Promise<unknown>; finished: Promise<unknown> };
type Navigation = EventTarget & {
  navigate(url: string, options: { history: "push" | "replace" }): Outcome;
  traverseTo(key: string): Outcome;
  currentEntry: { key: string } | null;
};
const navigation = () => (window as unknown as { navigation?: Navigation }).navigation;

const guards = new Set<() => boolean>();
/** While `unsaved` says there is work to lose, leaving the page asks first. */
export function useGuard(unsaved: () => boolean) {
  const now = useRef(unsaved);
  now.current = unsaved;
  useEffect(() => {
    const guard = () => now.current();
    guards.add(guard);
    return () => void guards.delete(guard);
  }, []);
}
/** A move that gives way to a later one rejects, and nobody is waiting to hear it. */
const quiet = (move: Outcome) =>
  [move.committed, move.finished].forEach((part) => part.catch(() => {}));
const isUnsaved = () => [...guards].some((guard) => guard());

/** Whether this screen is still the one on show, for work that finishes after somebody moved on. */
export function useHere() {
  const here = useRef(false);
  useEffect(() => {
    here.current = true;
    return () => void (here.current = false);
  }, []);
  return useCallback(() => here.current, []);
}

/** Whether a shortcut has no page to act on: a dialog covers it, or somebody has left it and the
    next one is still loading. */
export const isAway = () => !!document.querySelector("dialog[open], #main[inert]");

/** A screen as it is drawn. A new `id` starts it afresh, and the same one keeps its state. */
type Shown = { id: string; name: string; Screen: ComponentType<any>; props: Props };
export type Stage = { now: Shown; held?: Shown; visit: number };

const question = {
  title: "Leave without saving?",
  body: "What you changed on this page is lost.",
  action: "Leave the page",
  danger: true,
};

/** Moves between pages without loading a document. The browser reports every link, form, menu
    choice and Back button in one event, so screens go on using ordinary addresses. Where that
    event is missing, or without JavaScript, each address loads as a page of its own. */
export function useStage(name: string, Screen: ComponentType<any>, props: Props): Stage {
  const [stage, setStage] = useState<Stage>(() => {
    const now = { id: "first", name, Screen, props };
    return { now, held: name === "spreadsheets" ? now : undefined, visit: 0 };
  });

  useEffect(() => meet(props.user), []);
  useEffect(() => {
    // Next would answer the Back button too, by asking for files that are never served here.
    Router.beforePopState(() => false);
    const start = new URL(location.href),
      first = placeOf(start),
      nav = navigation();
    // Held work is off the page, so its own guard is not there to speak for it.
    let parked = false;
    const leaving = (e: BeforeUnloadEvent) => {
      if (parked || isUnsaved()) e.preventDefault();
    };
    window.addEventListener("beforeunload", leaving);
    // The answer to a form, or an error, sits at an address that may not open again.
    if (!nav || !first || !props.read)
      return () => window.removeEventListener("beforeunload", leaving);

    let current = keyOf(first, start),
      place = first,
      latest = 0,
      shownAt = nav.currentEntry?.key;
    // A move made here is reported at once, so these hold only while it is being made.
    let agreed = false,
      asDocument = false,
      arrived: View | undefined;
    const move = (url: string, how: "push" | "replace") =>
      quiet(nav.navigate(url, { history: how }));

    // The same id keeps a screen's state. A page people act on starts afresh from each reading.
    const idOf = (p: Place, url: URL, visit: number, at: number) =>
      url.pathname + (p.kind === "once" ? "#" + visit : p.kind === "exact" ? "@" + at : "");
    const firstId = idOf(first, start, 0, 0);
    if (first.kind !== "once") keep(current, { name, Screen, props, at: 0, came: 0 });

    const draw = (view: View, to: Place, url: URL, visit: number) =>
      setStage((was) => {
        const id = idOf(to, url, visit, view.at);
        const now: Shown = {
          id: id === firstId ? "first" : id,
          name: view.name,
          Screen: view.Screen,
          props: { ...view.props, ...to.from?.(url.searchParams) },
        };
        return { now, held: to.kind === "hold" ? now : was.held, visit };
      });

    /** The wait is over, or something else was asked for. */
    function settle() {
      delete document.documentElement.dataset.busy;
      document.getElementById("main")!.inert = false;
      return ++latest;
    }
    /** Read a page that is not at hand. Once the old page is `left`, nothing more can be typed or
        saved there. Otherwise a save made there meanwhile is waited for, and the page read again. */
    async function wait(url: URL, to: Place, left: boolean) {
      const visit = settle();
      document.documentElement.dataset.busy = "";
      document.getElementById("main")!.inert = left;
      const acting = to.kind === "exact" || to.kind === "once";
      let view: View | undefined;
      do {
        view = await read(url, to).catch(() => undefined);
        if (visit !== latest) return "late";
      } while (acting && view && isOvertaken(view));
      settle();
      return view;
    }

    /** Load first and move after, so the address and the page change together. */
    async function open(url: URL, to: Place, how: "push" | "replace", sure: boolean) {
      const view = await wait(url, to, sure);
      if (view === "late") return;
      agreed = sure;
      arrived = view;
      // Only the server can answer this one, so the browser loads it as a document.
      asDocument = !view;
      move(view?.movedTo ?? url.href, how);
      agreed = asDocument = false;
      arrived = undefined;
    }

    function show(view: View, url: URL, to: Place, again: boolean) {
      const visit = settle();
      if (to.kind === "hold") parked = false;
      else if (place.kind === "hold") parked = isUnsaved();
      current = keyOf(to, url);
      place = to;
      shownAt = nav!.currentEntry?.key;
      // Drawn before this returns, so the browser finds the page tall enough to scroll back to.
      flushSync(() => draw(view, to, url, visit));
      const lasting = !to.kind || to.kind === "hold";
      if (lasting && (again || isOld(view))) void refresh(url, to, visit);
      quietly(preload);
    }
    /** Bring a page that was shown from memory up to date. */
    async function refresh(url: URL, to: Place, visit: number): Promise<void> {
      const view = await read(url, to).catch(() => null);
      if (view === null || visit !== latest) return;
      if (!view) return location.reload();
      if (isOvertaken(view)) return refresh(url, to, visit);
      // A filter in the address may have changed since.
      draw(view, to, to.from ? new URL(location.href) : url, visit);
    }

    /** Back and Forward. The browser has changed the address already, so this one undoes it when
        somebody stays. Pressed again while the question is open, only the last press counts. */
    async function back(url: URL, to: Place, unsaved: boolean) {
      if (unsaved) {
        const press = latest;
        const yes = await ask(question);
        if (press !== latest) return;
        if (!yes) return quiet(nav!.traverseTo(shownAt!));
      }
      let view = to.kind === "once" ? undefined : recall(to, url);
      if (!view) {
        const found = await wait(url, to, true);
        if (found === "late") return;
        if (!found) return location.reload();
        view = found;
      }
      show(view, url, to, false);
    }

    function onNavigate(event: Event) {
      const e = event as NavigateEvent;
      const { url: href, sameDocument } = e.destination;
      const traverse = e.navigationType === "traverse";
      // A screen that rewrites its own address has not gone anywhere, and nor has a download.
      if (e.hashChange || e.downloadRequest !== null || (sameDocument && !traverse)) return;
      const url = new URL(href),
        to = placeOf(url);
      if (!to || !e.canIntercept || e.formData || asDocument || e.navigationType === "reload")
        return void settle(); // The browser's own load wins over one that is still under way.
      const same = to.kind !== "once" && keyOf(to, url) === current;
      // Somebody who has left for one page and picks another was already asked.
      const sure = agreed || document.getElementById("main")!.inert;
      const unsaved = !same && !sure && place.kind !== "hold" && isUnsaved();
      if (traverse) {
        // The way back to a page somebody chose to stay on. It is still there.
        const stay = e.destination.key === shownAt;
        e.intercept({
          focusReset: stay ? "manual" : "after-transition",
          scroll: stay ? "manual" : "after-transition",
          handler: async () => {
            settle();
            unask();
            if (!stay) await back(url, to, unsaved);
          },
        });
        return;
      }
      const how = e.navigationType === "replace" ? "replace" : "push";
      if (unsaved) {
        e.preventDefault();
        void ask(question).then((yes) => {
          if (!yes) return;
          agreed = true;
          move(href, how);
          agreed = false;
        });
        return;
      }
      const again = href === location.href;
      const known =
        to.kind === "once" || (again && to.kind === "exact") ? undefined : recall(to, url);
      const view = arrived ?? known;
      if (!view) {
        e.preventDefault();
        void open(url, to, how, sure);
        return;
      }
      const within = !to.kind && url.pathname === location.pathname;
      e.intercept({
        focusReset: within ? "manual" : "after-transition",
        scroll: within && to.from ? "manual" : "after-transition",
        handler: async () => show(view, url, to, again),
      });
    }

    const quietly = (work: () => void) =>
      "requestIdleCallback" in window
        ? requestIdleCallback(work, { timeout: 2000 })
        : setTimeout(work, 300);
    async function warm(link: HTMLAnchorElement, always: boolean) {
      const url = new URL(link.href, location.href),
        to = url.origin === location.origin && !link.target && placeOf(url);
      if (!to || to.kind === "once") return;
      const view = recall(to, url);
      if (!view || (always && isOld(view))) await read(url, to).catch(() => {});
    }
    /** Load what the tabs and the sidebar lead to, one at a time, before anybody asks. */
    async function preload() {
      const visit = latest;
      for (const link of document.querySelectorAll<HTMLAnchorElement>("nav a[href]")) {
        if (visit !== latest) return;
        await warm(link, false);
      }
    }
    // Pointing at a link, or reaching it with Tab, is notice enough to have its page ready.
    const near = (e: Event) => {
      const link = e.target instanceof Element && e.target.closest<HTMLAnchorElement>("a[href]");
      if (link) void warm(link, true);
    };
    nav.addEventListener("navigate", onNavigate);
    document.addEventListener("pointerover", near);
    document.addEventListener("focusin", near);
    // Anything may have happened in another tab, signing out included.
    window.addEventListener("focus", changed);
    quietly(preload);
    return () => {
      window.removeEventListener("beforeunload", leaving);
      nav.removeEventListener("navigate", onNavigate);
      document.removeEventListener("pointerover", near);
      document.removeEventListener("focusin", near);
      window.removeEventListener("focus", changed);
    };
    // The document's first page. Every later one arrives through the listener.
  }, []);
  return stage;
}
