import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  CornerDownLeft,
  Keyboard,
  KeyRound,
  Layers,
  LogOut,
  Monitor,
  Moon,
  Search,
  Sun,
  X,
} from "lucide-react";
import { useSession } from "./ui";
import { places } from "./shell";
import { pref, setPref, toggleSide } from "../lib/prefs";
import { score } from "../lib/match";
import { kindOf, placeOf, type Described } from "../lib/types";

export type Command = {
  id: string;
  name: string;
  hint?: string;
  icon?: ReactNode;
  keys?: string;
  href?: string;
  run?: () => void;
};
type Group = { name: string; items: Command[] };
type Jump = { batches: (Described & { id: number; name: string })[]; failed?: boolean };
type Recent = { id: number; name: string };

/** Commands a screen adds while it is open. Read each time the menu opens, so they are current. */
const offered = new Set<{ current: Command[] }>();
export function useCommands(commands: Command[]) {
  const own = useRef(commands);
  own.current = commands;
  useEffect(() => {
    offered.add(own);
    return () => {
      offered.delete(own);
    };
  }, []);
}

/** Lines for the shortcuts sheet that only hold on one screen. */
export type Keys = [what: string, keys: string][];
const listed = new Set<{ current: { name: string; keys: Keys } }>();
export function useKeysList(name: string, keys: Keys) {
  const own = useRef({ name, keys });
  own.current = { name, keys };
  useEffect(() => {
    listed.add(own);
    return () => {
      listed.delete(own);
    };
  }, []);
}

let openers: { command: () => void; keys: () => void } | undefined;
export const openCommand = () => openers?.command();
export const openKeys = () => openers?.keys();

const RECENT = "recent-batches";
function recents(): Recent[] {
  try {
    const saved: unknown = JSON.parse(localStorage.getItem(RECENT) ?? "[]");
    return Array.isArray(saved)
      ? saved.filter((r) => Number.isInteger(r?.id) && typeof r.name === "string")
      : [];
  } catch {
    return [];
  }
}
export function remember(batch: Recent) {
  try {
    const rest = recents().filter((r) => r.id !== batch.id);
    localStorage.setItem(
      RECENT,
      JSON.stringify([{ id: batch.id, name: batch.name }, ...rest].slice(0, 6)),
    );
  } catch {
    /* Without storage the list starts empty every time. */
  }
}
export function forget() {
  try {
    localStorage.removeItem(RECENT);
  } catch {
    /* Nothing was kept. */
  }
}

/** "3 12", "page 3 line 12" and "p3 l12" all name a row. */
function rowIn(text: string) {
  const found = /^\s*(?:p(?:age)?\.?\s*)?(\d{1,5})[\s,:/-]+(?:l(?:ine)?\.?\s*)?(\d{1,3})\s*$/i.exec(
    text,
  );
  return found && { page: Number(found[1]), line: Number(found[2]) };
}
const typing = (el: EventTarget | null) =>
  el instanceof HTMLElement &&
  (el.isContentEditable || el.matches("input:not([type=checkbox],[type=range]), textarea, select"));

const everywhere: Keys = [
  ["Open the command menu", "Ctrl K"],
  ["Find on this page", "/"],
  ["Show or hide the sidebar", "["],
  ["Show this list", "?"],
  ["Close what is open", "Esc"],
];

