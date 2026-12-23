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
      await page.screenshot({
        path: testInfo.outputPath(name + "-" + width + ".png"),
        fullPage: true,
      });
    }
  }
  await page.goto("/");
  await check("login");
  await page.getByLabel("Email address").fill("reviewer@example.edu");
  await page.getByLabel("Password", { exact: true }).fill("a-long-test-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText("Live", { exact: true })).toBeVisible();
  await check("dashboard");
  await page.getByRole("link", { name: "Bastrop Township", exact: true }).click();
  await expect(page.getByText("Live", { exact: true })).toBeVisible();
  await check("batch");
  await page.getByRole("link", { name: "Review 3 rows" }).click();
  const surname = page.getByLabel("Surname", { exact: true });
  await expect(surname).toHaveValue("Lewis");
  const crop = page.getByAltText("Complete row 1", { exact: true });
  await expect(crop).toBeVisible();
  await page.getByRole("button", { name: "Zoom in" }).click();
  await page.getByRole("button", { name: "Move focus down a quarter row" }).click();
  await expect(page.getByText("Adjusted view")).toBeVisible();
  await page.getByRole("button", { name: "Reset scan view" }).click();
  await expect(crop).toBeVisible();
  await page.getByRole("button", { name: "Find on scan" }).click();
  await page.getByRole("button", { name: "Line up several rows" }).click();
  const scan = page.getByAltText("Original scan for row selection");
  await scan.evaluate((img: HTMLImageElement) => img.decode());
  const box = (await scan.boundingBox())!;
  for (const [line, y] of [
    [1, 0.33],
    [3, 0.35],
  ]) {
    await page.getByLabel("Printed line").fill(String(line));
    await scan.click({ position: { x: box.width / 2, y: box.height * y } });
  }
  await page.getByRole("button", { name: "Done" }).click();
  await expect(page.getByText(/Page guides/)).toBeVisible();
  await expect(surname).toHaveValue("Lewis");
  await expect(page).toHaveURL(/rows\/1\/1$/);
  await check("row");
  await surname.fill("Louis");
  // The reader never returned the other columns, so the first save asks and the second one saves.
  await surname.press("Control+Enter");
  await expect(page.getByText(/Nothing was read for 11 cells/)).toBeVisible();
  await surname.press("Control+Enter");
  await expect(surname).toHaveValue("Brown");
  // A cell the model was unsure of asks for a look, until the reviewer has been on it.
  const given = page.getByLabel("Given Name", { exact: true });
  const tag = page.locator("tr.active td", { has: given }).locator(".tag");
  await expect(tag).toHaveText("check");
  await given.focus();
  await surname.focus();
  await expect(tag).toHaveText("looked at");
  await expect(page.getByText(/Page guides/)).toBeVisible();
  await page.getByRole("button", { name: "Skip this row" }).click();
  await expect(surname).toHaveValue("Smyth");
  await page.getByRole("link", { name: "Bastrop Township", exact: true }).click();
  await page.locator("ol.steps summary", { hasText: "Release" }).click();
  await page.getByRole("link", { name: "Check rows & release" }).click();
  await expect(page.getByText(/Missing lines · 4-30/)).toBeVisible();
  await expect(page.getByRole("button", { name: "Approve and export" })).toHaveCount(0);
  await check("coverage");
  await page.getByRole("button", { name: "Export draft" }).click();
  await expect(page.getByRole("heading", { name: /Draft export/ })).toBeVisible();
  await expect(page.getByRole("link", { name: "Cell status by line" })).toBeVisible();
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
  await page.getByText("Import scans").click();
  await page.getByLabel("Batch name").fill("Bastrop import");
  await page.getByLabel("Census year").fill("1920");
  await page.locator('input[name="state"]').fill("Texas");
  await page.locator('input[name="county"]').fill("Bastrop");
  await page.getByLabel("Enumeration district").fill("11-2A");
  await page.locator('input[name="files"]').setInputFiles(process.env.SCAN_FOLDER!);
  await page.getByRole("button", { name: "Import and check pages" }).click();
  await expect(page.getByRole("heading", { name: "Bastrop import" })).toBeVisible();
  await page.getByLabel("Physical page for sheet_01.png").fill("1");
  await page.getByRole("button", { name: "Confirm", exact: true }).click();
  await expect(page.getByRole("button", { name: "Start reading" })).toBeVisible();
  await page.getByText("More options").click();
  const pipeline = page.getByLabel("Pipeline for review and export");
  const compare = page.getByLabel("Also run the other pipeline for comparison");
  await expect(compare).not.toBeChecked();
  await pipeline.selectOption("pearl");
  await compare.check();
  await page.getByLabel("Models to use").selectOption("both");
  await expect(pipeline).toHaveValue("pearl");
  await expect(compare).toBeChecked();
  await page.locator("ol.steps summary", { hasText: "Release" }).click();
  await page.getByRole("link", { name: "Compare model drafts" }).click();
  await expect(page.getByText("No review draft is ready yet.")).toBeVisible();
  await expect(page.getByText(/No drafts saved/)).toBeVisible();
  await page.goto("/?tab=all");
  const kind = page.getByRole("combobox", { name: "Kind of record", exact: true }).last();
  await kind.selectOption({ label: "U.S. census · 1920" });
  await expect(page.getByRole("heading", { name: "U.S. census · 1920" })).toBeVisible();
  await expect(page.locator(".batch-card")).toHaveCount(1);
  await expect(page.locator(".batch-card")).toContainText("Bastrop import");
  await kind.selectOption({ label: "All records" });
  await expect(page.getByRole("heading", { name: "Batches", exact: true })).toBeVisible();
  await page.getByLabel("Find a batch").fill("11-2a import");
  await expect(page.locator(".batch-card")).toHaveCount(1);
  await page.getByLabel("Find a batch").fill("");
  await expect(page.getByRole("link", { name: "Bastrop Township", exact: true })).toBeVisible();
});

