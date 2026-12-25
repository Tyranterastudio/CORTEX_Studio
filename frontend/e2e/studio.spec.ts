import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

const PASSWORD = "correct horse battery";

async function signUp(page: Page, name = "Ada"): Promise<string> {
  const email = `${name.toLowerCase()}-${crypto.randomUUID()}@example.com`;
  await page.goto("/sign-up");
  await page.getByLabel("Name").fill(name);
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("heading", { name: "Harnesses" })).toBeVisible();
  return email;
}

async function createHarness(page: Page, name: string) {
  await page.getByRole("button", { name: "New harness" }).first().click();
  await page.getByLabel("Name", { exact: true }).fill(name);
  await page.getByRole("button", { name: "Create harness" }).click();
  await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();
}

const rail = (page: Page) => page.getByRole("navigation", { name: "Harness modules" });
const inspector = (page: Page) => page.getByRole("complementary", { name: "Inspector" });

async function openModule(page: Page, name: string) {
  await rail(page).getByRole("link", { name }).click();
  await expect(page.getByRole("heading", { level: 2, name })).toBeVisible();
}

async function writePrompt(page: Page, text: string) {
  const editor = page.getByRole("textbox", { name: "System instructions" });
  await editor.click();
  await page.keyboard.press("ControlOrMeta+a");
  await page.keyboard.type(text);
}

async function expectAccessible(page: Page) {
  await expect(page.getByRole("status", { name: "Loading" })).toHaveCount(0);
  const { violations } = await new AxeBuilder({ page }).analyze();
  expect(violations.map((v) => `${v.id}: ${v.nodes[0]?.target} ${v.nodes[0]?.failureSummary}`)).toEqual([]);
}

