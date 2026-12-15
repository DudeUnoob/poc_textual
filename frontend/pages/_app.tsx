import type { AppProps } from "next/app";
import Head from "next/head";
import { Session, Header } from "../components/ui";
import "@fontsource-variable/dm-sans";
import "@fontsource-variable/source-serif-4";
import "../styles/app.css";
import "../styles/workspace.css";
import "../styles/login.css";

export default function App({ Component, pageProps, router }: AppProps) {
  const { user, csrf } = pageProps;
  const login = router.pathname === "/login";
  return (
    <Session.Provider value={{ user, csrf }}>
      <Head>
        <title>Census Review Workbench</title>
        <meta name="csrf-token" content={csrf} />
        <link rel="icon" href="/favicon.ico" type="image/svg+xml" />
        <meta name="robots" content="noindex,nofollow" />
      </Head>
      <a className="skip" href="#main">
        Skip to content
      </a>
      {user && <Header accounts={router.pathname === "/accounts"} />}
      <main id="main" className={login ? "login" : "wrap"}>
        <Component {...pageProps} />
      </main>
    </Session.Provider>
  );
}
