import { test, expect, type Page } from "@playwright/test";

// The review screen as a spreadsheet: one keystroke per finished row, household numbers carried
// down, a note where race is blank, and columns the reader was never asked for.
const household: number = JSON.parse(process.env.MANIFEST_BATCHES!).household;
const row = (line: number) => "/batches/" + household + "/rows/1/" + line;
const cell = (page: Page, column: string) => page.getByLabel(column, { exact: true });
const tag = (page: Page, column: string) =>
  page.locator("tr.active td", { has: cell(page, column) }).locator(".tag");

test("a household is finished from the keyboard with its numbers filled down", async ({ page }) => {
  await page.goto(row(1));
  await page.getByLabel("Email address").fill("reviewer@example.edu");
  await page.getByLabel("Password", { exact: true }).fill("a-long-test-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(cell(page, "Surname")).toHaveValue("Nash");

  // Race stays empty and says so. It is never guessed.
  await expect(cell(page, "Race")).toHaveValue("");
  await expect(tag(page, "Race")).toHaveText("not marked?");
  await cell(page, "Race").focus();
  await expect(page.getByText(/Race was rarely marked in 1860/)).toBeVisible();

  // A reload comes back to the row, without asking about "another tab".
  await page.reload();
  await expect(cell(page, "Surname")).toHaveValue("Nash");

  // The highlight moves to the cell in hand.
  const lens = page.locator(".lens");
  const at = async () => (await lens.boundingBox())!.x;
  await cell(page, "Surname").focus();
  await expect(lens).toBeVisible();
  await page.waitForTimeout(500);
  const surname = await at();
  await cell(page, "Birth Place").focus();
  await expect.poll(at).not.toBe(surname);

  // A column nobody asked the reader for can be added and filled.
  await page.getByLabel("Add a column the reader missed").selectOption("Real Estate Value");
  await expect(cell(page, "Real Estate Value")).toBeFocused();
  await page.keyboard.type("400");
  await page.keyboard.press("Control+Enter");

  // Line 2 has no numbers of its own, so they come from line 1.
  await expect(page).toHaveURL(/rows\/1\/2$/);
  await expect(cell(page, "Given Name")).toHaveValue("Ada");
  await expect(cell(page, "Dwelling Number")).toHaveValue("12");
  await expect(tag(page, "Dwelling Number")).toHaveText("from line 1");
  await expect(cell(page, "Family Number")).toHaveValue("14");
  await expect(cell(page, "Real Estate Value")).toHaveValue("");
  const columns = await page.locator(".sheet thead th > span").allTextContents();
  expect(columns.indexOf("Real Estate Value")).toBe(columns.indexOf("Occupation") + 1);
  // The reader was never asked for the added column, so leaving it empty raises no question.
  await page.keyboard.press("Control+Enter");
  await expect(cell(page, "Given Name")).toHaveValue("Tom");
  await page.keyboard.press("Control+Enter");
  await expect(cell(page, "Given Name")).toHaveValue("Ann");
  await expect(cell(page, "Dwelling Number")).toHaveValue("13");

  // Everything reached the spreadsheet.
  await page.goto("/batches/" + household);
  await page.locator("ol.steps summary", { hasText: "Release" }).click();
  await page.getByRole("button", { name: "Export draft" }).click();
  const href = await page.getByRole("link", { name: "CSV", exact: true }).getAttribute("href");
  const lines = (await (await page.request.get(href!)).text()).trim().split(/\r?\n/);
  const nash = lines.filter((line) => line.includes("Nash"));
  expect(nash).toHaveLength(3);
  for (const line of nash) expect(line).toContain("12,14,Nash");
  expect(nash[0]).toContain("400");
  expect(lines[0]).toContain("Occupation,Real Estate Value");
});
