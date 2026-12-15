const { test, expect } = require("@playwright/test");
const { randomUUID } = require("node:crypto");

test.use({ locale: "en" });

const button = (root, name) => root.getByRole("button", { name, exact: true });

async function openLibraries(page) {
  await page.goto("/");
  await button(page, "Sources of Knowledge").click();
  await page.getByRole("link", { name: "Libraries", exact: true }).click();
  await expect(page).toHaveURL(/\/libraries\/?(?:\?.*)?$/);
  await expect(button(page, "+ New Library")).toBeVisible();
}

async function checkImportErrors(page) {
  const dialog = page.getByRole("dialog");
  const open = button(page, "Import URL / YouTube");
  const submit = button(dialog, "Import");
  const alert = dialog.getByRole("alert");

  await open.click();
  await dialog.locator("#import-url").fill("ftp://example.invalid/lesson");
  await submit.click();
  await expect(alert).toHaveText("A valid HTTP(S) URL is required.");

  await button(dialog, "ZIP Archive").click();
  // Exercise the guard without allocating or transferring half a gigabyte.
  await dialog.locator("#import-zip").evaluate((input) => {
    const data = new DataTransfer();
    data.items.add(new File([], "over-limit.zip", { type: "application/zip" }));
    input.files = data.files;
    Object.defineProperty(input.files[0], "size", { value: 500 * 1024 * 1024 + 1 });
    input.dispatchEvent(new Event("change", { bubbles: true }));
  });
  await submit.click();
  await expect(alert).toHaveText("ZIP file exceeds 500 MB limit.");
  await button(dialog, "Cancel").click();

  const endpoint = "**/creator/libraries/*/import-url";
  // A general development installation may allow every plugin. Only simulate
  // this one response unless the test organization really denies url_import.
  const realPolicy = process.env.LAMB_LIBRARY_RESTRICTED === "1";
  if (!realPolicy) {
    await page.route(endpoint, (route) => route.fulfill({
      status: 403,
      headers: { "X-LAMB-Error": "library_plugin_denied" },
      json: { detail: "Import plugin 'url_import' is disabled for this organization. Check allowed_import_plugins." },
    }), { times: 1 });
  }
  await open.click();
  await dialog.locator("#import-url").fill("https://example.invalid/lesson");
  const denial = page.waitForResponse((response) =>
    response.request().method() === "POST" && response.url().endsWith("/import-url"));
  await submit.click();
  expect((await denial).status()).toBe(403);
  await expect(alert).toContainText("url_import");
  await expect(alert).toContainText(/organization/i);
  await button(dialog, "Cancel").click();
}

test("Library creation, document details, import errors, sharing and deletion", async ({ page }) => {
  await page.goto("/");
  const enabled = await page.evaluate(() => !!window.LAMB_CONFIG?.features?.enableLibraries);
  test.skip(!enabled && process.env.LAMB_LIBRARY_RESTRICTED !== "1", "Libraries are disabled in this deployment");
  expect(enabled).toBe(true);
  const name = "Library UI " + randomUUID();
  const filename = "lesson-" + randomUUID() + ".txt";
  const library = page.getByRole("row").filter({ hasText: name });
  const doc = page.getByRole("row").filter({ has: button(page, filename) });
  const dialog = page.getByRole("dialog");
  let created = false;

  async function removeLibrary() {
    await expect(library).toHaveCount(1);
    await button(library, "Delete").click();
    await button(dialog, "Delete").click();
    await expect(library).toHaveCount(0);
    await expect(button(page, "+ New Library")).toBeVisible();
    await page.reload();
    await expect(button(page, "+ New Library")).toBeVisible();
    await expect(library).toHaveCount(0);
    created = false;
  }

  try {
    await test.step("Create a private library through Sources of Knowledge", async () => {
      await openLibraries(page);
      await button(page, "+ New Library").click();
      await dialog.locator("#lib-name").fill(name);
      await dialog.locator('button[type="submit"]').click();
      await expect(library).toBeVisible();
      created = true;
      await button(library, "View").click();
      await expect(button(page, "Private")).toBeVisible();
    });

    await test.step("Upload text and verify item metadata and links", async () => {
      await page.locator("#upload-file").setInputFiles({
        name: filename, mimeType: "text/plain", buffer: Buffer.from("Fieldwork notes for the practice library.\n"),
      });
      await button(page, "Upload").click();
      await expect(doc.getByText("ready", { exact: true })).toBeVisible({ timeout: 45_000 });
      await button(doc, filename).click();
      const details = page.getByRole("region", { name: "Item details" });
      await expect(details.getByText(filename, { exact: true })).toBeVisible();
      await expect(details.getByText("simple_import", { exact: true })).toBeVisible();
      await expect(details.locator("code").filter({ hasText: "/content/full.md" })).toBeVisible();
      await expect(details.locator("code").filter({ hasText: "/original/" + filename })).toBeVisible();
      const download = page.waitForEvent("download");
      await button(details, "Download original").click();
      const file = await download;
      expect(file.suggestedFilename()).toBe(filename);
      const chunks = [];
      for await (const chunk of await file.createReadStream()) chunks.push(chunk);
      expect(Buffer.concat(chunks).toString()).toBe("Fieldwork notes for the practice library.\n");
      await button(doc, filename).click();
    });

    await test.step("Validate URL, ZIP size and plugin denial", () => checkImportErrors(page));

    await test.step("Share, make private again and verify persistence", async () => {
      for (const [before, after] of [["Private", "Shared"], ["Shared", "Private"]]) {
        await button(page, before).click();
        await expect(button(page, after)).toBeVisible();
        await page.reload();
        await expect(button(page, after)).toBeVisible();
      }
    });

    await test.step("Delete the item and only the library created by this run", async () => {
      await button(doc, "Delete").click();
      await button(dialog, "Delete").click();
      await expect(page.getByRole("row").filter({ hasText: filename })).toHaveCount(0);
      await button(page, "Back to libraries").click();
      await removeLibrary();
    });
  } finally {
    if (created && !page.isClosed()) {
      await openLibraries(page);
      await removeLibrary();
    }
  }
});