test("create, configure, save, reload, compare and restore a harness", async ({ page }) => {
  await signUp(page);
  await createHarness(page, "Customer support");
  await expect(inspector(page)).toContainText("2 errors to fix");

  await openModule(page, "Instructions");
  await writePrompt(page, "You help customers of {{store}}.");
  await expect(page.getByText("{{store}} is used here but is not in the variable list.").first()).toBeVisible();
  await page.getByRole("button", { name: "Add variable" }).click();
  await page.getByLabel("Name", { exact: true }).fill("store");

  await openModule(page, "Models and routing");
  await page.getByRole("button", { name: "Add model" }).click();
  await page.getByLabel("Model ID").fill("claude-opus-5-6");
  await expect(inspector(page)).toContainText("Configuration is complete");

  await page.getByLabel("Describe this change (optional)").fill("First working setup");
  await page.getByRole("button", { name: "Save revision 2" }).click();
  await expect(page.getByText("Saved revision 2")).toBeVisible();

  await page.reload();
  await expect(page.getByLabel("Model ID")).toHaveValue("claude-opus-5-6");
  await expect(page.getByText("Unsaved changes")).toBeHidden();

  await page.getByRole("link", { name: "Revisions" }).click();
  const comparison = page.getByRole("region", { name: "Comparison" });
  await expect(comparison).toContainText("instructions.system");
  await expect(comparison).toContainText("claude-opus-5-6");
  await page.getByRole("button", { name: /Revision 1\b/ }).click();
  await page.getByRole("button", { name: "Restore revision 1" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Restore" }).click();
  await expect(page.getByText("Restored as revision 3")).toBeVisible();
});

test("only parameters the model accepts are offered, and a refused one can be cleared", async ({ page }) => {
  await signUp(page);
  await createHarness(page, "Registry");
  await openModule(page, "Models and routing");
  await page.getByRole("button", { name: "Add model" }).click();
  await page.getByLabel("Provider").selectOption("self_hosted");
  await page.getByLabel("Model ID").fill("claude-opus-5-6");
  await page.getByText(/^Parameters/).click();
  await page.getByLabel("Temperature").fill("0.4");
  await expect(page.getByText("Not in the model registry", { exact: false }).first()).toBeVisible();

  await page.getByLabel("Provider").selectOption("anthropic");
  await expect(page.getByText("holds 1M tokens and returns up to 128K")).toBeVisible();
  await expect(page.getByText("does not accept this parameter").first()).toBeVisible();
  await expect(page.getByLabel("Top-p")).toHaveCount(0);
  await page.getByLabel("Temperature").fill("");
  await expect(page.getByLabel("Temperature")).toHaveCount(0);
  await expect(inspector(page)).toContainText("1M tokens");
});

test("the preview renders test values and never sensitive ones", async ({ page }) => {
  await signUp(page);
  await createHarness(page, "Preview");
  await openModule(page, "Instructions");
  await writePrompt(page, "You work for {{store}}.");
  await page.getByRole("button", { name: "Add variable" }).click();
  await page.getByLabel("Name", { exact: true }).fill("store");
  await page.getByRole("button", { name: "Preview prompt" }).click();
  const dialog = page.getByRole("dialog", { name: "Prompt preview" });
  await expect(dialog.getByText("No value yet").first()).toBeVisible();
  await dialog.getByLabel("store").fill("Acme");
  await dialog.getByLabel("User message").first().fill("Where is my order?");
  await expect(dialog.getByRole("region", { name: "Rendered prompt" })).toContainText("You work for Acme.");
  await expect(dialog.getByRole("region", { name: "Rendered prompt" })).toContainText("Where is my order?");
  await expectAccessible(page);
  await page.getByRole("button", { name: "Close" }).click();
  await page.getByLabel("Sensitive").check();
  await page.getByRole("button", { name: "Preview prompt" }).click();
  await expect(dialog.getByRole("region", { name: "Rendered prompt" })).toContainText("You work for [redacted].");
  await expect(dialog.getByLabel("store")).toHaveCount(0);
});

test("a conditional instruction applies only when its variable matches", async ({ page }) => {
  await signUp(page);
  await createHarness(page, "Conditions");
  await openModule(page, "Instructions");
  await writePrompt(page, "You help customers.");
  await page.getByRole("button", { name: "Add variable" }).click();
  await page.getByLabel("Name", { exact: true }).fill("tier");
  await page.getByRole("button", { name: "Add conditional instruction" }).click();
  await page.getByLabel("Value", { exact: true }).fill("gold");
  await page.getByRole("textbox", { name: "Then add" }).click();
  await page.keyboard.type("Offer a call back.");
  await expectAccessible(page);

  await page.getByRole("button", { name: "Preview prompt" }).click();
  const rendered = page.getByRole("region", { name: "Rendered prompt" });
  await expect(rendered).toContainText("instruction_1 does not apply");
  await expect(rendered).not.toContainText("Offer a call back.");
  await page.getByRole("dialog").getByLabel("tier").fill("gold");
  await expect(rendered).toContainText("Offer a call back.");
  await expectAccessible(page);
});

test("a schema can be built as fields, and the JSON view shows the same schema", async ({ page }) => {
  await signUp(page);
  await createHarness(page, "Schema");
  await openModule(page, "Output contract");
  await page.getByLabel("Response format").selectOption("json");
  await page.getByRole("button", { name: "Add field" }).click();
  const names = page.getByLabel("Field name");
  await names.last().fill("answer");
  await expect(page.getByText("Another field has this name.")).toBeVisible();
  await names.last().fill("items");
  await page.getByLabel("Type of items").selectOption("array");
  await page.getByLabel("Type of each item in items").selectOption("object");
  await page.getByRole("button", { name: "Add field" }).first().click();
  await page.getByLabel("Type of field_1").selectOption("integer");
  await page.getByLabel("Least field_1").pressSequentially("10");
  await expect(page.getByLabel("Least field_1")).toHaveValue("10");
  await expectAccessible(page);

  await page.getByRole("button", { name: "JSON", exact: true }).click();
  await expect(page.getByRole("textbox", { name: "Response schema" })).toContainText('"minimum": 10');
  await page.getByRole("button", { name: "Save revision 2" }).click();
  await expect(page.getByText("Saved revision 2")).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("Least field_1")).toHaveValue("10");
});

test("a guardrail asks for the settings its kind needs", async ({ page }) => {
  await signUp(page);
  await createHarness(page, "Policies");
  await openModule(page, "Guardrails");
  await page.getByRole("button", { name: "Add policy" }).click();
  await expect(page.getByLabel("Then", { exact: true }).getByRole("option", { name: "Redact it" })).toHaveCount(0);
  await page.getByLabel("Looks for").selectOption("prohibited_content");
  await expect(page.getByText("List the words or phrases to look for.").first()).toBeVisible();
  await page.getByLabel("Words or phrases").fill("project falcon\nmerger");
  await expect(page.getByText("List the words or phrases to look for.")).toHaveCount(0);
  await page.getByLabel("Then", { exact: true }).selectOption("redact");
  await expectAccessible(page);
  await page.getByLabel("Looks for").selectOption("personal_information");
  await page.getByLabel("Email addresses").check();
  await expectAccessible(page);
  await page.getByRole("button", { name: "Save revision 2" }).click();
  await expect(page.getByText("Saved revision 2")).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("Email addresses")).toBeChecked();
});

