import { Title } from "../components/ui";
import { Plate } from "../components/plate";
export { getServerSideProps } from "../lib/server";
export default function Problem({ detail, code }: { detail: string; code: number }) {
  return (
    <section className="blank">
      <Title>Request failed</Title>
      <Plate scene="lost" />
      <h1>{code === 404 ? "We can’t find that page" : "That didn’t work"}</h1>
      <p role="alert">
        {detail === "Not Found"
          ? "The address may be mistyped, or what was here has been deleted."
          : detail}
      </p>
      <div className="line">
        <a className="button" href="/">
          All batches
        </a>
        <small>{"Error " + code}</small>
      </div>
    </section>
  );
}
