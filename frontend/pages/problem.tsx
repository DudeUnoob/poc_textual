import { Title, Back } from "../components/ui";
export { getServerSideProps } from "../lib/server";
export default function Problem({ detail, code }: { detail: string; code: number }) {
  return (
    <section className="panel narrow">
      <Title>Request failed</Title>
      <div className="kicker">Error {code}</div>
      <h1>{code === 404 ? "Page not found" : "Request failed"}</h1>
      <p role="alert">{detail}</p>
      <Back />
    </section>
  );
}
