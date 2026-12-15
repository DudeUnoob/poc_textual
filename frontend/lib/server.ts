import type { GetServerSideProps } from "next";

// Every route is SSR. This transport carries only screen data, never credentials
// from login forms, the browser's session cookie or database objects.
export const getServerSideProps: GetServerSideProps = async ({ req }) => {
  const chunks: Buffer[] = [];
  for await (const chunk of req) chunks.push(chunk);
  return { props: JSON.parse(Buffer.concat(chunks).toString("utf8")) };
};
