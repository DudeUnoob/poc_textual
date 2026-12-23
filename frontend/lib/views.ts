import type { ComponentType } from "react";

/** What a page was given to draw. The server sends the same thing inside the first document. */
export type Props = Record<string, any>;
export type View = {
  name: string;
  Screen: ComponentType<any>;
  props: Props;
  /** Where the server sent us on to, when it is not the address we asked for. */
  movedTo?: string;
  /** When it was asked for, and when it came. */
  at: number;
  came: number;
};

/** An address that opens in place. Anything else, such as a download, is left to the browser. */
export type Place = {
  at: RegExp;
  /** Without a kind, a page is shown from memory at once and brought up to date behind it.
      `exact` has forms that act on what it shows, so it is never shown old or changed underfoot.
      `once` is asked for on every visit, because a row is reserved or a version is edited there.
      `hold` stays as it was left, with whatever is open in it. */
  kind?: "exact" | "once" | "hold";
  /** What the address alone decides. Changing only this asks the server for nothing. */
  from?: (query: URLSearchParams) => Props;
};
const places: Place[] = [
  {
    at: /^\/$/,
    from: (q) => ({
      tab: q.get("tab") === "all" ? "all" : "mine",
      record: q.get("record") ?? "",
      when: q.get("when") ?? "",
    }),
  },
  { at: /^\/batches\/\d+(\/coverage)?$/, kind: "exact" },
  { at: /^\/admin\/users$/, kind: "exact" },
  { at: /^\/(layouts|batches\/\d+\/models|account\/password|review-policy|exports\/\d+)$/ },
  { at: /^\/spreadsheets$/, kind: "hold" },
  { at: /^\/layouts\/\d+$/, kind: "once" },
  { at: /^\/batches\/\d+\/(open-row|pages\/\d+\/layout|rows\/\d+\/\d+)$/, kind: "once" },
  { at: /^\/(transcriptions\/\d+\/\d+|review\/(rows\/)?next)$/, kind: "once" },
];
export const placeOf = (url: URL) => places.find((p) => p.at.test(url.pathname));
export const keyOf = (place: Place, url: URL) => url.pathname + (place.from ? "" : url.search);

const screens: Record<string, () => Promise<{ default: ComponentType<any> }>> = {
  accounts: () => import("../pages/accounts"),
  batch: () => import("../pages/batch"),
  comparison: () => import("../pages/comparison"),
  coverage: () => import("../pages/coverage"),
  dashboard: () => import("../pages/dashboard"),
  export: () => import("../pages/export"),
  layout: () => import("../pages/layout"),
  password: () => import("../pages/password"),
  policy: () => import("../pages/policy"),
  review: () => import("../pages/review"),
  spreadsheets: () => import("../pages/spreadsheets"),
  transcription: () => import("../pages/transcription"),
};

// This lives as long as the document. Signing in or out, and every form that leaves the page,
// loads a new one, so nothing here outlasts the person or the change it was read before.
const MOST = 40;
const FRESH = 15_000;
const kept = new Map<string, View>();
const asking = new Map<string, { at: number; answer: Promise<View | undefined> }>();
const saves = new Set<Promise<unknown>>();
let changedAt = 0;

/** Whatever was read before now may be out of date. */
export function changed() {
  changedAt = performance.now();
}
/** Tell the other tabs who is signed in here, and listen for the same. They share one sign-in, so
    when it is somebody else, nothing read before may be shown again without asking the server. */
export function meet(user?: { email: string; role: string }) {
  const me = user ? user.role + " " + user.email : "";
  const tabs = new BroadcastChannel("workbench-user");
  tabs.onmessage = (e) => {
    if (e.data === me) return;
    kept.clear();
    changed();
  };
  tabs.postMessage(me);
  return () => tabs.close();
}
/** Wrap a save that stays on the page. A page that people act on is read only when the save is
    through, so it shows the result, and rows are reserved in the order they were asked for. */
export function untilSaved<T>(answer: Promise<T>): Promise<T> {
  const done = () => {
    saves.delete(answer);
    changed();
  };
  changed();
  saves.add(answer);
  answer.then(done, done);
  return answer;
}

export const isOvertaken = (view: View) => view.at < changedAt;
export const isOld = (view: View) => isOvertaken(view) || performance.now() - view.came > FRESH;
/** The page as it may be shown right now, if it was read before. */
export function recall(place: Place, url: URL) {
  const view = kept.get(keyOf(place, url));
  return view && place.kind === "exact" && isOld(view) ? undefined : view;
}
export function keep(key: string, view: View) {
  if ((kept.get(key)?.at ?? -1) > view.at) return;
  kept.delete(key);
  kept.set(key, view);
  if (kept.size > MOST) kept.delete(kept.keys().next().value!);
}

/** Ask the server for a page. Nothing comes back when only a full load can show the answer:
    signed out, not found, or a newer build than the one that is running. */
export function read(url: URL, place: Place): Promise<View | undefined> {
  const key = keyOf(place, url);
  const under = asking.get(key);
  if (under && under.at >= changedAt && place.kind !== "once") return under.answer;
  const request = { at: performance.now(), answer: ask() };
  asking.set(key, request);
  return request.answer;

  async function ask() {
    try {
      if (place.kind === "exact" || place.kind === "once") await Promise.allSettled(saves);
      const at = performance.now();
      const response = await fetch(url.pathname + url.search, {
        headers: { "X-Workbench-View": "1" },
      });
      const [build, name] = response.headers.get("X-Workbench-View")?.split("/") ?? [];
      const { buildId, props: first } = window.__NEXT_DATA__;
      if (!response.ok || !screens[name] || build !== buildId) return;
      const [props, { default: Screen }] = await Promise.all([response.json(), screens[name]()]);
      // Somebody else signed in from another tab, or this person's role was changed.
      const { user } = first.pageProps;
      if (props.user?.email !== user?.email || props.user?.role !== user?.role) return;
      const movedTo = response.redirected ? response.url : undefined;
      const view: View = { name, Screen, props, at, came: performance.now(), movedTo };
      if (place.kind !== "once") keep(key, view);
      return view;
    } finally {
      if (asking.get(key) === request) asking.delete(key);
    }
  }
}