test("import a record that is not a census and name its columns", async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("Email address").fill("reviewer@example.edu");
  await page.getByLabel("Password", { exact: true }).fill("a-long-test-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByText("Import scans").click();
  await page.locator('select[name="record_type"]').selectOption({ label: "Something else" });
  await page.getByLabel("What is it called?").fill("Passenger list");
  await expect(page.getByLabel("Census year")).toHaveCount(0);
  await page.getByLabel("Date or period").fill("March 1907");
  await page.getByLabel("Batch name").fill("Galveston arrivals");
  await page.locator('input[name="files"]').setInputFiles(process.env.SCAN_FOLDER!);
  await page.getByRole("button", { name: "Import and check pages" }).click();
  await expect(page.getByRole("heading", { name: "Galveston arrivals" })).toBeVisible();
  await page.getByLabel("Physical page for sheet_01.png").fill("1");
  await page.getByRole("button", { name: "Confirm", exact: true }).click();

  // Nothing can be read until somebody says which columns the form has.
  const columns = page.getByLabel("Columns to read");
  await expect(columns).toBeVisible();
  await expect(page.getByRole("button", { name: "Start reading" })).toHaveCount(0);
  await columns.fill("Line Number\tTicket\tPassenger\tLast Residence");
  await page.getByRole("button", { name: "Use these columns" }).click();
  await expect(page.getByText("3 named")).toBeVisible();
  await expect(page.getByRole("button", { name: "Start reading" })).toBeVisible();

  await page.getByRole("link", { name: /^Passenger list/ }).click();
  await expect(page.getByRole("heading", { name: "Passenger list" })).toBeVisible();
  await expect(page.locator(".batch-card")).toHaveCount(1);
  await expect(page.locator(".batch-card")).toContainText("March 1907");
  await page.getByText("Import scans").click();
  await page
    .getByLabel("Use columns you already have")
    .selectOption({ label: "Passenger list (3)" });
  await expect(columns).toHaveValue("Ticket\nPassenger\nLast Residence");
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
