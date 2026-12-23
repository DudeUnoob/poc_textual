import { test, expect, type Page } from "@playwright/test";

// What the interface itself promises on every page: the command menu, the choice of theme,
// shortcuts that can be turned off, a scan strip that keeps its height, and a question before
// typed work is thrown away.
const { interface: own, handover }: Record<string, number> = JSON.parse(
  process.env.MANIFEST_BATCHES!,
);
const row = (line: number) => "/batches/" + own + "/rows/1/" + line;
const search = (page: Page) => page.getByRole("combobox", { name: "Search batches and commands" });
const options = (page: Page, selected?: boolean) =>
  page.getByRole("dialog", { name: "Command menu" }).getByRole("option", { selected });
const theme = (page: Page) => page.evaluate(() => document.documentElement.dataset.theme);

async function signIn(page: Page, to = "/") {
  await page.goto(to);
  await page.getByLabel("Email address").fill("reviewer@example.edu");
  await page.getByLabel("Password", { exact: true }).fill("a-long-test-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).not.toHaveURL(/login/);
}

test("the command menu opens a batch, then a line, and gives focus back", async ({ page }) => {
  await signIn(page);
  const find = page.getByRole("searchbox", { name: "Find a batch" });
  await find.focus();
  await page.keyboard.press("Control+k");
  await expect(search(page)).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(find).toBeFocused();

  // Closing and opening again at once leaves a menu that works.
  await page.evaluate(() => {
    const press = () =>
      document.dispatchEvent(new KeyboardEvent("keydown", { key: "k", ctrlKey: true }));
    [1, 2, 3].forEach(press);
  });
  await expect(options(page).first()).toBeVisible();
  await page.waitForTimeout(200);
  await expect(options(page).first()).toBeVisible();
  await page.keyboard.type("no such batch anywhere");
  await expect(options(page)).toHaveCount(0);
  await search(page).fill("interface che");
  await expect(options(page, true)).toContainText("Interface checks");
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(new RegExp("/batches/" + own + "$"));

  await page.keyboard.press("Control+k");
  await page.keyboard.type("1 3");
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/rows\/1\/3$/);
  await expect(page.getByLabel("Given Name", { exact: true })).toHaveValue("Tom");
});

test("a theme lasts across pages, and single-key shortcuts can be turned off", async ({ page }) => {
  await signIn(page);
  await page.locator('summary[aria-label^="Account for"]').click();
  await page.getByRole("button", { name: "Dark", exact: true }).click();
  expect(await theme(page)).toBe("dark");
  await page.goto("/review-policy");
  expect(await theme(page)).toBe("dark");
  await page.goto("/");

  const list = page.getByRole("dialog", { name: "Keyboard shortcuts" });
  const find = page.getByRole("searchbox", { name: "Find a batch" });
  await page.locator("h1").click();
  await page.keyboard.press("/");
  await expect(find).toBeFocused();
  await page.keyboard.type("?");
  await expect(find).toHaveValue("?"); // typing is never a shortcut
  await find.fill("");
  await find.blur();
  await page.keyboard.press("?");
  await expect(list).toBeVisible();
  await list.getByRole("checkbox").uncheck();
  await page.keyboard.press("Escape");
  await expect(list).toBeHidden();
  await page.keyboard.press("?");
  await expect(list).toBeHidden();
});

test("the strip shows what will be saved, and typed work is not dropped silently", async ({
  page,
}) => {
  await signIn(page, row(1));
  const surname = page.getByLabel("Surname", { exact: true });
  await surname.focus();
  await expect(page.locator(".echo")).toHaveText("Nash");
  await surname.fill("Nashe");
  await expect(page.locator(".echo")).toHaveText("Nashe");

  const handle = page.getByRole("separator", { name: "Height of the scan" });
  const before = Number(await handle.getAttribute("aria-valuenow"));
  await handle.focus();
  await page.keyboard.press("PageDown");
  await expect(handle).toHaveAttribute("aria-valuenow", String(before + 64));

  await page.getByRole("button", { name: "Skip this row" }).click();
  const question = page.getByRole("alertdialog");
  await expect(question).toContainText("Leave this row without saving?");
  await question.getByRole("button", { name: "Cancel" }).click();
  await expect(surname).toHaveValue("Nashe");
  await expect(page).toHaveURL(/rows\/1\/1$/);

  await page.getByRole("button", { name: "Skip this row" }).click();
  await question.getByRole("button", { name: "Leave the row" }).click();
  await expect(page).toHaveURL(/rows\/1\/2$/);
  await expect(handle).toHaveAttribute("aria-valuenow", String(before + 64));
  await page.goto(row(1));
  await expect(surname).toHaveValue("Nash");
});

test("a menu command never saves the row, a note is unsaved work, and a phone can leave", async ({
  page,
}) => {
  // The tests above still hold lines 1 to 3.
  await signIn(page, row(4));
  const surname = page.getByLabel("Surname", { exact: true });
  await expect(surname).toHaveValue("Pryor");
  const saves: string[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST" && r.url().includes("/review/rows/")) saves.push(r.url());
  });

  await page.keyboard.press("Control+k");
  await page.keyboard.type("dark theme");
  await expect(options(page, true)).toContainText("Dark theme");
  await page.keyboard.press("Control+Enter");
  await expect(search(page)).toBeHidden();
  expect(await theme(page)).toBe("dark");
  await page.waitForTimeout(500);
  expect(saves).toEqual([]);
  await expect(surname).toHaveValue("Pryor");

  const note = page.getByLabel("Note for this row (optional)");
  await note.fill("Ink is faded here");
  await page.getByRole("button", { name: "Skip this row" }).click();
  const question = page.getByRole("alertdialog");
  await expect(question).toContainText("Leave this row without saving?");
  await question.getByRole("button", { name: "Cancel" }).click();
  await note.fill("");

  // On a phone the account menu opens over the row, and leads to the main pages.
  await page.setViewportSize({ width: 390, height: 844 });
  await page.locator('summary[aria-label^="Account for"]').click();
  await page.locator(".account-places").getByRole("link", { name: "Templates" }).click();
  await expect(page).toHaveURL(/layouts$/);
});

test("a page is finished only when nothing on it was set aside", async ({ page }) => {
  const second = "/batches/" + handover + "/rows/2/1";
  await signIn(page, "/batches/" + handover + "/rows/1/1");
  const surname = page.getByLabel("Surname", { exact: true });
  await surname.focus();
  await page.getByRole("button", { name: "Come back later" }).click();
  await page.keyboard.press("Control+Enter");
  await expect(page).toHaveURL(new RegExp(second + "$"));
  await expect(surname).toHaveValue("Pryor");
  await expect(page.getByText("Page 1 finished")).toBeHidden();

  await page.keyboard.press("Control+Enter");
  await expect(page).toHaveURL(/rows\/1\/1$/);
  await expect(page.getByText("Page 2 finished")).toBeVisible();
});

test("without JavaScript a phone still reaches every main page from a row", async ({ browser }) => {
  const context = await browser.newContext({
    baseURL: process.env.UI_TEST_URL,
    javaScriptEnabled: false,
    viewport: { width: 390, height: 844 },
  });
  const page = await context.newPage();
  await signIn(page, row(1));
  await page.locator('summary[aria-label^="Account for"]').click();
  const places = page.locator(".account-places");
  await expect(places.getByRole("link")).toHaveText([
    "Batches",
    "Templates",
    "Spreadsheets",
    "Accounts",
  ]);
  await places.getByRole("link", { name: "Spreadsheets" }).click();
  await expect(page).toHaveURL(/spreadsheets$/);
  await context.close();
});
