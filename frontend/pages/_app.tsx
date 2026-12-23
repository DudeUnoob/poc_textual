import type { AppProps } from "next/app";
import Head from "next/head";
import { Session, Side } from "../components/ui";
import "@fontsource-variable/geist";
import "@fontsource-variable/geist-mono";
import "@fontsource-variable/atkinson-hyperlegible-next";
import "../styles/app.css";
import "../styles/review.css";
import "../styles/pages.css";
import "../styles/grid.css";
import "../styles/book.css";

// Screens built around a scan use the whole window, so their menu shrinks to icons.
const wide = ["/review", "/transcription"];

export default function App({ Component, pageProps, router }: AppProps) {
  const { user, csrf, collections = [], record, when } = pageProps;
  const route = router.pathname;
  const rail = wide.includes(route) || !!pageProps.document;
  return (
    <Session.Provider value={{ user, csrf }}>
      <Head>
        <title>Records Workbench</title>
        <meta name="viewport" content="width=device-width, initial-scale=1" />
        <meta name="csrf-token" content={csrf} />
        <meta name="theme-color" content="#f4f4f1" />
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
            rail={rail}
            collections={collections}
            record={record || undefined}
            period={when || undefined}
          />
        )}
        <main id="main" className={route === "/login" ? "login" : rail ? "room" : "wrap"}>
          <Component {...pageProps} />
        </main>
      </div>
    </Session.Provider>
  );
}