test("the context preview shows what is dropped to fit", async ({ page }) => {
  await signUp(page);
  await createHarness(page, "Context");
  await openModule(page, "Context");
  await page.getByLabel("Token cap").nth(1).fill("6");
  await page.getByRole("button", { name: "Preview context" }).click();
  const dialog = page.getByRole("dialog", { name: "Context preview" });
  await dialog.getByLabel("User input").fill("Where is my order?");
  await dialog.getByLabel("Conversation history").fill("An old question\n\nLatest reply");
  const assembled = dialog.getByRole("region", { name: "Assembled context" });
  await expect(assembled.locator("del")).toHaveText("An old question");
  await expect(assembled).toContainText("Cut to fit");
  await expect(assembled).toContainText("Where is my order?");
  await expectAccessible(page);
});

test("two people editing cannot silently overwrite each other", async ({ page, context }) => {
  await signUp(page);
  await createHarness(page, "Shared");
  await openModule(page, "Execution limits");
  const other = await context.newPage();
  await other.goto(page.url());

  await page.getByLabel("Model steps").fill("5");
  await page.getByRole("button", { name: "Save revision 2" }).click();
  await expect(page.getByText("Saved revision 2")).toBeVisible();

  await other.getByLabel("Tool calls").fill("3");
  await other.getByRole("button", { name: "Save revision 2" }).click();
  await expect(other.getByText("Revision 2 was saved while you were editing.")).toBeVisible();
  await other.getByRole("button", { name: "Load revision 2" }).click();
  await expect(other.getByLabel("Model steps")).toHaveValue("5");
  await expect(other.getByLabel("Tool calls")).toHaveValue("16");
});

test("unsaved work is guarded, and unparsed JSON cannot be saved", async ({ page }) => {
  await signUp(page);
  await createHarness(page, "Guarded");
  await openModule(page, "Output contract");
  await page.getByLabel("Response format").selectOption("json");
  await page.getByRole("button", { name: "JSON", exact: true }).click();
  const schema = page.getByRole("textbox", { name: "Response schema" });
  await schema.click();
  await page.keyboard.press("ControlOrMeta+End");
  await page.keyboard.type("oops");
  await expect(page.getByText(/Not valid JSON yet/)).toBeVisible();
  await expect(page.getByRole("button", { name: "Fields" })).toBeDisabled();
  await expect(page.getByRole("button", { name: "Save revision 2" })).toBeDisabled();

  await page.getByRole("link", { name: "Harnesses" }).click();
  await expect(page.getByRole("dialog", { name: "Leave without saving?" })).toBeVisible();
  await page.getByRole("button", { name: "Cancel" }).click();
  await page.getByRole("button", { name: "Discard" }).click();
  await page.getByRole("button", { name: "Discard changes" }).click();
  await expect(page.getByLabel("Response format")).toHaveValue("text");
});

