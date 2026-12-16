import { test, expect } from "@playwright/test";

test("edit detected fields and reuse a template without carrying over cell text", async ({
  page,
}) => {
  test.setTimeout(60000);
  await page.goto("/");
  await page.getByLabel("Email address").fill("reviewer@example.edu");
  await page.getByLabel("Password", { exact: true }).fill("a-long-test-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText("Live", { exact: true })).toBeVisible();
  const png = await page.evaluate(() => {
    const canvas = document.createElement("canvas");
    canvas.width = 960;
    canvas.height = 640;
    const ctx = canvas.getContext("2d")!;
    ctx.fillStyle = "white";
    ctx.fillRect(0, 0, 960, 640);
    ctx.fillStyle = "black";
    for (let y = 60; y <= 540; y += 60) ctx.fillRect(40, y, 882, 2);
    for (let x = 40; x <= 920; x += 220) ctx.fillRect(x, 60, 2, 482);
    ctx.font = "24px sans-serif";
    ["Name", "Age", "Trade", "Town"].forEach((label, i) => ctx.fillText(label, 54 + i * 220, 98));
    return canvas.toDataURL("image/png").split(",")[1];
  });
  async function upload(name: string) {
    await page.goto("/layouts");
    await page.getByLabel("Upload a scan").setInputFiles({
      name,
      mimeType: "image/png",
      buffer: Buffer.from(png, "base64"),
    });
    await expect(page.getByRole("heading", { name, exact: true })).toBeVisible({ timeout: 20000 });
  }
  const click = async (name: string) => page.getByRole("button", { name, exact: true }).click();
  await upload("sample-a.png");
  const source = page.url();
  await page.getByLabel("Observed header 1", { exact: true }).fill("Name as written");
  await page.getByLabel("Mapped field 1", { exact: true }).fill("Full name");
  await click("Rows");
  await click("Split row");
  await page.getByLabel("Printed line or label").fill("1B");
  await click("Cells");
  await page.getByLabel("Cell text").fill("Sample entry");
  await click("Save as template");
  await page.getByLabel("Template name").fill("Register");
  await click("Save new template");
  await expect(page.getByText("Page and template saved.")).toBeVisible();
  await page.reload();
  await click("Rows");
  await click("Next row");
  await expect(page.getByLabel("Printed line or label")).toHaveValue("1B");
  await click("Cells");
  await expect(page.getByLabel("Cell text")).toHaveValue("Sample entry");
  await upload("sample-b.png");
  expect(page.url()).not.toBe(source);
  await page.getByLabel("Reusable template").selectOption({ label: "Register · v1" });
  await click("Apply template");
  await expect(page.getByLabel("Mapped field 1", { exact: true })).toHaveValue("Full name");
  await click("Rows");
  await click("Next row");
  await expect(page.getByLabel("Printed line or label")).toHaveValue("1B");
  await click("Cells");
  await expect(page.getByLabel("Cell text")).toHaveValue("");
  await click("Save page");
  await expect(page.getByText("Page layout saved.")).toBeVisible();
  await page.getByRole("link", { name: "Transcribe cells" }).click();
  await expect(page.getByText("gpt-6.3-astra", { exact: true })).toBeVisible();
  await click("Send to both models");
  await expect(page.getByText("1 flagged for review")).toBeVisible();
  await expect(page.getByText("Allen", { exact: true })).toBeVisible();
  await expect(page.getByText("Allan", { exact: true })).toBeVisible();
  await page.getByLabel("Corrected text").fill("Allin");
  await click("Save correction");
  await expect(page.getByText("0 flagged for review")).toBeVisible();
  await page.reload();
  await page.getByLabel("Review queue").selectOption("reviewed");
  await expect(page.getByText(/Reviewed · Allin/)).toBeVisible();
  await page.getByRole("link", { name: "Layout editor" }).click();
  await expect(page.getByRole("link", { name: "Review transcription" })).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  // Later page-only edits must survive opening a template from the library.
  await page.goto(source);
  await page.getByLabel("Mapped field 1", { exact: true }).fill("Changed on one page");
  await click("Save page");
  await expect(page.getByText("Page layout saved.")).toBeVisible();
  await page.goto("/layouts");
  await page.getByRole("link", { name: "Edit Register · v1" }).click();
  await expect(page.getByText(/This page differs from Register/)).toBeVisible();
  await expect(page.getByLabel("Mapped field 1", { exact: true })).toHaveValue(
    "Changed on one page",
  );
  await click("Rows");
  await click("Next row");
  await click("Cells");
  await expect(page.getByLabel("Cell text")).toHaveValue("Sample entry");
});
