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
  await page.getByRole("link", { name: "Spreadsheets", exact: true }).click();
  await page.getByLabel(/Choose a workbook/).setInputFiles(process.env.INTAKE_XLSX!);
  await expect(page.getByRole("heading", { name: "fictional.xlsx" })).toBeVisible();
  await expect(page.getByText("2 sheets, 1 hidden.")).toBeVisible();
  await expect(page.getByLabel("Headings are in row")).toHaveValue("2");
  await expect(page.getByText(/1 merged range.*A1:B1/)).toBeVisible();
  await expect(page.getByText(/formula/i).first()).toBeVisible();
  await expect(page.getByText(/1 hidden row included, such as 4/)).toBeVisible();
  await click("D3");
  await expect(page.locator(".book-cell")).toContainText('D3 holds "23", shown as 00023');

  await page.getByLabel("Each row is a").selectOption("Person");
  await expect(page.getByLabel("Name for column A")).toHaveValue("Line Number");
  await expect(page.getByLabel("Name for column B")).toHaveValue("");
  await expect(page.getByLabel("Name for column C")).toHaveValue("");
  await page.getByLabel("Name for column B").fill("Age");
  await page.getByLabel("Name for column C").fill("Age");
  await expect(page.getByText(/Two columns share the name/)).toBeVisible();
  await expect(page.getByText("Used twice")).toHaveCount(2);
  await page.getByLabel("Name for column C").fill("Alternate age");

  // Leaving asks first. Staying keeps the names, and the button that was pressed is usable again.
  const account = page.locator('summary[aria-label^="Account for"]');
  const out = page.getByRole("button", { name: "Sign out" });
  await account.click();
  const asked = page.waitForEvent("dialog", (question) => {
    void question.dismiss();
    return true;
  });
  await out.click();
  expect((await asked).type()).toBe("beforeunload");
  await expect(page.locator("[data-pending]")).toHaveCount(0);
  await expect(page.getByLabel("Name for column C")).toHaveValue("Alternate age");
  await page.keyboard.press("Escape");
  await page.getByLabel(/to look at/).selectOption("4");
  await expect(page.locator(".book-cell", { hasText: "Same line as the row above" })).toBeVisible();
  await click("First");

  await page.getByText("Check rows against a scan").click();
  const id = JSON.parse(process.env.MANIFEST_BATCHES!).golden;
  await page.getByRole("combobox", { name: "Batch", exact: true }).selectOption(String(id));
  const scans = page.getByRole("combobox", { name: "Scan", exact: true });
  await expect(scans.locator("option").nth(1)).toBeAttached();
  const census = scans.locator("option").filter({ hasText: "sheet_01.jpg" });
  await expect(census).toHaveCount(1);
  await scans.selectOption((await census.getAttribute("value"))!);
  await page.getByAltText(/Reference scan/).evaluate((image: HTMLImageElement) => image.decode());
  await page.getByLabel("Printed line, or what you matched on").fill("Different line");
  await click("Mismatch at row 3");
  await page.getByText("Reuse these names on another sheet").click();
  await page.getByLabel("Form or schedule").fill("Pilot");
  const profile = await download("Save the names", "column-profile.json");
  await page.getByLabel("Name for column B").fill("");
  await page.getByLabel("Load saved names").setInputFiles(profile);
  await page.getByRole("alertdialog").getByRole("button", { name: "Replace names" }).click();
  await expect(page.getByLabel("Name for column B")).toHaveValue("Age");
  const preview = await download("Everything, with your notes (JSON)", "unaligned-preview.json");
  const plan = JSON.parse(await readFile(preview, "utf8"));
  expect(plan.status).toBe("unaligned");
  expect(plan.anchors).toMatchObject([{ row: 3, batch: id, result: "Mismatch" }]);
  expect(plan.workbook.rows["3"]["2"][0]).toBe("3/12");
  expect(plan.workbook.rows["3"]["3"][0]).toBe("0");
  expect(plan.workbook.rows["3"]["5"][0]).toBe("None");
  expect(plan.workbook.rows["3"]["6"][2]).toBe("=C3+1");
  const xlsx = await download("Spreadsheet with these names (XLSX)", "unaligned-draft.xlsx");
  expect((await readFile(xlsx)).subarray(0, 2).toString()).toBe("PK");

  await page.getByRole("combobox", { name: "Worksheet", exact: true }).selectOption("1");
  await page.getByRole("alertdialog").getByRole("button", { name: "Close the sheet" }).click();
  await expect(page.getByText("This sheet is hidden in the workbook.")).toBeVisible();
  await page.getByText("Reuse these names on another sheet").click();
  await page.getByLabel("Load saved names").setInputFiles(profile);
  await expect(page.getByRole("main").getByRole("alert")).toContainText(
    "These names belong to a sheet with different headings",
  );
  await expect(page.getByLabel("Name for column A")).toHaveValue("");
  // Nothing is left to lose here, so leaving does not ask.
  await page.getByRole("link", { name: "Batches", exact: true }).click();
  await expect(page.getByRole("searchbox", { name: "Find a batch" })).toBeVisible();
});
