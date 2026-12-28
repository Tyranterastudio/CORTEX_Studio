import { expect, test, type Page } from "@playwright/test";
import { createHarness, expectAccessible, openModule, saveRevision, signUp, writePrompt } from "./helpers";

async function send(page: Page, message: string) {
  await page.getByRole("link", { name: "Playground" }).first().click();
  await page.getByRole("textbox", { name: "User message" }).fill(message);
  await page.getByRole("button", { name: "Run", exact: true }).click();
}

test("a harness runs on an OpenAI model, then on a server of its own", async ({ page }) => {
  await signUp(page);
  await page.getByRole("link", { name: "Settings" }).click();
  await page.getByRole("button", { name: "Store a key" }).click();
  const dialog = page.getByRole("dialog");
  const purpose = dialog.getByLabel("What it is for");
  await purpose.selectOption("azure");
  await expect(dialog.getByLabel("Server")).toHaveAttribute("placeholder", /openai\.azure\.com/);
  await expect(dialog.getByLabel("How it is sent")).toHaveCount(0);
  await expectAccessible(page);
  await purpose.selectOption("openai");
  await expect(dialog.getByLabel("Server")).toHaveCount(0);
  await dialog.getByLabel("Name").fill("openai");
  await dialog.getByLabel("Key", { exact: true }).fill("sk-e2e-openai-key");
  await dialog.getByRole("button", { name: "Store key" }).click();
  await expect(page.getByText("Stored openai")).toBeVisible();
  await page.goto("/");

  await createHarness(page, "Many servers");
  const harness = page.url();
  await openModule(page, "Instructions");
  await writePrompt(page, "Be brief.");
  await openModule(page, "Models and routing");
  await page.getByRole("button", { name: "Add model" }).click();
  await page.getByLabel("Provider").selectOption("openai");
  await page.getByLabel("Model ID").fill("some-model");
  await page.getByLabel("API key").selectOption("openai");
  await expect(page.getByLabel("Address")).toHaveCount(0);
  await page.getByText(/^Parameters/).click();
  await expect(page.getByLabel("Temperature")).toBeVisible();
  await expect(page.getByLabel("Seed")).toHaveCount(0);
  await expectAccessible(page);
  await saveRevision(page, 2);
  await send(page, "Hello");
  await expect(page.getByText("OpenAI read: Hello")).toBeVisible();
  await expect(page.getByRole("complementary", { name: "Run details" })).toContainText("Not known");

  await page.goto(harness);
  await openModule(page, "Models and routing");
  await page.getByLabel("Model ID").fill("gpt-6.2-sol");
  await expect(page.getByRole("row", { name: "Now $2.00 $0.10 $2.50 $10.00" })).toBeVisible();
  await page.getByText(/^Parameters/).click();
  await expect(page.getByLabel("Temperature")).toHaveCount(0);
  await expect(page.getByLabel("Reasoning effort")).toBeVisible();
  await expectAccessible(page);
  await saveRevision(page, 3);
  await send(page, "Hello again");
  await expect(page.getByText("OpenAI read: Hello again")).toBeVisible();
  await expect(page.getByRole("complementary", { name: "Run details" })).toContainText("About $");

  await page.goto(harness);
  await openModule(page, "Models and routing");
  await page.getByLabel("Provider").selectOption("self_hosted");
  await page.getByLabel("Address").fill("127.0.0.1/v1");
  await expect(page.getByText("Write a full address that starts with https:// or http://.").first()).toBeVisible();
  await page.getByLabel("Address").fill("http://127.0.0.1:8124/v1");
  await expectAccessible(page);
  await saveRevision(page, 4);
  await send(page, "Hi there");
  await expect(page.getByText("Own server read: Hi there")).toBeVisible();
  await expect(page.locator("body")).not.toContainText("sk-e2e");
});