export function Commands({ batch }: { batch?: { id: number; name: string } }) {
  const { user, csrf } = useSession();
  const menu = useRef<HTMLDialogElement>(null),
    sheet = useRef<HTMLDialogElement>(null),
    list = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [at, setAt] = useState(0);
  const [jump, setJump] = useState<Jump>();
  const [letters, setLetters] = useState(true);
  const [sections, setSections] = useState<{ name: string; keys: Keys }[]>([]);

  useEffect(() => {
    if (batch) remember(batch);
    setLetters(pref("letter-keys") !== "off");
  }, [batch?.id, batch?.name]);

  useEffect(() => {
    const command = () => {
      if (menu.current?.open) return menu.current.close();
      if (document.querySelector("dialog[open]")) return;
      setQuery("");
      setAt(0);
      setOpen(true);
      menu.current?.showModal();
      fetch("/jump", { headers: { Accept: "application/json" } })
        .then((r) => (r.ok ? r.json() : Promise.reject()))
        .then(setJump, () => setJump((had) => had ?? { batches: [], failed: true }));
    };
    const keys = () => {
      if (menu.current?.open) menu.current.close();
      setSections([...listed].map((l) => l.current));
      if (!document.querySelector("dialog[open]")) sheet.current?.showModal();
    };
    openers = { command, keys };
    const onKey = (e: KeyboardEvent) => {
      if (e.isComposing) return;
      if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "k") {
        e.preventDefault();
        return command();
      }
      if (e.ctrlKey || e.metaKey || e.altKey || typing(e.target)) return;
      if (pref("letter-keys") === "off" || document.querySelector("dialog[open]")) return;
      if (e.key === "?") keys();
      else if (e.key === "[") toggleSide();
      else if (e.key === "/") {
        const field = document.querySelector<HTMLElement>("[data-search]");
        if (field) field.focus();
        else command();
      } else return;
      e.preventDefault();
    };
    document.addEventListener("keydown", onKey);
    return () => {
      openers = undefined;
      document.removeEventListener("keydown", onKey);
    };
  }, []);

  const groups = useMemo((): Group[] => {
    if (!open) return [];
    const row = batch && rowIn(query);
    const theme = (value: string | null, name: string, icon: ReactNode): Command => ({
      id: "theme-" + name,
      name: name + " theme",
      hint: "Appearance",
      icon,
      run: () => setPref("theme", value),
    });
    const known = jump?.batches ?? [];
    const toBatch = (b: Jump["batches"][number]): Command => ({
      id: "batch-" + b.id,
      name: b.name,
      hint: [kindOf(b), placeOf(b)].filter(Boolean).join(" · "),
      icon: <Layers />,
      href: "/batches/" + b.id,
    });
    const remembered = (r: Recent): Command => ({
      id: "batch-" + r.id,
      name: r.name,
      icon: <Layers />,
      href: "/batches/" + r.id,
    });
    const all: Group[] = [
      { name: batch ? batch.name : "This page", items: [...offered].flatMap((o) => o.current) },
      {
        name: "Go to",
        items: places
          .filter((p) => !p.admin || user.role === "admin")
          .map((p) => ({ id: p.href, name: p.name, icon: p.icon, href: p.href })),
      },
      { name: "Batches", items: known.map(toBatch) },
      {
        name: "Workbench",
        items: [
          theme("light", "Light", <Sun />),
          theme("dark", "Dark", <Moon />),
          theme(null, "System", <Monitor />),
          {
            id: "keys",
            name: "Keyboard shortcuts",
            icon: <Keyboard />,
            keys: "?",
            run: openKeys,
          },
          {
            id: "password",
            name: "Change password",
            icon: <KeyRound />,
            href: "/account/password",
          },
          {
            id: "out",
            name: "Sign out",
            icon: <LogOut />,
            run: () => {
              const form = document.createElement("form");
              form.method = "post";
              form.action = "/logout";
              const token = Object.assign(document.createElement("input"), {
                type: "hidden",
                name: "csrf_token",
                value: csrf,
              });
              form.append(token);
              document.body.append(form);
              form.requestSubmit();
            },
          },
        ],
      },
    ];
    if (!query.trim()) {
      const last = recents().filter((r) => r.id !== batch?.id);
      // Until the list arrives, the remembered names stand in. After that a deleted batch is gone.
      const current = jump && !jump.failed;
      all[2] = {
        name: "Recent batches",
        items: last
          .flatMap((r) => {
            const b = known.find((b) => b.id === r.id);
            return b ? [toBatch(b)] : current ? [] : [remembered(r)];
          })
          .slice(0, 5),
      };
      return all.filter((g) => g.items.length);
    }
    const found = all
      .map((g) => {
        const items = g.items
          .map((c) => ({
            c,
            s: score(query, c.name) * 2 + score(query, c.name + " " + (c.hint ?? "")),
          }))
          .filter(({ s }) => s > 0)
          .sort((a, b) => b.s - a.s);
        return { name: g.name, items: items.slice(0, 8).map(({ c }) => c), best: items[0]?.s ?? 0 };
      })
      .filter((g) => g.items.length)
      .sort((a, b) => b.best - a.best);
    return row
      ? [
          {
            name: batch.name,
            items: [
              {
                id: "row",
                name: "Page " + row.page + ", line " + row.line,
                hint: "Open this row",
                icon: <CornerDownLeft />,
                href: "/batches/" + batch.id + "/rows/" + row.page + "/" + row.line,
              },
            ],
          },
          ...found,
        ]
      : found;
  }, [open, query, jump, batch, user.role, csrf]);

  const flat = groups.flatMap((g) => g.items);
  const picked = flat[Math.min(at, flat.length - 1)];
  useEffect(() => {
    list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: "nearest" });
  }, [at, query]);
  function choose(command?: Command, away = false) {
    if (!command) return;
    if (command.href && away) return void window.open(command.href, "_blank", "noopener");
    menu.current?.close();
    if (command.href) location.assign(command.href);
    else command.run?.();
  }
  let index = -1;
  return (
    <>
      <dialog
        ref={menu}
        className="command"
        aria-label="Command menu"
        // This arrives late, so the menu may already be open again.
        onClose={(e) => setOpen(e.currentTarget.open)}
        onClick={(e) => e.target === e.currentTarget && menu.current?.close()}
      >
        <div className="command-find">
          <Search />
          <input
            type="text"
            role="combobox"
            aria-expanded="true"
            aria-controls="command-list"
            aria-activedescendant={picked ? "command-" + picked.id : undefined}
            aria-label="Search batches and commands"
            placeholder={
              batch
                ? "Search batches and commands, or type a page and line"
                : "Search batches and commands"
            }
            autoComplete="off"
            spellCheck={false}
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setAt(0);
            }}
            onKeyDown={(e) => {
              if (e.nativeEvent.isComposing) return;
              const by = { ArrowDown: 1, ArrowUp: -1 }[e.key];
              if (by && flat.length) {
                e.preventDefault();
                setAt((Math.min(at, flat.length - 1) + by + flat.length) % flat.length);
              } else if (e.key === "Enter") {
                e.preventDefault();
                choose(picked, e.ctrlKey || e.metaKey);
              }
            }}
          />
          <button
            type="button"
            className="plain"
            aria-label="Close"
            onClick={() => menu.current?.close()}
          >
            <X />
          </button>
        </div>
        <div
          ref={list}
          className="command-list"
          id="command-list"
          role="listbox"
          aria-label="Results"
        >
          {groups.map((g) => (
            <div key={g.name} role="group" aria-label={g.name}>
              <h3 aria-hidden="true">{g.name}</h3>
              {g.items.map((c) => {
                const own = ++index;
                return (
                  <div
                    key={c.id}
                    id={"command-" + c.id}
                    role="option"
                    aria-selected={c === picked}
                    onPointerMove={() => own !== at && setAt(own)}
                    onClick={(e) => choose(c, e.ctrlKey || e.metaKey)}
                  >
                    {c.icon}
                    <b>{c.name}</b>
                    <small>{c.hint}</small>
                    {c.keys?.split(" ").map((key) => (
                      <kbd key={key}>{key}</kbd>
                    ))}
                  </div>
                );
              })}
            </div>
          ))}
        </div>
        <p className="command-none" role="status">
          {jump?.failed
            ? "The batches couldn’t be loaded. Check your connection, then open this menu again."
            : !flat.length &&
              (jump
                ? "Nothing matches “" + query + "”. Try a batch name or a county."
                : "Looking…")}
        </p>
        <div className="command-foot" aria-hidden="true">
          <span>
            <kbd>↑</kbd> <kbd>↓</kbd> move
          </span>
          <span>
            <kbd>Enter</kbd> open
          </span>
          <span>
            <kbd>Esc</kbd> close
          </span>
        </div>
      </dialog>
      <dialog
        ref={sheet}
        aria-labelledby="keys-title"
        onClick={(e) => e.target === e.currentTarget && sheet.current?.close()}
      >
        <div className="split">
          <h2 id="keys-title">Keyboard shortcuts</h2>
          <button
            type="button"
            className="plain"
            aria-label="Close"
            onClick={() => sheet.current?.close()}
          >
            <X />
          </button>
        </div>
        <div className="keys-list">
          {[...sections, { name: "Everywhere", keys: everywhere }].map((s) => (
            <section key={s.name}>
              <h3>{s.name}</h3>
              <dl>
                {s.keys.map(([what, keys]) => (
                  <div key={what}>
                    <dt>{what}</dt>
                    <dd>
                      {keys.split(" ").map((key) => (
                        <kbd key={key}>{key}</kbd>
                      ))}
                    </dd>
                  </div>
                ))}
              </dl>
            </section>
          ))}
          <label className="check">
            <input
              type="checkbox"
              checked={letters}
              onChange={(e) => {
                setLetters(e.target.checked);
                setPref("letter-keys", e.target.checked ? null : "off");
              }}
            />
            <span>
              Use the single keys <kbd>/</kbd> <kbd>[</kbd> <kbd>?</kbd>
              <small> Turn this off if you dictate or use a switch.</small>
            </span>
          </label>
        </div>
      </dialog>
    </>
  );
}
