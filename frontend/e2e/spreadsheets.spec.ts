import { test, expect } from "@playwright/test";
import { readFile } from "node:fs/promises";

test("preview an unaligned workbook, inspect a scan, reuse an exact mapping and verify downloads", async ({
  page,
}, testInfo) => {
  const click = (name: string) => page.getByRole("button", { name, exact: true }).click();
  async function download(button: string, filename: string) {
    const waiting = page.waitForEvent("download");
    await click(button);
    const result = await waiting;
    expect(result.suggestedFilename()).toBe(filename);
    const path = testInfo.outputPath(filename);
    await result.saveAs(path);
    return path;
  }

  await page.goto("/");
  await page.getByLabel("Email address").fill("reviewer@example.edu");
  await page.getByLabel("Password", { exact: true }).fill("a-long-test-password");
  await click("Sign in");
  await page.getByRole("link", { name: "Check a spreadsheet" }).click();
  await page.getByLabel(/Choose a workbook/).setInputFiles(process.env.INTAKE_XLSX!);
  await expect(page.getByText(/fictional.xlsx · 2 sheets · 1 hidden/)).toBeVisible();
  await expect(page.getByLabel(/Header row · suggested/)).toHaveValue("2");
  await expect(page.getByText(/merged ranges including A1:B1/)).toBeVisible();
  await expect(page.getByText(/with missing or error results/)).toBeVisible();
  await expect(page.getByText(/Hidden rows include 4/)).toBeVisible();
  await click("D3");
  await expect(page.getByText('Original value "23"')).toBeVisible();
  await expect(page.getByText("With zero padding 00023")).toBeVisible();

  await page.getByLabel("One row represents").selectOption("Person");
  await click("Fill blank mappings with exact matches");
  await expect(page.getByLabel("Map column A")).toHaveValue("Line Number");
  await expect(page.getByLabel("Map column B")).toHaveValue("");
  await expect(page.getByLabel("Map column C")).toHaveValue("");
  await page.getByLabel("Map column B").fill("Age");
  await page.getByLabel("Map column C").fill("Age");
  await expect(page.getByText(/1 conflicting targets/)).toBeVisible();
  await page.getByLabel("Map column C").fill("Alternate age");
  await page.getByLabel(/flagged rows/).selectOption("4");
  await expect(page.locator("p").filter({ hasText: "Line restarts or repeats" })).toBeVisible();
  await click("First");

  await page.getByText("Compare a scan and record a manual anchor").click();
  const id = JSON.parse(process.env.MANIFEST_BATCHES!).golden;
  await page.getByRole("combobox", { name: "Batch", exact: true }).selectOption(String(id));
  const scans = page.getByLabel("Scan in upload order");
  await expect(scans.locator("option").nth(1)).toBeAttached();
  const census = scans.locator("option").filter({ hasText: "sheet_01.jpg" });
  await expect(census).toHaveCount(1);
  await scans.selectOption((await census.getAttribute("value"))!);
  await page.getByAltText(/Reference scan/).evaluate((image: HTMLImageElement) => image.decode());
  await page.getByLabel("Printed line or other evidence").fill("Different line");
  await click("Mismatch at row 3");
  await page.getByLabel("Form or schedule").fill("Pilot");
  const profile = await download("Download mapping", "column-profile.json");
  await page.getByLabel("Map column B").fill("");
  page.once("dialog", (dialog) => dialog.accept());
  await page.getByLabel("Load a saved mapping").setInputFiles(profile);
  await expect(page.getByLabel("Map column B")).toHaveValue("Age");
  const preview = await download("Download source & decisions (JSON)", "unaligned-preview.json");
  const plan = JSON.parse(await readFile(preview, "utf8"));
  expect(plan.status).toBe("unaligned");
  expect(plan.anchors).toMatchObject([{ row: 3, batch: id, result: "Mismatch" }]);
  expect(plan.workbook.rows["3"]["2"][0]).toBe("3/12");
  expect(plan.workbook.rows["3"]["3"][0]).toBe("0");
  expect(plan.workbook.rows["3"]["5"][0]).toBe("None");
  expect(plan.workbook.rows["3"]["6"][2]).toBe("=C3+1");
  const xlsx = await download("Download text draft (XLSX)", "unaligned-draft.xlsx");
  expect((await readFile(xlsx)).subarray(0, 2).toString()).toBe("PK");

  page.once("dialog", (dialog) => dialog.accept());
  await page.getByRole("combobox", { name: "Worksheet", exact: true }).selectOption("1");
  await expect(page.getByText("This sheet is hidden.")).toBeVisible();
  await page.getByLabel("Load a saved mapping").setInputFiles(profile);
  await expect(page.getByRole("main").getByRole("alert")).toContainText(
    "This profile cannot be applied",
  );
  await expect(page.getByLabel("Map column A")).toHaveValue("");
});