test("discarding also drops JSON text that never parsed", async ({ page }) => {
  await signUp(page);
  await createHarness(page, "Broken text");
  await openModule(page, "Tools");
  await page.getByRole("button", { name: "Add tool" }).click();
  await page.getByLabel("Description").fill("Finds an order");
  await page.getByRole("button", { name: "Save revision 2" }).click();
  await expect(page.getByText("Saved revision 2")).toBeVisible();

  await page.getByRole("button", { name: "JSON", exact: true }).click();
  const schema = page.getByRole("textbox", { name: "Input schema" });
  await schema.click();
  await page.keyboard.press("ControlOrMeta+End");
  await page.keyboard.type("oops");
  await rail(page).getByRole("link", { name: "Guardrails" }).click();
  await expect(page.getByRole("dialog")).toContainText("does not parse yet");
  await page.getByRole("button", { name: "Cancel" }).click();
  await page.getByRole("button", { name: "Discard" }).click();
  await page.getByRole("button", { name: "Discard changes" }).click();
  await page.getByRole("button", { name: "JSON", exact: true }).click();
  await expect(schema).not.toContainText("oops");
  await expect(page.getByText("Unsaved changes")).toBeHidden();
});

test("a module edited as JSON is checked by the server first", async ({ page }) => {
  await signUp(page);
  await createHarness(page, "Source");
  await openModule(page, "Reliability");
  await page.getByRole("button", { name: "Edit as JSON" }).click();
  const source = page.getByRole("textbox", { name: "Module JSON" });
  await source.click();
  await page.keyboard.press("ControlOrMeta+a");
  await page.keyboard.insertText('{"max_attempts": 99}');
  await page.getByRole("button", { name: "Apply to draft" }).click();
  await expect(page.getByRole("alert")).toContainText("reliability.max_attempts");
  await source.click();
  await page.keyboard.press("ControlOrMeta+a");
  await page.keyboard.insertText('{"max_attempts": 5}');
  await page.getByRole("button", { name: "Apply to draft" }).click();
  await expect(page.getByLabel("Attempts per model")).toHaveValue("5");
  await expect(page.getByLabel("First wait")).toHaveValue("500");
});

test("a viewer can read a harness but not change it", async ({ page, browser }) => {
  await signUp(page, "Owner");
  await createHarness(page, "Read only");
  const url = page.url();
  const viewerContext = await browser.newContext();
  const viewer = await viewerContext.newPage();
  const email = await signUp(viewer, "Viewer");

  await page.getByRole("link", { name: "Settings" }).click();
  await page.getByLabel("Email of the person to add").fill(email);
  await page.getByLabel("Role for the new member").selectOption("viewer");
  await page.getByRole("button", { name: "Add member" }).click();
  await expect(page.getByText("Added Viewer", { exact: true })).toBeVisible();

  await viewer.goto(url);
  await openModule(viewer, "Execution limits");
  await expect(viewer.getByLabel("Model steps")).toBeDisabled();
  await openModule(viewer, "Models and routing");
  await expect(viewer.getByRole("button", { name: "Add model" })).toHaveCount(0);
  await viewerContext.close();
});

test("every screen passes an automated accessibility check", async ({ page }) => {
  test.slow();
  await page.goto("/sign-in");
  await page.emulateMedia({ reducedMotion: "reduce" });
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await expectAccessible(page);
  await signUp(page);
  await expectAccessible(page);
  await createHarness(page, "Accessible");
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
  await expectAccessible(page);
  for (const [module, add] of [
    ["Instructions", "Add variable"],
    ["Context", null],
    ["Models and routing", "Add model"],
    ["Behaviour", null],
    ["Output contract", null],
    ["Tools", "Add tool"],
    ["Guardrails", "Add policy"],
    ["Reliability", null],
    ["Execution limits", null],
    ["Evaluation", null],
    ["Observability", null],
  ] as const) {
    await openModule(page, module);
    if (add) await page.getByRole("button", { name: add }).click();
    await expectAccessible(page);
  }
  await page.getByRole("link", { name: "Revisions" }).click();
  await expect(page.getByRole("heading", { name: "Revision 1" })).toBeVisible();
  await expectAccessible(page);
});
