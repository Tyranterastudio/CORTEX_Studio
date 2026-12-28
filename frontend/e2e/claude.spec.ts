import { expect, test } from "@playwright/test";
import { createHarness, expectAccessible, openModule, saveRevision, signUp, writePrompt } from "./helpers";

test("a harness runs on a Claude model with a stored key and shows what it cost", async ({ page }) => {
  await signUp(page);
  await createHarness(page, "Claude helper");
  const harness = page.url();
  await openModule(page, "Instructions");
  await writePrompt(page, "Be brief.");
  await openModule(page, "Models and routing");
  await page.getByRole("button", { name: "Add model" }).click();
  await page.getByLabel("Provider").selectOption("anthropic");
  await page.getByLabel("Model ID").fill("claude-opus-5-6");
  await expect(page.getByText("Needed to run.")).toBeVisible();
  await saveRevision(page, 2);
  await page.getByRole("link", { name: "Playground" }).first().click();
  await expect(page.getByText("needs an API key").first()).toBeVisible();

  await page.getByRole("link", { name: "Settings" }).click();
  await page.getByRole("button", { name: "Store a key" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByLabel("Server")).toHaveCount(0);
  await dialog.getByLabel("Name").fill("anthropic");
  await dialog.getByLabel("Key", { exact: true }).fill("sk-e2e-claude-key");
  await expectAccessible(page);
  await dialog.getByRole("button", { name: "Store key" }).click();
  await expect(page.getByText("Stored anthropic")).toBeVisible();

  await page.goto(harness);
  await openModule(page, "Models and routing");
  await page.getByLabel("API key").selectOption("anthropic");
  await expectAccessible(page);
  await saveRevision(page, 3);
  await page.getByRole("link", { name: "Playground" }).first().click();
  await page.getByRole("textbox", { name: "User message" }).fill("Hello");
  await page.getByRole("button", { name: "Run", exact: true }).click();
  await expect(page.getByText("Claude read: Hello")).toBeVisible();
  // 1,000 tokens in at $4 and 200 out at $20 per million.
  await expect(page.getByRole("complementary", { name: "Run details" })).toContainText("About $0.0080");
  await expect(page.locator("body")).not.toContainText("sk-e2e");
  await expectAccessible(page);

  await page.getByRole("link", { name: "Traces" }).first().click();
  await page.getByRole("link", { name: "Usage" }).click();
  await expect(page.getByRole("row", { name: "Estimated cost About $0.0080" })).toBeVisible();
  await expectAccessible(page);

  await page.goto(harness);
  await openModule(page, "Models and routing");
  await page.getByLabel("Cache the start of the prompt").check();
  await expectAccessible(page);
  await saveRevision(page, 4);
  await page.getByRole("link", { name: "Playground" }).first().click();
  await page.getByRole("textbox", { name: "User message" }).fill("Again");
  await page.getByRole("button", { name: "Run", exact: true }).click();
  await expect(page.getByText("Claude read: Again")).toBeVisible();
  const details = page.getByRole("complementary", { name: "Run details" });
  await expect(details).toContainText("From cache600 tokens");
  // 400 in at $4, 600 from the cache at $0.20 and 200 out at $20 per million.
  await expect(details).toContainText("About $0.0057");
});
