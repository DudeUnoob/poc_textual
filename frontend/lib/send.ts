import { untilSaved } from "./views";

/** Post JSON or a form and get JSON back. Errors carry the sentence to show. */
export async function send<T>(url: string, csrf: string, body: FormData | object): Promise<T> {
  const form = body instanceof FormData;
  const answer = fetch(url, {
    method: "POST",
    headers: {
      "X-CSRF-Token": csrf,
      Accept: "application/json",
      ...(form ? {} : { "Content-Type": "application/json" }),
    },
    body: form ? body : JSON.stringify(body),
  });
  // An upload can take a while and changes no page that is open, so nothing waits for it.
  const response = await (form ? answer : untilSaved(answer));
  if (response.status === 401) throw Error("Your session expired. Sign in again before saving.");
  const data = await response.json().catch(() => null);
  if (!response.ok || !data)
    throw Error(
      typeof data?.detail === "string"
        ? data.detail
        : "That did not go through. Check the page and try again.",
    );
  return data;
}
