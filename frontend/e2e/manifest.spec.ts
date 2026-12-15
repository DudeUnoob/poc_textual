import { test, expect, type Page } from "@playwright/test";

// Intent: confirming a page in the manifest keeps the reviewer's place in a large batch
// (it used to reload the page and jump back to the top), shows refusals inline, and is safe
// to retry after a dropped connection.
// Each fixture batch (tests/serve_workbench.py) has 66 unconfirmed census scans, scan_01 to scan_66.
// Every test gets its own batch so saves from one test never change another's counts.
const batchUrls = process.env.MANIFEST_BATCH_IDS!.split(",").map((id) => "/batches/" + id);
const summary = (page: Page) => page.locator("summary", { hasText: "Page manifest" });
const numberBox = (page: Page, n: number) =>
  page.getByLabel("Physical page for scan_" + String(n).padStart(2, "0") + ".png");
const scrollY = (page: Page) => page.evaluate(() => window.scrollY);

async function signIn(page: Page) {
  await page.goto("/");
  await page.getByLabel("Email address").fill("reviewer@example.edu");
  await page.getByLabel("Password", { exact: true }).fill("a-long-test-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText("Live", { exact: true })).toBeVisible();
}

// Focus a row's number box without the browser scrolling, as a keyboard reviewer would.
async function focusRow(page: Page, n: number) {
  const label = "Physical page for scan_" + String(n).padStart(2, "0") + ".png";
  await page.evaluate((text) => {
    const box = document.querySelector<HTMLInputElement>(`input[aria-label="${text}"]`);
    box?.scrollIntoView({ block: "center" });
    box?.focus({ preventScroll: true });
  }, label);
  await expect(numberBox(page, n)).toBeFocused();
}

async function confirmRow(page: Page, n: number) {
  await expect(numberBox(page, n)).toBeFocused();
  await page.keyboard.type(String(n));
  await page.keyboard.press("Enter");
}

test("confirming a page keeps the place and moves focus to the next row", async ({ page }) => {
  const url = batchUrls[0];
  await signIn(page);
  await page.goto(url);
  await expect(summary(page)).toContainText("0 of 66 confirmed");
  await focusRow(page, 40);
  const before = await scrollY(page);
  expect(before).toBeGreaterThan(500);
  await confirmRow(page, 40);
  await expect(numberBox(page, 41)).toBeFocused();
  expect(Math.abs((await scrollY(page)) - before)).toBeLessThanOrEqual(2);
  await expect(summary(page)).toContainText("1 of 66 confirmed");
  await expect(
    page.locator("tr", { has: numberBox(page, 40) }).getByText("Confirmed"),
  ).toBeVisible();
});

test("confirming rows 40 to 66 in a row keeps scroll within 2 px and other rows", async ({
  page,
}) => {
  const url = batchUrls[1];
  await signIn(page);
  await page.goto(url);
  await page.evaluate(() => {
    (window as unknown as { firstRow: Element | null }).firstRow = document.querySelector(
      'input[aria-label="Physical page for scan_01.png"]',
    );
  });
  for (let n = 40; n <= 66; n++) {
    // The reviewer brings the row into view first; the confirm itself must not move the page.
    await focusRow(page, n);
    const before = await scrollY(page);
    await confirmRow(page, n);
    await expect(summary(page)).toContainText(n - 39 + " of 66 confirmed");
    expect(Math.abs((await scrollY(page)) - before), "row " + n).toBeLessThanOrEqual(2);
  }
  expect(
    await page.evaluate(
      () =>
        (window as unknown as { firstRow: Element | null }).firstRow ===
        document.querySelector('input[aria-label="Physical page for scan_01.png"]'),
    ),
  ).toBe(true);
});

test("a blank or invalid number shows an inline message and keeps what was typed", async ({
  page,
}) => {
  const url = batchUrls[2];
  await signIn(page);
  await page.goto(url);
  await focusRow(page, 3);
  await page.keyboard.press("Enter");
  await expect(page.locator("tr", { has: numberBox(page, 3) }).getByRole("alert")).toContainText(
    "Census pages require a positive physical page number.",
  );
  await expect(numberBox(page, 3)).toBeFocused();
  await page.keyboard.type("0");
  await page.keyboard.press("Enter");
  await expect(page.locator("tr", { has: numberBox(page, 3) }).getByRole("alert")).toContainText(
    "positive physical page number",
  );
  await expect(numberBox(page, 3)).toHaveValue("0");
  await expect(page).toHaveURL(new RegExp(url + "$"));
  await expect(summary(page)).toContainText("0 of 66 confirmed");
});

test("a dropped connection keeps the typed number and retrying saves it", async ({ page }) => {
  let dropped = false;
  await page.route(/\/pages\/\d+\/manifest$/, async (route) => {
    if (dropped) return route.continue();
    dropped = true;
    return route.abort();
  });
  const url = batchUrls[3];
  await signIn(page);
  await page.goto(url);
  await focusRow(page, 5);
  await confirmRow(page, 5);
  const row = page.locator("tr", { has: numberBox(page, 5) });
  await expect(row.getByRole("alert")).toContainText("Could not reach the server");
  await expect(numberBox(page, 5)).toHaveValue("5");
  await expect(summary(page)).toContainText("0 of 66 confirmed");
  await page.keyboard.press("Enter");
  await expect(numberBox(page, 6)).toBeFocused();
  await expect(row.getByText("Confirmed")).toBeVisible();
  await expect(summary(page)).toContainText("1 of 66 confirmed");
});
