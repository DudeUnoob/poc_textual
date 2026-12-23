import { test, expect, type Page } from "@playwright/test";

// Intent: confirming a page in the manifest keeps the reviewer's place in a large batch
// (it used to reload the page and jump back to the top), shows refusals inline, and is safe
// to retry after a dropped connection.
// Each named fixture batch (tests/serve_workbench.py) has 66 census scans, scan_01 to scan_66,
// all waiting for confirmation except in "deep", where scans 1 to 39 are already confirmed.
const batches: Record<string, number> = JSON.parse(process.env.MANIFEST_BATCHES!);
const batchUrl = (name: string) => "/batches/" + batches[name];
const label = (n: number) => "Physical page for scan_" + String(n).padStart(2, "0") + ".png";
const summary = (page: Page) => page.locator("ol.steps > li").first().locator("summary").first();
const numberBox = (page: Page, n: number) => page.getByLabel(label(n));
const row = (page: Page, n: number) => page.locator("tr", { has: numberBox(page, n) });
const badge = (page: Page, n: number) => row(page, n).locator(".badge");
const scrollY = (page: Page) => page.evaluate(() => window.scrollY);
const manifestRoute = /\/pages\/\d+\/manifest$/;

async function signIn(page: Page) {
  await page.goto("/");
  await page.getByLabel("Email address").fill("reviewer@example.edu");
  await page.getByLabel("Password", { exact: true }).fill("a-long-test-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText("Live", { exact: true })).toBeVisible();
}

// Bring a row into view and focus its number box, as a reviewer scrolling to it would.
async function focusRow(page: Page, n: number, block: ScrollLogicalPosition = "center") {
  await page.evaluate(
    ([text, where]) => {
      const box = document.querySelector<HTMLInputElement>(`input[aria-label="${text}"]`);
      box?.scrollIntoView({ block: where as ScrollLogicalPosition });
      box?.focus({ preventScroll: true });
    },
    [label(n), block],
  );
  await expect(numberBox(page, n)).toBeFocused();
}

async function confirmRow(page: Page, n: number) {
  await expect(numberBox(page, n)).toBeFocused();
  await page.keyboard.type(String(n));
  await page.keyboard.press("Enter");
}

test("confirming a page keeps the place and moves focus to the next pending row", async ({
  page,
}) => {
  await signIn(page);
  await page.goto(batchUrl("place"));
  await expect(summary(page)).toContainText("0 of 66 confirmed");
  await focusRow(page, 41);
  await confirmRow(page, 41);
  await expect(numberBox(page, 42)).toBeFocused();
  await focusRow(page, 40);
  const before = await scrollY(page);
  expect(before).toBeGreaterThan(500);
  await confirmRow(page, 40);
  await expect(numberBox(page, 42)).toBeFocused(); // row 41 is already confirmed, so it is skipped
  expect(Math.abs((await scrollY(page)) - before)).toBeLessThanOrEqual(2);
  await expect(summary(page)).toContainText("2 of 66 confirmed");
  await expect(badge(page, 40)).toHaveText("Confirmed");
});

test("confirming rows 40 to 66 after rows 1 to 39 finishes the batch in place", async ({
  page,
}) => {
  await signIn(page);
  await page.goto(batchUrl("deep"));
  await expect(summary(page)).toContainText("39 of 66 confirmed");
  await expect(page.getByRole("button", { name: "Start reading" })).toHaveCount(0);
  await page.evaluate((text) => {
    (window as unknown as { firstRow: Element | null }).firstRow = document.querySelector(
      `input[aria-label="${text}"]`,
    );
  }, label(1));
  let before = 0;
  for (let n = 40; n <= 66; n++) {
    // The reviewer brings the row into view first; the confirm itself must not move the page.
    await focusRow(page, n);
    before = await scrollY(page);
    await confirmRow(page, n);
    await expect(summary(page)).toContainText(n + " of 66 confirmed");
    if (n < 66) await expect(numberBox(page, n + 1)).toBeFocused();
    expect(Math.abs((await scrollY(page)) - before), "row " + n).toBeLessThanOrEqual(2);
  }
  // The last save makes the batch ready without a page load.
  await expect(page.getByRole("button", { name: "Start reading" })).toBeVisible();
  await expect(summary(page).getByLabel("Done")).toBeVisible();
  await expect(numberBox(page, 66)).toBeFocused();
  expect(await summary(page).evaluate((s) => (s.parentElement as HTMLDetailsElement).open)).toBe(
    true,
  );
  expect(Math.abs((await scrollY(page)) - before)).toBeLessThanOrEqual(2);
  expect(
    await page.evaluate(
      (text) =>
        (window as unknown as { firstRow: Element | null }).firstRow ===
        document.querySelector(`input[aria-label="${text}"]`),
      label(1),
    ),
  ).toBe(true);
});

test("a refused number shows an inline message, keeps what was typed and leaves the row pending", async ({
  page,
}) => {
  await signIn(page);
  await page.goto(batchUrl("invalid"));
  const message = row(page, 3).getByRole("alert");
  await focusRow(page, 3);
  await page.keyboard.press("Enter"); // a blank census page is refused by the server
  await expect(message).toHaveText("Every page to read needs a page number.");
  await expect(badge(page, 3)).toHaveText("Needs confirmation");
  await expect(numberBox(page, 3)).toBeFocused();
  for (const value of ["0", "1.5"]) {
    // Refused by the browser's own number rules before anything is sent.
    await numberBox(page, 3).fill(value);
    await page.keyboard.press("Enter");
    const reason = await numberBox(page, 3).evaluate(
      (box) => (box as HTMLInputElement).validationMessage,
    );
    expect(reason).not.toBe("");
    await expect(message).toHaveText(reason);
    await expect(numberBox(page, 3)).toHaveValue(value);
    await expect(badge(page, 3)).toHaveText("Needs confirmation");
  }
  // A cover takes no number, and the form still refuses a negative one.
  await focusRow(page, 4);
  await row(page, 4).getByLabel("Page type for scan_04.png").selectOption("cover");
  await numberBox(page, 4).fill("-1");
  await page.keyboard.press("Enter");
  const coverReason = await numberBox(page, 4).evaluate(
    (box) => (box as HTMLInputElement).validationMessage,
  );
  await expect(row(page, 4).getByRole("alert")).toHaveText(coverReason);
  await expect(badge(page, 4)).toHaveText("Needs confirmation");
  await expect(page).toHaveURL(new RegExp(batchUrl("invalid") + "$"));
  await expect(summary(page)).toContainText("0 of 66 confirmed");
});

test("after a dropped reply the number stays and saving again confirms it once", async ({
  page,
}) => {
  let committed = 0;
  await page.route(manifestRoute, async (route) => {
    if (committed) return route.continue();
    // The server saves the page, then the reply is lost on its way back to the browser.
    committed = (await route.fetch()).status();
    return route.abort();
  });
  await signIn(page);
  await page.goto(batchUrl("dropped"));
  await focusRow(page, 5);
  await confirmRow(page, 5);
  await expect(row(page, 5).getByRole("alert")).toContainText("could not be verified");
  expect(committed).toBe(200);
  await expect(numberBox(page, 5)).toHaveValue("5");
  await expect(numberBox(page, 5)).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(badge(page, 5)).toHaveText("Confirmed");
  await expect(row(page, 5).getByRole("alert")).toHaveCount(0);
  await expect(numberBox(page, 6)).toBeFocused();
  await expect(summary(page)).toContainText("1 of 66 confirmed");
});

test("an edit made during a save stays unsaved and focus stays where the reviewer moved", async ({
  page,
}) => {
  let release!: () => void;
  const held = new Promise<void>((resolve) => (release = resolve));
  await page.route(manifestRoute, async (route) => {
    await held;
    await route.continue();
  });
  await signIn(page);
  await page.goto(batchUrl("during"));
  await focusRow(page, 10);
  await confirmRow(page, 10);
  await page.keyboard.type("5"); // the box reads 105 while the save of 10 is in flight
  await focusRow(page, 20); // the reviewer moves on before the answer arrives
  release();
  await expect(summary(page)).toContainText("1 of 66 confirmed");
  await expect(badge(page, 10)).toHaveText("Unsaved change");
  await expect(numberBox(page, 10)).toHaveValue("105");
  await expect(numberBox(page, 20)).toBeFocused();
  await focusRow(page, 10);
  await page.keyboard.press("Enter");
  await expect(badge(page, 10)).toHaveText("Confirmed");
  await expect(numberBox(page, 11)).toBeFocused();
});

test("the next pending row is revealed only when it is out of view", async ({ page }) => {
  await signIn(page);
  await page.goto(batchUrl("reveal"));
  await focusRow(page, 30, "end"); // row 30 sits above the bar at the bottom, row 31 under it
  const hidden = () =>
    numberBox(page, 31).evaluate(
      (box) =>
        box.getBoundingClientRect().bottom -
        document.querySelector(".bulk")!.getBoundingClientRect().top,
    );
  expect(await hidden()).toBeGreaterThan(1);
  const before = await scrollY(page);
  await confirmRow(page, 30);
  await expect(numberBox(page, 31)).toBeFocused();
  const moved = (await scrollY(page)) - before;
  expect(moved).toBeGreaterThan(0);
  expect(moved).toBeLessThanOrEqual(100); // just enough to show the row, never a jump
  // Rows sit on fractional pixels and the window scrolls in whole ones, so "fully in view" can
  // leave the box's bottom up to a pixel past the edge.
  expect(await hidden()).toBeLessThanOrEqual(1);
});

test.describe("without JavaScript", () => {
  test.use({ javaScriptEnabled: false });
  test("the browser refuses a zero and a valid number saves through the redirect", async ({
    page,
  }) => {
    await page.goto(batchUrl("nojs"));
    await page.getByLabel("Email address").fill("nojs@example.edu");
    await page.getByLabel("Password", { exact: true }).fill("a-long-test-password");
    await page.getByRole("button", { name: "Sign in" }).click();
    await expect(page.getByRole("heading", { name: "Deep manifest" })).toBeVisible();
    const posted: string[] = [];
    page.on("request", (request) => {
      if (manifestRoute.test(request.url())) posted.push(request.postData() ?? "");
    });
    await numberBox(page, 1).fill("0");
    await numberBox(page, 1).press("Enter");
    await expect(page).toHaveURL(new RegExp(batchUrl("nojs") + "$"));
    await page.reload();
    await expect(badge(page, 1)).toHaveText("Needs confirmation");
    await numberBox(page, 1).fill("1");
    await numberBox(page, 1).press("Enter");
    await expect(badge(page, 1)).toHaveText("Confirmed");
    await expect(page).toHaveURL(new RegExp(batchUrl("nojs") + "$"));
    // Only the valid number left the browser: the zero was stopped by the form's own rules.
    expect(posted).toHaveLength(1);
    expect(posted[0]).toContain("page_number=1&");
  });
});

test("fill a range across covers, confirm in one step and delete the draft", async ({ page }) => {
  await signIn(page);
  await page.goto(batchUrl("range"));
  await page.getByLabel("Page type for scan_02.png").selectOption("cover");
  await numberBox(page, 1).fill("1");
  await numberBox(page, 66).fill("66");
  await expect(numberBox(page, 3)).toHaveValue("");
  await numberBox(page, 66).fill("65");
  await expect(numberBox(page, 3)).toHaveValue("2");
  await expect(numberBox(page, 65)).toHaveValue("64");
  await page.getByRole("button", { name: "Confirm all pages" }).last().click();
  await expect(summary(page)).toContainText("66 of 66 confirmed");
  await page.reload();
  await summary(page).click();
  await expect(numberBox(page, 65)).toHaveValue("64");
  await page.getByRole("button", { name: "Delete draft batch" }).click();
  await expect(page.getByRole("alertdialog").getByRole("button", { name: "Cancel" })).toBeFocused();
  await page.getByRole("button", { name: "Delete batch", exact: true }).click();
  await expect(page).toHaveURL(/\/$/);
  expect((await page.request.get(batchUrl("range"))).status()).toBe(404);
});
