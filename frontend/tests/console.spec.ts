import { test, expect } from "@playwright/test";
test("investigate and review", async ({ page }) => {
  await page.goto("/");
  await page.getByText("Simulate incident").click();
  await expect(page.getByText("Probable storage exhaustion")).toBeVisible();
  await page.getByText("View plan").click();
  if (process.env.TEST_RUNTIME === "docker") {
    await page.getByText("Approve package").click();
    const download = page.waitForEvent("download");
    await page.getByText("Download package").click();
    const file = await download;
    expect(file.suggestedFilename()).toMatch(/\.json$/);
    return;
  }
  await expect(page.getByText("Approve package")).toBeDisabled();
  await page
    .getByPlaceholder("Review comment")
    .fill("Need source mount evidence");
  await page.getByText("Reject", { exact: true }).click();
  await expect(page.locator("main em").first()).toHaveText("rejected");
});

test("operations and document access", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Operations" }).click();
  await expect(page.getByText("Incident activity")).toBeVisible();
  await expect(page.getByText("Integration settings")).toBeVisible();
  await page.getByPlaceholder("Document title").fill("Capacity handbook");
  await page
    .locator("input[type=file]")
    .setInputFiles({
      name: "notes.md",
      mimeType: "text/markdown",
      buffer: Buffer.from("quartzcapacity synthetic disk recovery"),
    });
  await page.getByLabel("Approved for retrieval").check();
  await page.getByText("Upload version").click();
  await expect(page.getByText(/Stored · 1 chunks/)).toBeVisible();
  await page
    .getByPlaceholder("Search terms or incident ID")
    .fill("quartzcapacity");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await expect(
    page.getByText("Capacity handbook · notes.md · v1"),
  ).toBeVisible();
});
