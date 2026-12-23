import { Html, Head, Main, NextScript } from "next/document";
import { BOOT } from "../lib/prefs";

export default function Document() {
  return (
    <Html lang="en">
      <Head>
        <meta name="theme-color" content="#e4f0d0" media="(prefers-color-scheme: light)" />
        <meta name="theme-color" content="#0f1317" media="(prefers-color-scheme: dark)" />
        <script dangerouslySetInnerHTML={{ __html: BOOT }} />
      </Head>
      <body>
        <Main />
        <NextScript />
      </body>
    </Html>
  );
}
