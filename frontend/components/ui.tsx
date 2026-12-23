import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import Head from "next/head";
import {
  ArrowLeft,
  Check,
  ChevronsUpDown,
  Eye,
  EyeOff,
  KeyRound,
  Layers,
  LayoutTemplate,
  LogOut,
  Table2,
  TriangleAlert,
  Users,
} from "lucide-react";

export type User = { email: string; role: string; must_change_password: boolean };
export const Session = createContext<{ user: User; csrf: string }>({
  user: { email: "", role: "", must_change_password: false },
  csrf: "",
});
export const useSession = () => useContext(Session);

export function Title({ children }: { children: string }) {
  return (
    <Head>
      <title>{children + " · Records Workbench"}</title>
    </Head>
  );
}
export function Hidden({ values }: { values: Record<string, string | number | null | undefined> }) {
  return (
    <>
      {Object.entries(values).map(([name, value]) => (
        <input key={name} type="hidden" name={name} value={value ?? ""} />
      ))}
    </>
  );
}
export function Token() {
  return <Hidden values={{ csrf_token: useSession().csrf }} />;
}
export function Post({
  to,
  children,
  className,
  confirm,
}: {
  to: string;
  children: ReactNode;
  className?: string;
  confirm?: string;
}) {
  return (
    <form
      method="post"
      action={to}
      className={className}
      onSubmit={(e) => {
        if (confirm && !window.confirm(confirm)) e.preventDefault();
      }}
    >
      <Token />
      {children}
    </form>
  );
}

/** Ruled lines with one marked: the row being read. */
export function Brand() {
  return (
    <a className="brand" href="/" aria-label="Records Workbench">
      <svg viewBox="0 0 32 32" aria-hidden="true">
        <rect width="32" height="32" rx="8" fill="#17181c" />
        <path d="M8 9h16M8 23h16" stroke="#8b8e98" strokeWidth="2.4" strokeLinecap="round" />
        <rect x="5" y="12.5" width="22" height="7" rx="2.2" fill="#ffd43b" />
      </svg>
      <span>Records Workbench</span>
    </a>
  );
}
export function initials(email: string) {
  const local = email.split("@")[0],
    parts = local.split(/[._-]+/).filter(Boolean);
  return (parts.length > 1 ? parts[0][0] + parts[1][0] : local.slice(0, 2)).toUpperCase();
}
/** Close an open menu on Escape or when focus leaves it. */
export function Menu({
  label,
  children,
  className = "",
  summary,
}: {
  label: string;
  children: ReactNode;
  className?: string;
  summary: ReactNode;
}) {
  const close = (menu: HTMLDetailsElement) => {
    menu.open = false;
    menu.querySelector("summary")?.focus();
  };
  return (
    <details
      className={"menu " + className}
      onClick={(e) => {
        const chosen = (e.target as Element).closest("button");
        if (chosen?.type === "button" && !chosen.disabled) close(e.currentTarget);
      }}
      onSubmit={(e) => e.isDefaultPrevented() && close(e.currentTarget)}
      onBlur={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget)) e.currentTarget.open = false;
      }}
      onKeyDown={(e) => {
        if (e.key !== "Escape" || !e.currentTarget.open) return;
        e.stopPropagation();
        close(e.currentTarget);
      }}
    >
      <summary aria-label={label}>{summary}</summary>
      <div>{children}</div>
    </details>
  );
}
const places = [
  {
    href: "/",
    name: "Batches",
    icon: <Layers />,
    routes: ["/dashboard", "/batch", "/review", "/coverage", "/comparison", "/export"],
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

export function Side({
  route,
  rail,
  collections,
  record,
  period,
}: {
  route: string;
  /** Icons only, for screens that need the width. */
  rail: boolean;
  collections: Collection[];
  record?: string;
  period?: string;
}) {
  const { user } = useSession();
  const links = places
    .filter((p) => !user.must_change_password && (!p.admin || user.role === "admin"))
    .map((p) => (
      <a
        key={p.href}
        href={p.href}
        title={rail ? p.name : undefined}
        aria-current={p.routes.includes(route) && !record ? "page" : undefined}
      >
        {p.icon}
        <span>{p.name}</span>
      </a>
    ));
  return (
    <header className="side">
      <Brand />
      <nav aria-label="Main">{links}</nav>
      {!rail && collections.length > 0 && !user.must_change_password && (
        <Collections items={collections} record={record} period={period} />
      )}
      <Menu
        className="account"
        label={"Account for " + user.email}
        summary={
          <>
            <span className="avatar">{initials(user.email)}</span>
            <span className="email">{user.email}</span>
            <ChevronsUpDown />
          </>
        }
      >
        <small>{user.email}</small>
        <div className="phone-links">{links}</div>
        <a href="/account/password">
          <KeyRound />
          Change password
        </a>
        <Post to="/logout">
          <button>
            <LogOut />
            Sign out
          </button>
        </Post>
      </Menu>
    </header>
  );
}
export function Back({ batch }: { batch?: { id: number; name: string } }) {
  return (
    <a className="back" href={batch ? "/batches/" + batch.id : "/"}>
      <ArrowLeft />
      {batch?.name ?? "All batches"}
    </a>
  );
}
export function Alert({ children, ok = false }: { children: ReactNode; ok?: boolean }) {
  return children ? (
    <div className={ok ? "notice ok" : "notice"} role={ok ? "status" : "alert"}>
      {ok ? <Check /> : <TriangleAlert />}
      <div>{children}</div>
    </div>
  ) : null;
}
export function Progress({ done, total }: { done: number; total: number }) {
  return <progress aria-label="Progress" value={done} max={total || 1} />;
}
export function Live({ status }: { status: string }) {
  return status ? (
    <span className={"live " + (status === "Live" ? "online" : "")}>{status}</span>
  ) : null;
}
export function useStream<T>(url: string, initial: T) {
  const [data, setData] = useState(initial),
    [status, setStatus] = useState("");
  useEffect(() => {
    if (!window.EventSource) return;
    const stream = new EventSource(url);
    stream.onopen = () => setStatus("Live");
    stream.onerror = () => setStatus("Reconnecting…");
    stream.addEventListener("snapshot", (e) => {
      setData(JSON.parse(e.data));
      setStatus("Live");
    });
    stream.addEventListener("signed_out", () => {
      stream.close();
      location.assign("/login");
    });
    return () => stream.close();
  }, [url]);
  return { data, status };
}
export function PasswordInput({
  label,
  name,
  first = false,
}: {
  label: string;
  name: string;
  first?: boolean;
}) {
  const [shown, toggle] = useState(false);
  const fresh = name === "new" || name === "confirm";
  return (
    <div>
      <label htmlFor={name}>{label}</label>
      <div className="password">
        <input
          type={shown ? "text" : "password"}
          id={name}
          name={name}
          autoComplete={fresh ? "new-password" : "current-password"}
          required
          minLength={fresh ? 12 : undefined}
          autoFocus={first}
        />
        <button
          className="plain"
          type="button"
          aria-label={(shown ? "Hide " : "Show ") + label.toLowerCase()}
          onClick={() => toggle(!shown)}
        >
          {shown ? <EyeOff /> : <Eye />}
        </button>
      </div>
    </div>
  );
}
/** 1, 2, 3, 7 becomes "1-3, 7". */
export function ranges(lines: number[]) {
  const result: string[] = [];
  for (let i = 0; i < lines.length; i++) {
    const first = lines[i];
    while (lines[i + 1] === lines[i] + 1) i++;
    result.push(first === lines[i] ? String(first) : first + "-" + lines[i]);
  }
  return result.join(", ");
}
