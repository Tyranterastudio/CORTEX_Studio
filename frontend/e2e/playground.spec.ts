import { expect, test, type Page } from "@playwright/test";
import { createHarness, expectAccessible, openModule, signUp, writePrompt } from "./helpers";

async function localHarness(page: Page) {
  await signUp(page);
  await createHarness(page, "Local helper");
  await openModule(page, "Instructions");
  await writePrompt(page, "Be brief.");
  await openModule(page, "Models and routing");
  await page.getByRole("button", { name: "Add model" }).click();
  await page.getByLabel("Provider").selectOption("ollama");
  await page.getByRole("button", { name: "llama3.2:latest" }).click();
  await expect(page.getByText("is installed: 3.2B parameters")).toBeVisible();
}

const save = async (page: Page, revision: number) => {
  await page.getByRole("button", { name: `Save revision ${revision}` }).click();
  await expect(page.getByText(`Saved revision ${revision}`)).toBeVisible();
};
const openPlayground = (page: Page) => page.getByRole("navigation", { name: "Harness", exact: true }).getByRole("link", { name: "Playground" }).click();
const message = (page: Page) => page.getByRole("textbox", { name: "User message" });
const conversation = (page: Page) => page.getByRole("log", { name: "Conversation" });
const steps = (page: Page) => page.getByRole("complementary", { name: "Run details" });
const recentRuns = (page: Page) => page.getByRole("complementary", { name: "Values and recent runs" }).locator("summary");

test("run a harness on an installed local model and hold a conversation", async ({ page }) => {
  await localHarness(page);
  await openPlayground(page);
  await expect(page.getByRole("heading", { name: "Not ready to run" })).toBeVisible();
  await save(page, 2);

  await message(page).fill("Hello");
  await message(page).press("Enter");
  await expect(conversation(page)).toContainText("Turn 1. You said: Hello");
  await expect(conversation(page).getByText("Accepted", { exact: true })).toBeVisible();
  await expect(steps(page)).toContainText("Model called");
  await expect(steps(page)).toContainText("42 tokens");
  await expectAccessible(page);

  await message(page).fill("And again");
  await page.getByRole("button", { name: "Run", exact: true }).click();
  await expect(conversation(page)).toContainText("Turn 2. You said: And again");
  await expect(recentRuns(page).filter({ hasText: "Completed" })).toHaveCount(2);

  // The conversation is still there after a change in the Builder.
  await page.getByRole("link", { name: "Builder" }).click();
  await openPlayground(page);
  await expect(conversation(page)).toContainText("Turn 2.");
});

test("a policy removes text before it is shown, and the run says so", async ({ page }) => {
  await localHarness(page);
  await openModule(page, "Guardrails");
  await page.getByRole("button", { name: "Add policy" }).click();
  await expect(page.getByText("cannot run yet. Turn it off")).toBeVisible();
  await page.getByLabel("Looks for").selectOption("personal_information");
  await page.getByLabel("In", { exact: true }).selectOption("output");
  await page.getByLabel("Then", { exact: true }).selectOption("redact");
  await expect(page.getByText("cannot run yet. Turn it off")).toHaveCount(0);
  await save(page, 2);
  await openPlayground(page);
  await message(page).fill("Write to ada@example.com");
  await message(page).press("Enter");
  await expect(conversation(page)).toContainText("You said: Write to [email address removed]");
  await expect(steps(page)).toContainText("removed text");
  await expect(steps(page)).toContainText("Found 1 email address in the response.");
  await expectAccessible(page);
});

test("stop a run that would not end, and see it recorded", async ({ page }) => {
  await localHarness(page);
  await save(page, 2);
  await openPlayground(page);
  await message(page).fill("Talk forever");
  await message(page).press("Enter");
  await expect(conversation(page)).toContainText("Not accepted yet");
  await page.getByRole("button", { name: "Stop" }).click();
  await expect(conversation(page)).toContainText("You stopped this run.");
  await expect(recentRuns(page).filter({ hasText: "Stopped" })).toBeVisible();
});

test("a model that is not installed is named, and running it explains the failure", async ({ page }) => {
  await localHarness(page);
  await page.getByLabel("Model ID").fill("qwen3");
  await expect(page.getByText("ollama pull qwen3")).toBeVisible();
  await save(page, 2);
  await openPlayground(page);
  await message(page).fill("Hello");
  await message(page).press("Enter");
  await expect(conversation(page)).toContainText("model 'qwen3' not found");
  await expect(steps(page)).toContainText("Failed");
});

test("a tool is tested alone, then used by a model once a person approves", async ({ page }) => {
  await localHarness(page);
  await openModule(page, "Tools");
  await page.getByRole("button", { name: "Add tool" }).click();
  await page.getByLabel("Name", { exact: true }).first().fill("find_order");
  await page.getByLabel("Description", { exact: true }).fill("Finds an order.");
  await page.getByLabel("Address").fill("http://127.0.0.1:8124/orders/{order_id}");
  await expect(page.getByText("Make “order_id” a required input").first()).toBeVisible();
  await page.getByRole("button", { name: "Add field" }).click();
  await page.getByLabel("Field name").fill("order_id");
  await page.getByLabel("Required").check();
  await expect(page.getByText("Make “order_id” a required input")).toHaveCount(0);
  await page.getByLabel("A person approves").selectOption("always");
  await expectAccessible(page);
  await save(page, 2);

  await openPlayground(page);
  await page.getByLabel("Input, as JSON").fill('{"order_id": "B2"}');
  await page.getByRole("button", { name: "Call it" }).click();
  await expect(page.getByLabel("Tool answer")).toContainText('"order":"B2"');

  await message(page).fill("Where is my order?");
  await message(page).press("Enter");
  await expect(page.getByRole("heading", { name: "Let the model use find_order?" })).toBeVisible();
  await expect(conversation(page)).toContainText('"order_id": "A7"');
  await expectAccessible(page);
  await page.getByRole("button", { name: "Approve" }).click();
  await expect(conversation(page)).toContainText('You said: {"order":"A7","state":"shipped"}');
  await expect(steps(page)).toContainText("find_order answered");

  await message(page).fill("And again?");
  await message(page).press("Enter");
  await page.getByRole("button", { name: "Decline" }).click();
  await expect(conversation(page)).toContainText("A person declined this call.");
  await expect(steps(page)).toContainText("find_order was declined");
});
