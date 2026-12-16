import { test, expect } from "@playwright/test";

test("sign in, claim, edit, save and export with the real backend", async ({ page }, testInfo) => {
  const errors: string[] = [];
  page.on("pageerror", (err) => errors.push(err.message));
  page.on("console", (msg) => {
    if (msg.type() === "error") errors.push(msg.location().url + " " + msg.text());
  });
  async function check(name: string) {
    for (const width of [390, 1440]) {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await page.evaluate(() => document.fonts.ready);
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
        width,
      );
      await page.screenshot({ path: testInfo.outputPath(name + "-" + width + ".png"), fullPage: true });
    }
  }
  await page.goto("/");
  await check("login");
  await page.getByLabel("Email address").fill("reviewer@example.edu");
  await page.getByLabel("Password", { exact: true }).fill("a-long-test-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText("Live", { exact: true })).toBeVisible();
  await check("dashboard");
  await page.getByRole("link", { name: "Bastrop Township" }).click();
  await expect(page.getByText("Live", { exact: true })).toBeVisible();
  await check("batch");
  await page.getByRole("link", { name: "Review 3 rows" }).click();
  const surname = page.getByLabel("Surname", { exact: true });
  await expect(surname).toHaveValue("Lewis");
  const crop = page.getByAltText("Complete census row 1", { exact: true });
  await expect(crop).toBeVisible();
  await page.getByRole("button", { name: "Zoom in" }).click();
  await page.getByRole("button", { name: "Move focus down a quarter row" }).click();
  await expect(page.getByText("Adjusted view")).toBeVisible();
  await page.getByRole("button", { name: "Reset scan view" }).click();
  await expect(crop).toBeVisible();
  await page.getByRole("button", { name: "Find on scan" }).click();
  await page.getByRole("button", { name: "Calibrate multiple rows" }).click();
  const scan = page.getByAltText("Original scan for row selection");
  await scan.evaluate((img: HTMLImageElement) => img.decode());
  const box = (await scan.boundingBox())!;
  for (const [line, y] of [[1, 0.33], [3, 0.35]]) {
    await page.getByLabel("Printed line").fill(String(line));
    await scan.click({ position: { x: box.width / 2, y: box.height * y } });
  }
  await page.getByRole("button", { name: "Finish marking guides" }).click();
  await expect(page.getByText(/Page guides/)).toBeVisible();
  await expect(surname).toHaveValue("Lewis");
  await expect(page).toHaveURL(/rows\/1\/1$/);
  await check("row");
  await surname.fill("Louis");
  await surname.press("Control+Enter");
  await expect(surname).toHaveValue("Brown");
  await expect(page.getByText(/Page guides/)).toBeVisible();
  await page.getByRole("button", { name: "Skip this row" }).click();
  await expect(surname).toHaveValue("Smyth");
  await page.getByRole("link", { name: "Bastrop Township" }).click();
  await page.getByRole("link", { name: "Check rows & release" }).click();
  await expect(page.getByText(/Missing lines · 4-30/)).toBeVisible();
  await expect(page.getByRole("button", { name: "Approve and export" })).toHaveCount(0);
  await page.getByRole("button", { name: "Export draft" }).click();
  await expect(page.getByRole("heading", { name: /Draft export/ })).toBeVisible();
  await expect(page.getByRole("link", {name:"Cell status by line"})).toBeVisible();
  await expect(page.getByRole("link", { name: "XLSX" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Audit log" })).toBeVisible();
  await page.getByRole("link", { name: "Accounts" }).click();
  await expect(page.getByRole("button", { name: "Add account" })).toBeVisible();
  await page.locator('summary[aria-label^="Account for"]').click();
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page).toHaveURL(/login$/);
  expect(errors).toEqual([]);
});

test("import a folder and confirm the manifest without starting a paid run", async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("Email address").fill("reviewer@example.edu");
  await page.getByLabel("Password", { exact: true }).fill("a-long-test-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByText("Import another batch").click();
  await page.getByLabel("Batch name").fill("Bastrop import");
  await page.getByLabel("Census year").selectOption("1920");
  await page.locator('input[name="state"]').fill("Texas");
  await page.locator('input[name="county"]').fill("Bastrop");
  await page.getByLabel("Enumeration district").fill("11-2A");
  await page.locator('input[name="files"]').setInputFiles(process.env.SCAN_FOLDER!);
  await page.getByRole("button", { name: "Import and check pages" }).click();
  await expect(page.getByRole("heading", { name: "Bastrop import" })).toBeVisible();
  await page.getByLabel("Physical page for sheet_01.png").fill("1");
  await page.getByRole("button", { name: "Confirm", exact: true }).click();
  await expect(page.getByRole("button", { name: "Start extraction" })).toBeVisible();
  const pipeline = page.getByLabel("Pipeline for review and export");
  const compare = page.getByLabel("Also run the other pipeline for comparison");
  await expect(compare).not.toBeChecked();
  await pipeline.selectOption("pearl");
  await compare.check();
  await page.getByLabel("Models to use").selectOption("both");
  await expect(pipeline).toHaveValue("pearl");
  await expect(compare).toBeChecked();
  await page.getByRole("link", { name: "Compare model drafts" }).click();
  await expect(page.getByText("No review draft is ready yet.")).toBeVisible();
  await expect(page.getByText(/No drafts saved/)).toBeVisible();
  await page.goto("/?tab=all");
  const filters = page.getByRole("group", { name: "Filter batches" });
  await filters.getByLabel("Year").selectOption("1920");
  await filters.getByLabel("State").selectOption("Texas");
  await filters.getByLabel("County").selectOption("Bastrop");
  await filters.getByLabel("District").selectOption("11-2A");
  await filters.locator("select").last().selectOption({ index: 1 });
  await expect(page.locator(".batch-card")).toHaveCount(1);
  await expect(page.locator(".batch-card")).toContainText("Bastrop import");
  await page.getByRole("button", { name: "Clear filters" }).click();
  await expect(page.getByRole("link", { name: "Bastrop Township" })).toBeVisible();
});

test.describe("without JavaScript", () => {
  test.use({ javaScriptEnabled: false });
  test("a reviewer can claim and save through the server-rendered forms", async ({ page }) => {
    const { golden } = JSON.parse(process.env.MANIFEST_BATCHES!);
    await page.goto("/batches/" + golden + "/rows/1/2");
    await page.getByLabel("Email address").fill("nojs@example.edu");
    await page.getByLabel("Password", { exact: true }).fill("a-long-test-password");
    await page.getByRole("button", { name: "Sign in" }).click();
    await page.getByRole("button", { name: "Start reviewing" }).click();
    await expect(page.getByLabel("Surname", { exact: true })).toHaveValue("Brown");
    await page.getByRole("button", { name: "Save row & next" }).click();
    await expect(page.getByRole("button", { name: "Start reviewing" })).toBeVisible();
  });
});
