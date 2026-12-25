const { test, expect } = require("@playwright/test");
const fs = require("fs");
const path = require("path");
const {
  submitKnowledgeBaseCreation,
} = require("./utils/knowledge_base");
// Load .env explicitly and silence tips/logging via quiet: true
require("dotenv").config({ path: path.join(__dirname, ".env"), quiet: true });

// KB flow is serial because later steps depend on the KB created here.
// The organization needs a provider with an embedding model.
test.describe.serial("Creator flow (library + KB + question)", () => {
  const kbName = `pw_kb_${Date.now()}`;
  const libraryName = `pw_library_${Date.now()}`;

  async function openKb(page) {
    await page.goto("knowledgebases");
    await page.getByRole("button", { name: kbName }).click();
    await expect(page.getByRole("heading", { name: kbName })).toBeVisible();
  }

  test("Import a file into a library", async ({ page }) => {
    await page.goto("/");
    const token = await page.evaluate(() => localStorage.getItem("userToken"));
    const headers = { Authorization: `Bearer ${token}` };
    const made = await page.request.post("/creator/libraries", {
      headers,
      data: { name: libraryName },
    });
    expect(made.ok()).toBeTruthy();
    const { id } = await made.json();
    const sent = await page.request.post(`/creator/libraries/${id}/upload`, {
      headers,
      multipart: {
        plugin_name: "simple_import",
        file: fs.createReadStream(
          path.join(__dirname, "..", "fixtures", "ikasiker_fixture.txt"),
        ),
      },
    });
    expect(sent.ok()).toBeTruthy();
  });

  test("Create knowledge base", async ({ page }) => {
    await page.goto("knowledgebases");
    await page.getByRole("button", { name: /create knowledge base/i }).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByLabel(/name\s*\*/i).fill(kbName);
    await dialog.getByLabel(/description/i).fill("Playwright CI knowledge base");
    await submitKnowledgeBaseCreation(
      page,
      dialog.getByRole("button", { name: /create knowledge base/i }),
    );
    // It opens, to add its documents.
    await expect(page.getByRole("heading", { name: kbName })).toBeVisible();
  });

  test("Add the document of the library", async ({ page }) => {
    await openKb(page);
    await page.getByLabel("Library", { exact: true }).selectOption({ label: libraryName });
    await page.getByLabel("All of them").check();
    await page.getByRole("button", { name: "Add", exact: true }).click();
    const documents = page.getByRole("region", { name: "Documents" });
    await expect(documents.getByText("Ready")).toBeVisible({ timeout: 60_000 });
  });

  test("Try a question", async ({ page }) => {
    await openKb(page);
    await page.getByLabel("Question").fill("¿Cuántas becas Ikasiker se convocan?");
    await page.getByRole("button", { name: "Search", exact: true }).click();
    const answer = page.getByRole("region", { name: "Try a question" });
    await expect(answer.getByRole("listitem").first()).toBeVisible({ timeout: 60_000 });
  });

  test("Delete knowledge base", async ({ page }) => {
    await page.goto("knowledgebases");
    await page.waitForLoadState("networkidle");

    // Search for the KB to ensure it's visible
    const searchBox = page.locator('input[placeholder*="Search" i]');
    if (await searchBox.count()) {
      await searchBox.fill(kbName);
      await page.waitForTimeout(500);
    }

    // Find the KB row
    const kbRow = page.locator(`text=${kbName}`).first();
    await expect(kbRow).toBeVisible({ timeout: 10_000 });

    // Click the delete button (red button with "Delete" text)
    const deleteButton = page
      .locator(`tr:has-text("${kbName}")`)
      .locator("button.text-red-600", { hasText: /delete/i });
    await expect(deleteButton).toBeVisible({ timeout: 5_000 });
    await deleteButton.click();

    // Wait for the confirmation modal to appear
    const modal = page.getByRole("dialog");
    await expect(modal).toBeVisible({ timeout: 3_000 });

    // Click the Delete button in the modal to confirm
    const confirmButton = modal.locator("button", { hasText: /delete/i });
    await expect(confirmButton).toBeVisible({ timeout: 2_000 });
    await confirmButton.click();

    // Wait for modal to close and KB to be removed from the list
    await expect(modal).not.toBeVisible({ timeout: 5_000 });
    await expect(kbRow).not.toBeVisible({ timeout: 10_000 });
    console.log(`Knowledge base "${kbName}" successfully deleted.`);
  });
});

