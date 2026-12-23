import { test, expect, type Page, type Request } from "@playwright/test";

// Moving around the Workbench never reloads it. A place already seen is there at once, a filter
// asks the server for nothing, and work in progress is neither lost nor left without a question.
const { golden, moves, kept }: Record<string, number> = JSON.parse(process.env.MANIFEST_BATCHES!);

async function signIn(page: Page, to = "/") {
  await page.goto(to);
  await page.getByLabel("Email address").fill("reviewer@example.edu");
  await page.getByLabel("Password", { exact: true }).fill("a-long-test-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).not.toHaveURL(/login/);
}
const main = (page: Page) => page.getByRole("navigation", { name: "Main", exact: true });
const whose = (page: Page) => page.getByRole("navigation", { name: "Whose batches" });
const title = (page: Page, name: string | RegExp) =>
  expect(page.getByRole("heading", { level: 1, name })).toBeVisible();

/** Everything asked of the server from now on, apart from live updates and built files. */
function listen(page: Page) {
  const asked: string[] = [];
  const documents: string[] = [];
  page.on("request", (r: Request) => {
    const path = r.url().replace(/^https?:\/\/[^/]+/, "");
    if (r.isNavigationRequest()) documents.push(path);
    else if (!/^\/_next\/|\/?stream(\?|$)/.test(path)) asked.push(path);
  });
  return { asked, documents };
}
/** The sidebar's pages load by themselves once a page is quiet. */
async function ready(page: Page, ...paths: string[]) {
  const wanted = new Set(paths);
  while (wanted.size) {
    const answer = await page.waitForResponse((r) => wanted.has(new URL(r.url()).pathname));
    await answer.finished();
    wanted.delete(new URL(answer.url()).pathname);
  }
}

/** Hold the first answer for an address after the server gave it, until `free` is called. */
async function slow(page: Page, address: string) {
  let free = () => {};
  const held = new Promise<void>((done) => (free = done));
  let first = true;
  await page.route(address, async (route) => {
    if (!first) return route.continue();
    first = false;
    const response = await route.fetch();
    await held;
    await route.fulfill({ response }).catch(() => {});
  });
  return free;
}
/** A row stays with the last tab that opened it, so each journey here takes one of its own. */
async function openRow(page: Page, line: number) {
  await page.getByLabel("page", { exact: true }).fill("1");
  await page.getByLabel("line", { exact: true }).fill(String(line));
  await page.getByRole("button", { name: "Open row" }).click();
  await expect(page).toHaveURL(new RegExp("rows/1/" + line + "$"));
  return page.getByLabel("Given Name", { exact: true });
}

test("the main pages change in place, and one already seen needs no request", async ({ page }) => {
  const preloaded = ready(page, "/layouts", "/spreadsheets", "/admin/users");
  await signIn(page);
  await title(page, "Batches");
  await preloaded;
  const { asked, documents } = listen(page);
  for (const [link, heading] of [
    ["Templates", "Templates"],
    ["Spreadsheets", "Check a spreadsheet"],
    ["Accounts", "Accounts"],
    ["Batches", "Batches"],
    ["Templates", "Templates"],
  ]) {
    await main(page).getByRole("link", { name: link }).click();
    await title(page, heading);
    await expect(main(page).locator("[aria-current]")).toHaveText(link);
  }
  expect(documents).toEqual([]);
  expect(asked).toEqual([]);

  await page.goBack();
  await title(page, "Batches");
  await expect(page).toHaveURL(/\/$/);
  await page.goForward();
  await title(page, "Templates");
  expect(documents).toEqual([]);
});

test("filters change the list without a request, and keep the search and the focus", async ({
  page,
}) => {
  await signIn(page);
  await title(page, "Batches");
  const { asked, documents } = listen(page);
  const mine = () => asked.filter((path) => path.startsWith("/?") || path === "/");
  const find = page.getByRole("searchbox", { name: "Find a batch" });
  const all = whose(page).getByRole("link", { name: /All batches/ });

  await all.click();
  await expect(all).toHaveAttribute("aria-current", "page");
  await expect(all).toBeFocused();
  await expect(page.getByRole("link", { name: "Moving around", exact: true })).toBeVisible();
  await find.fill("moving");
  await expect(page).toHaveURL(/tab=all&q=moving/);
  await page
    .getByLabel("Kind of record", { exact: true })
    .selectOption({ label: "U.S. census · 1950" });
  await title(page, "U.S. census · 1950");
  await expect(find).toHaveValue("moving");
  await expect(page.getByRole("heading", { name: "No batch matches that." })).toBeVisible();
  await page.getByRole("link", { name: "Clear filters" }).click();
  await expect(find).toHaveValue("");
  await title(page, "Batches");
  await page.goBack();
  await title(page, "U.S. census · 1950");
  await expect(find).toHaveValue("moving");
  await page.locator(".kinds a", { hasText: "1860" }).click();
  await title(page, "U.S. census · 1860");
  await expect(page.getByRole("link", { name: "Moving around", exact: true })).toBeVisible();
  expect(documents).toEqual([]);
  expect(mine()).toEqual([]);

  // The address still says it all, so a reload or a shared link opens the same list.
  await page.reload();
  await title(page, "U.S. census · 1860");
  await expect(page.getByRole("link", { name: "Moving around", exact: true })).toBeVisible();
});

test("a workbook stays open behind the other pages", async ({ page }) => {
  await signIn(page, "/spreadsheets");
  await page.getByLabel("Choose a workbook").setInputFiles(process.env.INTAKE_XLSX!);
  const name = page.getByLabel("Name for column C");
  await name.fill("Alternate age");
  const { documents } = listen(page);
  await main(page).getByRole("link", { name: "Batches" }).click();
  await title(page, "Batches");
  await expect(page.getByRole("alertdialog")).toBeHidden();
  await expect(name).toBeHidden();
  await page.keyboard.press("/");
  await expect(page.getByRole("searchbox", { name: "Find a batch" })).toBeFocused();
  await page.goBack();
  await expect(name).toHaveValue("Alternate age");
  expect(documents).toEqual([]);

  // Only closing the document would lose it, and that asks from any page.
  await main(page).getByRole("link", { name: "Templates" }).click();
  await title(page, "Templates");
  const question = page.waitForEvent("dialog");
  const closing = page.reload().catch(() => {});
  const dialog = await question;
  expect(dialog.type()).toBe("beforeunload");
  await dialog.accept();
  await closing;
});

test("typed work is asked about, on a link and on Back", async ({ page }) => {
  await signIn(page, "/batches/" + moves);
  await page.getByLabel("page", { exact: true }).fill("1");
  await page.getByLabel("line", { exact: true }).fill("2");
  await page.getByRole("button", { name: "Open row" }).click();
  const given = page.getByLabel("Given Name", { exact: true });
  await expect(given).toHaveValue("Ada");
  await expect(page).toHaveURL(/rows\/1\/2$/);
  // The desk keeps its sidebar small, and the button says so.
  const side = page.getByRole("button", { name: "Show the sidebar" });
  await expect(side).toHaveAttribute("aria-expanded", "false");
  await given.fill("Adah");

  const question = page.getByRole("alertdialog");
  await page.getByRole("link", { name: "Moving around" }).click();
  await expect(question).toContainText("Leave without saving?");
  await question.getByRole("button", { name: "Cancel" }).click();
  await expect(given).toHaveValue("Adah");
  await page.evaluate(() => history.back());
  await expect(question).toContainText("Leave without saving?");
  await question.getByRole("button", { name: "Cancel" }).click();
  await expect(given).toHaveValue("Adah");
  await expect(page).toHaveURL(/rows\/1\/2$/);
  await page.evaluate(() => history.back());
  await question.getByRole("button", { name: "Leave the page" }).click();
  await title(page, "Moving around");
  await expect(page).toHaveURL(new RegExp("/batches/" + moves + "$"));
});

test("pressing Back again while the question is open asks once, about the last press", async ({
  page,
}) => {
  await signIn(page);
  await title(page, "Batches");
  await page.evaluate((id) => location.assign("/batches/" + id), moves);
  await title(page, "Moving around");
  const given = await openRow(page, 3);
  await given.fill("Thomas");
  const question = page.getByRole("alertdialog");
  const back = () => page.evaluate(() => history.back());

  await back();
  await expect(question).toBeVisible();
  await back();
  await expect(page).toHaveURL(/\/$/);
  await expect(question).toBeVisible();
  await question.getByRole("button", { name: "Cancel" }).click();
  await expect(page).toHaveURL(/rows\/1\/3$/);
  await expect(given).toHaveValue("Thomas");

  // Forward to the page that is still there answers the question.
  await back();
  await expect(question).toBeVisible();
  await page.evaluate(() => history.forward());
  await expect(question).toBeHidden();
  await expect(page).toHaveURL(/rows\/1\/3$/);
  await expect(given).toHaveValue("Thomas");

  await back();
  await expect(question).toBeVisible();
  await back();
  await expect(page).toHaveURL(/\/$/);
  await question.getByRole("button", { name: "Leave the page" }).click();
  await title(page, "Batches");
  await expect(page).toHaveURL(/\/$/);
});

test("a page somebody agreed to leave takes no more typing and no shortcut", async ({ page }) => {
  await signIn(page, "/batches/" + moves);
  const given = await openRow(page, 1);
  await given.fill("Ruthie");
  const saves: string[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST") saves.push(r.url());
  });
  const free = await slow(page, "**/batches/" + golden);
  await page.evaluate((id) => location.assign("/batches/" + id), golden);
  await page.getByRole("alertdialog").getByRole("button", { name: "Leave the page" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-busy");
  await expect(page.locator("#main")).toHaveAttribute("inert");
  await page.keyboard.type("lost");
  await page.keyboard.press("Control+Enter");
  await expect(given).toHaveValue("Ruthie");
  free();
  await expect(page).toHaveURL(new RegExp("/batches/" + golden + "$"));
  await expect(page.locator("#main")).not.toHaveAttribute("inert");
  expect(saves).toEqual([]);
});

test("a page read before a save is brought up to date", async ({ page }) => {
  await signIn(page, "/batches/" + kept);
  await expect(page.getByText("0 of 66 confirmed")).toBeVisible();
  await page.getByLabel("Physical page for scan_01.png").fill("1");
  await page.getByRole("button", { name: "Confirm", exact: true }).first().click();
  await expect(page.getByText("1 of 66 confirmed")).toBeVisible();
  await main(page).getByRole("link", { name: "Templates" }).click();
  await title(page, "Templates");
  await page.goBack();
  await expect(page.getByText("1 of 66 confirmed")).toBeVisible();
  await expect(page.getByLabel("Physical page for scan_01.png")).toHaveValue("1");

  // The same page is asked for again, and saved to before the answer comes.
  const free = await slow(page, "**/batches/" + kept);
  const asked = page.waitForRequest("**/batches/" + kept);
  await page.evaluate((id) => location.assign("/batches/" + id), kept);
  await asked;
  await page.waitForTimeout(300);
  await page.getByLabel("Physical page for scan_02.png").fill("2");
  await page.getByRole("button", { name: "Confirm", exact: true }).first().click();
  await expect(page.getByText("2 of 66 confirmed")).toBeVisible();
  free();
  await expect(page.locator("html")).not.toHaveAttribute("data-busy");
  await expect(page.getByText("2 of 66 confirmed")).toBeVisible();
  await expect(page.getByLabel("Physical page for scan_02.png")).toHaveValue("2");
});

test("a row that opens late takes over neither the page nor the next row", async ({ page }) => {
  await signIn(page, "/batches/" + moves);
  let free = () => {};
  const held = new Promise<void>((done) => (free = done));
  const order: string[] = [];
  let claims = 0;
  await page.route("**/review/claim", async (route) => {
    const n = ++claims;
    order.push("asked " + n);
    if (n === 1) await held;
    const response = await route.fetch();
    order.push("answered " + n);
    await route.fulfill({ response });
  });
  const claim = page.waitForRequest("**/review/claim");
  await page.getByRole("link", { name: /^Review \d+ row/ }).click();
  await claim;
  await main(page).getByRole("link", { name: "Templates" }).click();
  await title(page, "Templates");
  await page.evaluate((id) => location.assign("/batches/" + id + "/rows/1/4"), moves);
  await page.waitForTimeout(300);
  await expect(page).toHaveURL(/\/layouts$/);
  free();
  await expect(page.getByLabel("Given Name", { exact: true })).toHaveValue("Ann");
  await expect(page).toHaveURL(/rows\/1\/4$/);
  // The server keeps one row for a tab, the last one asked for.
  expect(order).toEqual(["asked 1", "answered 1", "asked 2", "answered 2"]);
});

test("a form that leaves wins over a page still on its way", async ({ page }) => {
  await signIn(page);
  let free = () => {};
  const held = new Promise<void>((done) => (free = done));
  await page.route("**/batches/" + golden, async (route) => {
    await held;
    await route.continue().catch(() => {});
  });
  const asked = page.waitForRequest("**/batches/" + golden);
  await page.evaluate((id) => location.assign("/batches/" + id), golden);
  await asked;
  await page.locator('summary[aria-label^="Account for"]').click();
  await page.getByRole("button", { name: "Sign out" }).click({ noWaitAfter: true });
  free();
  await expect(page).toHaveURL(/\/login/);
  await page.waitForTimeout(300);
  await expect(page).toHaveURL(/\/login/);
});

test("somebody else signing in from another tab sees none of the last person's pages", async ({
  page,
  context,
}) => {
  const preloaded = ready(page, "/admin/users");
  await signIn(page, "/spreadsheets");
  await page.getByLabel("Choose a workbook").setInputFiles(process.env.INTAKE_XLSX!);
  const column = page.getByLabel("Name for column C");
  await column.fill("Alternate age");
  await main(page).getByRole("link", { name: "Batches" }).click();
  await title(page, "Batches");
  await preloaded;
  const other = await context.newPage();
  await other.goto("/");
  await other.locator('summary[aria-label^="Account for"]').click();
  await other.getByRole("button", { name: "Sign out" }).click();
  await other.getByLabel("Email address").fill("nojs@example.edu");
  await other.getByLabel("Password", { exact: true }).fill("a-long-test-password");
  await other.getByRole("button", { name: "Sign in" }).click();
  await expect(other).not.toHaveURL(/login/);
  await page.bringToFront();
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  // The workbook that was left open is not theirs to see. The browser asks before it goes.
  const link = main(page).getByRole("link", { name: "Spreadsheets" });
  page.once("dialog", (dialog) => dialog.dismiss());
  const refused = page.waitForEvent("dialog");
  await link.click({ noWaitAfter: true });
  await refused;
  await page.waitForTimeout(300);
  await expect(column).toBeHidden();
  await title(page, "Batches");
  page.once("dialog", (dialog) => dialog.accept());
  await link.click();
  await expect(page.locator('summary[aria-label="Account for nojs@example.edu"]')).toBeVisible();
  await expect(column).toHaveCount(0);
  await main(page).getByRole("link", { name: "Batches" }).click();
  await page.evaluate(() => location.assign("/admin/users"));
  await expect(page.getByText("Only an admin can do this.")).toBeVisible();
  await expect(page.locator('summary[aria-label="Account for nojs@example.edu"]')).toBeVisible();
});

test("Back returns to the same place in a long page", async ({ page }) => {
  await signIn(page, "/batches/" + kept);
  await title(page, "Deep manifest");
  await page.evaluate(() => {
    scrollTo(0, 900);
    const left = () => (document.documentElement.dataset.left = String(scrollY));
    (window as any).navigation.addEventListener("navigate", left, { once: true });
  });
  await main(page).getByRole("link", { name: "Accounts" }).click();
  await title(page, "Accounts");
  expect(await page.evaluate(() => scrollY)).toBe(0);
  await page.goBack();
  await title(page, "Deep manifest");
  const left = Number(await page.locator("html").getAttribute("data-left"));
  expect(left).toBeGreaterThan(0);
  await expect.poll(() => page.evaluate(() => scrollY)).toBe(left);
});

test("signing out elsewhere, and a page that is gone, are answered by the server", async ({
  page,
  context,
}) => {
  await signIn(page);
  await page.evaluate(() => location.assign("/batches/999999"));
  await expect(page.getByText("Batch not found")).toBeVisible();
  await page.goto("/");
  await context.clearCookies();
  await page.evaluate((id) => location.assign("/batches/" + id), golden);
  await expect(page).toHaveURL(new RegExp("/login\\?next=/batches/" + golden));
});

test("a browser without the Navigation API gets ordinary pages", async ({ page }) => {
  await page.addInitScript(() => Object.defineProperty(window, "navigation", { value: undefined }));
  await signIn(page);
  await whose(page)
    .getByRole("link", { name: /All batches/ })
    .click();
  await expect(whose(page).locator("[aria-current]")).toContainText("All batches");
  await main(page).getByRole("link", { name: "Templates" }).click();
  await title(page, "Templates");
  await page.goBack();
  await title(page, "Batches");
  await expect(whose(page).locator("[aria-current]")).toContainText("All batches");
});
