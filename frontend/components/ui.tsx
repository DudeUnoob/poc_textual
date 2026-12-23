import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import Head from "next/head";
import { Check, Eye, EyeOff, TriangleAlert } from "lucide-react";
import { ask } from "./confirm";
export { useGuard } from "../lib/nav";

export type User = { email: string; role: string; must_change_password: boolean };
/** `visit` counts the pages opened since the document loaded. */
export const Session = createContext<{ user: User; csrf: string; visit: number }>({
  user: { email: "", role: "", must_change_password: false },
  csrf: "",
  visit: 0,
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
  /** Asked first, for anything that cannot be taken back. */
  confirm?: { title: string; body?: string; action: string; safe?: boolean };
}) {
  const sure = useRef(false);
  return (
    <form
      method="post"
      action={to}
      className={className}
      onSubmit={(e) => {
        if (!confirm || sure.current) return;
        e.preventDefault();
        const form = e.currentTarget,
          button = (e.nativeEvent as SubmitEvent).submitter;
        void ask({ ...confirm, danger: !confirm.safe }).then((yes) => {
          if (!yes) return;
          sure.current = true;
          form.requestSubmit(button);
          sure.current = false; // a form the browser refuses to send asks again next time
        });
      }}
    >
      <Token />
      {children}
    </form>
  );
}

export function initials(email: string) {
  const local = email.split("@")[0],
    parts = local.split(/[._-]+/).filter(Boolean);
  return (parts.length > 1 ? parts[0][0] + parts[1][0] : local.slice(0, 2)).toUpperCase();
}
/** A person, by initials. The hue stays the same wherever they appear. */
export function Avatar({ email, note }: { email: string; note?: string }) {
  const hue = (Array.from(email).reduce((n, c) => n + c.charCodeAt(0), 0) % 4) + 1;
  const about = note ? { role: "img", "aria-label": email + " " + note } : { "aria-hidden": true };
  return (
    <span
      className="avatar"
      data-hue={hue}
      data-initials={initials(email)}
      title={note && email + " " + note}
      {...about}
    />
  );
}

const choices = "a[href], button:not(:disabled), input:not(:disabled)";
/** A menu closes on Escape, on a choice, and when focus or the pointer goes elsewhere. */
export function Menu({
  label,
  children,
  className = "",
  summary,
  tip,
}: {
  label: string;
  children: ReactNode;
  className?: string;
  summary: ReactNode;
  tip?: string;
}) {
  const menu = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    const away = (e: PointerEvent) => {
      if (menu.current?.open && !menu.current.contains(e.target as Node)) menu.current.open = false;
    };
    document.addEventListener("pointerdown", away);
    return () => document.removeEventListener("pointerdown", away);
  }, []);
  const close = (el: HTMLDetailsElement) => {
    el.open = false;
    el.querySelector("summary")?.focus();
  };
  return (
    <details
      ref={menu}
      className={"menu " + className}
      onClick={(e) => {
        const target = e.target as Element;
        // The menu outlives the page a link leads away from.
        if (target.closest("a[href]")) e.currentTarget.open = false;
        const chosen = target.closest("button");
        if (chosen?.type === "button" && !chosen.disabled && !("stay" in chosen.dataset))
          close(e.currentTarget);
      }}
      onSubmit={(e) => e.isDefaultPrevented() && close(e.currentTarget)}
      onBlur={(e) => {
        if (e.relatedTarget && !e.currentTarget.contains(e.relatedTarget))
          e.currentTarget.open = false;
      }}
      onKeyDown={(e) => {
        const el = e.currentTarget;
        if (e.key === "Escape" && el.open) {
          e.stopPropagation();
          return close(el);
        }
        const by = { ArrowDown: 1, ArrowUp: -1 }[e.key];
        if (!by || (e.target as Element).matches("input")) return;
        e.preventDefault();
        el.open = true;
        const all = Array.from(
          el.querySelectorAll<HTMLElement>(
            ":scope > div " + choices.replaceAll(", ", ", :scope > div "),
          ),
        ).filter((choice) => choice.getClientRects().length); // some only show on a phone
        const at = all.indexOf(document.activeElement as HTMLElement);
        all.at(at < 0 ? (by > 0 ? 0 : -1) : (at + by) % all.length)?.focus();
      }}
    >
      <summary aria-label={label} title={tip}>
        {summary}
      </summary>
      <div>{children}</div>
    </details>
  );
}
/** The way back up. The page's own heading ends the trail. */
export function Crumbs({ batch }: { batch?: { id: number; name: string } }) {
  return (
    <nav className="crumbs" aria-label="Where you are">
      <ol>
        <li>
          <a href="/">Batches</a>
        </li>
        {batch && (
          <li>
            <a href={"/batches/" + batch.id}>{batch.name}</a>
          </li>
        )}
      </ol>
    </nav>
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
  // The page was read again. A live update that is already here is newer.
  const live = useRef(false);
  useEffect(() => {
    if (!live.current) setData(initial);
  }, [initial]);
  useEffect(() => {
    live.current = false;
    if (!window.EventSource) return;
    const stream = new EventSource(url);
    stream.onopen = () => setStatus("Live");
    stream.onerror = () => setStatus("Reconnecting…");
    stream.addEventListener("snapshot", (e) => {
      live.current = true;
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