// Assistant-related tests do not depend on the KB flow above,
// so they live in their own describe block and will still run
// even if the KB tests fail.
test.describe("Creator flow (assistants + chat)", () => {
  const assistantName = `pw_asst_${Date.now()}`;

  test("Create assistant (smoke)", async ({ page }) => {
    await page.goto("assistants?view=create");

    await page.getByRole("button", { name: "Create Assistant" }).click();

    const form = page.locator("#assistant-form-main");
    await expect(form).toBeVisible({ timeout: 30_000 });

    // Fill only required fields to avoid scroll loop issues with optional RAG/KB configuration
    await page.fill("#assistant-name", assistantName);
    await page.fill("#assistant-description", "Playwright CI assistant");
    await page.fill("#system-prompt", "You are a helpful assistant.");

    // Wait for the create_assistant API response
    const createRequest = page.waitForResponse((response) => {
      if (response.request().method() !== "POST") return false;
      try {
        const url = new URL(response.url());
        return (
          url.pathname.endsWith("/assistant/create_assistant") &&
          response.status() >= 200 &&
          response.status() < 300
        );
      } catch {
        return false;
      }
    });

    // Wait for Save button to be enabled (system capabilities loaded)
    const saveButton = page.locator(
      'button[type="submit"][form="assistant-form-main"]',
    );
    await expect(saveButton).toBeEnabled({ timeout: 60_000 });

    // Submit the form and wait for API response
    await Promise.all([createRequest, form.evaluate((f) => f.requestSubmit())]);

    // The app navigates back to the assistants list after creation
    await page.waitForURL(/\/assistants(\?.*)?$/, { timeout: 30_000 });

    // Search for the newly created assistant to confirm it exists
    const searchBox = page.locator('input[placeholder*="Search" i]');
    if (await searchBox.count()) {
      await searchBox.fill(assistantName);
      await page.waitForTimeout(500); // Brief wait for search filter to apply
    }

    await expect(page.getByText(assistantName).first()).toBeVisible({
      timeout: 30_000,
    });
  });

  test("Delete assistant", async ({ page }) => {
    await page.goto("assistants");
    await page.waitForLoadState("networkidle");

    // Search for the assistant to ensure it's visible
    const searchBox = page.locator('input[placeholder*="Search" i]');
    if (await searchBox.count()) {
      await searchBox.fill(assistantName);
      await page.waitForTimeout(500);
    }

    // Find and click the delete button for the assistant
    // The delete button should be in the actions column for the assistant row
    const assistantRow = page.locator(`text=${assistantName}`).first();
    await expect(assistantRow).toBeVisible({ timeout: 10_000 });

    // Click the delete button (trash icon)
    const deleteButton = page
      .locator(`tr:has-text("${assistantName}")`)
      .getByRole("button", { name: /delete/i })
      .first();
    await expect(deleteButton).toBeVisible({ timeout: 5_000 });
    await deleteButton.click();

    // Wait for the custom delete confirmation modal to appear
    const modal = page.getByRole("dialog");
    await expect(modal).toBeVisible({ timeout: 5_000 });
    await expect(modal.getByText(/delete assistant/i)).toBeVisible();

    // Click the "Delete" button in the modal
    const confirmDeleteButton = modal.getByRole("button", {
      name: /^delete$/i,
    });
    await expect(confirmDeleteButton).toBeVisible({ timeout: 5_000 });
    await confirmDeleteButton.click();

    // Wait for the modal to close and assistant to be removed from the list
    await expect(modal).not.toBeVisible({ timeout: 10_000 });
    await expect(assistantRow).not.toBeVisible({ timeout: 10_000 });
    console.log(`Assistant "${assistantName}" successfully deleted.`);
  });

  test("Assistant chat responds with expected answer", async ({
    page,
  }, testInfo) => {
    // Read assistant id from environment (must be set in tests/.env)
    const ASSISTANT_ID = process.env.ASSISTANT_ID || "";
    if (!ASSISTANT_ID) {
      testInfo.skip(
        true,
        "ASSISTANT_ID not set in tests/.env - skipping chat test",
      );
      return;
    }
    const targetUrl = `assistants?view=detail&id=${ASSISTANT_ID}`;

    await page.goto(targetUrl);
    await page.waitForLoadState("networkidle");

    // Check if the assistant exists by looking for the Chat button
    // If not found, the assistant might not exist - skip the test
    const chatTab = page.getByRole("button", { name: /Chat with/i });
    const chatTabExists = await chatTab.isVisible().catch(() => false);

    if (!chatTabExists) {
      // Also try with getByText as fallback
      const chatTabAlt = page.getByText(/Chat with/i).first();
      const chatTabAltExists = await chatTabAlt.isVisible().catch(() => false);

      if (!chatTabAltExists) {
        testInfo.skip(
          true,
          `Assistant ID ${ASSISTANT_ID} not found or doesn't have chat enabled - skipping`,
        );
        return;
      }
      await chatTabAlt.click();
    } else {
      await chatTab.click();
    }

    // Wait for chat input
    const input = page.getByPlaceholder(/Type your message/i);
    await expect(input).toBeVisible({ timeout: 10_000 });

    // Type the question and send
    await input.fill("Cuántas becas se convocan?");
    const send = page.getByRole("button", { name: /^Send$/ });
    await expect(send).toBeVisible({ timeout: 5_000 });
    await send.click();

    // Wait for answer to appear (short wait then longer timeout check)
    await page.waitForTimeout(5_000);
    await expect(page.getByText(/190/)).toBeVisible({ timeout: 60_000 });
  });
});
