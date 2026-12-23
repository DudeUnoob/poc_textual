import { useEffect, useState } from "react";
import {
  ChevronsUpDown,
  Keyboard,
  KeyRound,
  Layers,
  LayoutTemplate,
  LogOut,
  Monitor,
  Moon,
  PanelLeft,
  Search,
  Sun,
  Table2,
  Users,
} from "lucide-react";
import { Avatar, Menu, Post, useSession } from "./ui";
import { openCommand, openKeys } from "./command";
import { pref, setPref, sideIsOpen, toggleSide } from "../lib/prefs";

export const places = [
  {
    href: "/",
    name: "Batches",
    icon: <Layers />,
    routes: ["/dashboard", "/batch", "/review", "/coverage", "/comparison", "/export", "/policy"],
  },
  {
    href: "/layouts",
    name: "Templates",
    icon: <LayoutTemplate />,
    routes: ["/layout", "/transcription"],
  },
  { href: "/spreadsheets", name: "Spreadsheets", icon: <Table2 />, routes: ["/spreadsheets"] },
  { href: "/admin/users", name: "Accounts", icon: <Users />, routes: ["/accounts"], admin: true },
];

/** A ruled page, and the rule lying over the line being read. */
export function Mark() {
  return (
    <svg viewBox="0 0 32 32" aria-hidden="true">
      <rect width="32" height="32" rx="8" fill="var(--slate-grey)" />
      <path
        d="M8.5 7.6h15M8.5 24.4h15"
        stroke="var(--tea-green)"
        strokeWidth="2.3"
        strokeLinecap="round"
      />
      <g>
        <rect x="4.5" y="11.6" width="23" height="8.8" rx="2.6" fill="var(--porcelain)" />
        <path
          d="M8.6 17.7c1.5-4.3 3.4-4.7 3.2-1.6s1.5 2.1 2.6-.5 2.8-2.5 2.6 0 1.5 2 2.6-.4c.7-1.4 1.8-1.7 3.4-.4"
          fill="none"
          stroke="var(--brand-700)"
          strokeWidth="1.9"
          strokeLinecap="round"
        />
      </g>
    </svg>
  );
}
export function Brand() {
  return (
    <a className="brand" href="/" aria-label="Records Workbench">
      <Mark />
      <span>Records Workbench</span>
    </a>
  );
}

/** One kind of record from one year or period, and how many batches hold it. */
export type Collection = { record_type: string; when: string; batches: number };

/** Whatever has been imported, by kind. The years or periods of a kind open under it. */
function Collections({
  items,
  record,
  period,
}: {
  items: Collection[];
  record?: string;
  period?: string;
}) {
  const kinds = [...new Set(items.map((c) => c.record_type))];
  const href = (kind: string, when = "") =>
    "/?" + new URLSearchParams({ tab: "all", record: kind, ...(when && { when }) });
  return (
    <section className="kinds" aria-labelledby="kinds">
      <h2 id="kinds">Records</h2>
      <ul>
        {kinds.map((kind) => {
          const own = items.filter((c) => c.record_type === kind);
          const dated = own.filter((c) => c.when);
          return (
            <li key={kind}>
              <a
                href={href(kind)}
                aria-current={record === kind && !period ? "true" : undefined}
                title={kind}
              >
                <span>{kind}</span>
                <span>{own.reduce((n, c) => n + c.batches, 0)}</span>
              </a>
              {dated.length > 0 && (record === kind || kinds.length === 1) && (
                <ul>
                  {dated.map((c) => (
                    <li key={c.when}>
                      <a
                        href={href(kind, c.when)}
                        aria-current={record === kind && period === c.when ? "true" : undefined}
                      >
                        <span>{c.when}</span>
                        <span>{c.batches}</span>
                      </a>
                    </li>
                  ))}
                </ul>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

/** Follow the computer, or stay light or dark. */
function Theme() {
  const [theme, setTheme] = useState<string | null>();
  useEffect(() => setTheme(pref("theme")), []);
  const choices = [
    [null, "System", <Monitor key="m" />],
    ["light", "Light", <Sun key="s" />],
    ["dark", "Dark", <Moon key="d" />],
  ] as const;
  return (
    <div className="theme" role="group" aria-label="Theme">
      <div className="switch">
        {choices.map(([value, name, icon]) => (
          <button
            key={name}
            type="button"
            data-stay=""
            aria-pressed={theme === value}
            onClick={() => {
              setTheme(value);
              setPref("theme", value);
            }}
          >
            {icon}
            {name}
          </button>
        ))}
      </div>
    </div>
  );
}

function SideToggle() {
  const [open, setOpen] = useState<boolean>();
  const { visit } = useSession();
  useEffect(() => {
    const read = () => setOpen(sideIsOpen());
    read();
    // The [ key and other tabs change it too.
    const watch = new MutationObserver(read);
    watch.observe(document.documentElement, { attributeFilter: ["data-side", "data-side-wide"] });
    return () => watch.disconnect();
    // Some pages keep a sidebar state of their own.
  }, [visit]);
  const name = open === false ? "Show the sidebar" : "Hide the sidebar";
  return (
    <button
      type="button"
      className="plain side-toggle"
      aria-label={name}
      aria-expanded={open}
      title={name}
      data-keys="["
      onClick={toggleSide}
    >
      <PanelLeft />
    </button>
  );
}

export function Side({
  route,
  collections,
  record,
  period,
}: {
  route: string;
  collections: Collection[];
  record?: string;
  period?: string;
}) {
  const { user } = useSession();
  const links = (tips: boolean) =>
    places
      .filter((p) => !user.must_change_password && (!p.admin || user.role === "admin"))
      .map((p) => (
        <a
          key={p.href}
          href={p.href}
          title={tips ? p.name : undefined}
          aria-current={p.routes.includes(route) && !record ? "page" : undefined}
        >
          {p.icon}
          <span>{p.name}</span>
        </a>
      ));
  return (
    <>
      <header className="side">
        <div className="side-in">
          <div className="side-top">
            <Brand />
            <SideToggle />
          </div>
          {!user.must_change_password && (
            <>
              <button
                type="button"
                className="jump"
                aria-keyshortcuts="Control+K Meta+K"
                title="Find or do anything"
                data-keys="Ctrl K"
                onClick={openCommand}
              >
                <Search />
                <span>Find or do anything</span>
                <kbd>Ctrl K</kbd>
              </button>
              <nav aria-label="Main">{links(true)}</nav>
              {collections.length > 0 && (
                <Collections items={collections} record={record} period={period} />
              )}
            </>
          )}
          <Menu
            className="account"
            label={"Account for " + user.email}
            summary={
              <>
                <Avatar email={user.email} />
                <span className="email">{user.email}</span>
                <ChevronsUpDown />
              </>
            }
          >
            <small>{user.email}</small>
            <div className="account-places">{links(false)}</div>
            <Theme />
            <hr />
            <button type="button" onClick={openKeys}>
              <Keyboard />
              Keyboard shortcuts <kbd>?</kbd>
            </button>
            <a href="/account/password">
              <KeyRound />
              Change password
            </a>
            <hr />
            <Post to="/logout">
              <button>
                <LogOut />
                Sign out
              </button>
            </Post>
          </Menu>
        </div>
      </header>
      {!user.must_change_password && (
        <nav className="tabbar" aria-label="Main places">
          {links(false)}
        </nav>
      )}
    </>
  );
}
