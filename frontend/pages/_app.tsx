import type { AppProps } from "next/app";
import Head from "next/head";
import { useEffect } from "react";
import { Session } from "../components/ui";
import { Side } from "../components/shell";
import { Commands, forget } from "../components/command";
import { Confirm } from "../components/confirm";
import { Tips } from "../components/tips";
import "@fontsource-variable/geist";
import "@fontsource-variable/geist-mono";
import "@fontsource-variable/atkinson-hyperlegible-next";
import "@fontsource-variable/newsreader";
import "../styles/tokens.css";
import "../styles/app.css";
import "../styles/review.css";
import "../styles/pages.css";
import "../styles/grid.css";
import "../styles/book.css";

// Screens built around a scan use the whole window, so the sidebar starts as icons.
const wide = ["/review", "/transcription"];

/** A form that leaves the page shows it on the button that sent it. */
function usePendingForms() {
  useEffect(() => {
    const sent = (e: SubmitEvent) => {
      // Screens that save in place have already stopped the form.
      if (e.defaultPrevented) return;
      const button = e.submitter ?? (e.target as HTMLFormElement).querySelector("button");
      if (button) button.dataset.pending = "";
    };
    const back = () =>
      document
        .querySelectorAll<HTMLElement>("[data-pending]")
        .forEach((el) => delete el.dataset.pending);
    // The browser asked about unsaved work. No event says the answer was to stay, but a timer
    // runs again only then, or for the moment before the next page takes over.
    const asked = (e: BeforeUnloadEvent) => void setTimeout(() => e.defaultPrevented && back());
    window.addEventListener("submit", sent);
    window.addEventListener("pageshow", back);
    window.addEventListener("beforeunload", asked);
    return () => {
      window.removeEventListener("submit", sent);
      window.removeEventListener("pageshow", back);
      window.removeEventListener("beforeunload", asked);
    };
  }, []);
}

export default function App({ Component, pageProps, router }: AppProps) {
  const { user, csrf, collections = [], record, when, batch } = pageProps;
  const route = router.pathname;
  const rail = wide.includes(route) || !!pageProps.document;
  usePendingForms();
  useEffect(() => {
    if (!user) forget();
    // Another tab changed the theme or the sidebar.
    const changed = () => window.applyPrefs?.();
    window.addEventListener("storage", changed);
    return () => window.removeEventListener("storage", changed);
  }, [user]);
  return (
    <Session.Provider value={{ user, csrf }}>
      <Head>
        <title>Records Workbench</title>
        <meta
          name="viewport"
          content="width=device-width, initial-scale=1, viewport-fit=cover, interactive-widget=resizes-content"
        />
        <meta name="csrf-token" content={csrf} />
        <link rel="icon" href="/favicon.ico" type="image/svg+xml" />
        <meta name="robots" content="noindex,nofollow" />
      </Head>
      <div className={"app" + (!user ? " bare" : rail ? " rail" : "")}>
        <a className="skip" href="#main">
          Skip to content
        </a>
        {user && (
          <Side
            route={route}
            collections={collections}
            record={record || undefined}
            period={when || undefined}
          />
        )}
        <main id="main" className={route === "/login" ? "login" : rail ? "room" : "wrap"}>
          <Component {...pageProps} />
        </main>
        {user && !user.must_change_password && (
          <Commands batch={batch?.id ? { id: batch.id, name: batch.name } : undefined} />
        )}
        <Confirm />
        <Tips />
      </div>
    </Session.Provider>
  );
}
