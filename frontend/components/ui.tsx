import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import Head from "next/head";
import {
  Eye,
  EyeOff,
  BookOpenText,
  ChevronDown,
  ArrowLeft,
  LogOut,
  KeyRound,
  Users,
  Layers3,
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
      <title>{children + " · Census Review Workbench"}</title>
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
export function Brand() {
  return (
    <a className="brand" href="/">
      <span>
        <BookOpenText size={27} strokeWidth={1.65} />
      </span>
      Census Review Workbench
    </a>
  );
}
export function initials(email: string) {
  const local = email.split("@")[0],
    parts = local.split(/[._-]+/).filter(Boolean);
  return (
    parts.length > 1
      ? parts
          .slice(0, 2)
          .map((p) => p[0])
          .join("")
      : local.slice(0, 2)
  ).toUpperCase();
}
export function Header({ accounts }: { accounts: boolean }) {
  const { user } = useSession();
  return (
    <header>
      <div className="wrap top">
        <Brand />
        <nav>
          {!user.must_change_password && (
            <>
              <a className={accounts ? "" : "active"} href="/">
                <Layers3 />
                Batches
              </a>
              {user.role === "admin" && (
                <a href="/admin/users" className={accounts ? "active" : ""}>
                  <Users />
                  Accounts
                </a>
              )}
            </>
          )}
        </nav>
        <details
          className="account"
          onBlur={(e) => {
            if (!e.currentTarget.contains(e.relatedTarget)) e.currentTarget.open = false;
          }}
          onKeyDown={(e) => {
            if (e.key === "Escape") {
              e.currentTarget.open = false;
              e.currentTarget.querySelector("summary")?.focus();
            }
          }}
        >
          <summary aria-label={"Account for " + user.email}>
            <span className="avatar">{initials(user.email)}</span>
            <span className="email">{user.email}</span>
            <ChevronDown />
          </summary>
          <div>
            <small>{user.email}</small>
            <a href="/account/password">
              <KeyRound />
              Change password
            </a>
            <Post to="/logout">
              <button className="plain">
                <LogOut />
                Sign out
              </button>
            </Post>
          </div>
        </details>
      </div>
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
      {children}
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
          placeholder={name === "password" ? "Enter your password" : undefined}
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
