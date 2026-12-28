import { expect, test, type Page } from "@playwright/test";
import { expectAccessible, localHarness, saveRevision } from "./helpers";

const tab = (page: Page, name: string) => page.getByRole("navigation", { name: "Harness", exact: true }).getByRole("link", { name }).click();
const message = (page: Page) => page.getByRole("textbox", { name: "User message" });
const dialog = (page: Page) => page.getByRole("dialog", { name: "Compare" });
const results = (page: Page) => page.getByRole("table", { name: /^Results/ });
const cells = (page: Page, row: string) => results(page).getByRole("row").filter({ has: page.getByRole("rowheader", { name: row, exact: true }) }).getByRole("cell");
const shot = async (page: Page, name: string) => {
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/${name}.png`, fullPage: true });
};

const local = (id: string, model = "llama3.2") => ({ id, provider: "ollama", model });

/** Saves a revision with these settings, as the Builder would, and opens the Playground. */
async function save(page: Page, changes: object) {
  const [, workspace, harness] = /\/w\/([^/]+)\/h\/([^/]+)/.exec(page.url()) ?? [];
  const status = await page.evaluate(
    async ([url, changed]) => {
      const now = await (await fetch(url)).json();
      const body = JSON.stringify({ base_revision: now.head_revision, config: { ...now.config, ...changed }, message: "" });
      return (await fetch(`${url}/config`, { method: "PUT", headers: { "content-type": "application/json" }, body })).status;
    },
    [`/v1/workspaces/${workspace}/harnesses/${harness}`, changes] as const,
  );
  expect(status).toBe(200);
  await page.goto(`/w/${workspace}/h/${harness}/playground`);
}

async function openCompare(page: Page, text: string) {
  await message(page).fill(text);
  await page.getByRole("button", { name: "Compare", exact: true }).click();
}

test("compare models on one message, then revisions", async ({ page }) => {
  await localHarness(page);
  await saveRevision(page, 2);
  await page.evaluate(async (workspace) => {
    const url = `/v1/workspaces/${workspace}/credentials`;
    const { model_origins } = await (await fetch(url)).json();
    const body = JSON.stringify({ name: "claude", origin: model_origins.anthropic, secret: "sk-e2e-claude-key" });
    await fetch(url, { method: "POST", headers: { "content-type": "application/json" }, body });
  }, page.url().split("/w/")[1]?.split("/")[0]);
  await save(page, { models: { strategy: "ordered_fallback", bindings: [local("primary"), { id: "claude", provider: "anthropic", model: "claude-opus-5-6", credential: "claude" }, local("absent", "qwen3")], rules: [] } });

  await message(page).fill("Before");
  await message(page).press("Enter");
  await expect(page.getByRole("log")).toContainText("Turn 1. You said: Before");
  await expect(page.getByRole("button", { name: "Run", exact: true })).toBeVisible();
  await openCompare(page, "Tea please");
  await expect(dialog(page)).toContainText("and 2 earlier messages");
  await dialog(page).getByLabel("qwen3").check();
  await expectAccessible(page);
  await shot(page, "compare-dialog");
  await dialog(page).getByRole("button", { name: "Compare 3 models" }).click();

  // Each got the same conversation. The one that failed did not fall back to another.
  await expect(cells(page, "Response").nth(0)).toContainText("Turn 2. You said: Tea please");
  await expect(cells(page, "Response").nth(1)).toContainText("Claude read: Tea please");
  await expect(cells(page, "Response").nth(2)).toContainText("model 'qwen3' not found");
  await expect(page.getByText("All ran revision 3.")).toBeVisible();
  await expect(cells(page, "Input").nth(0)).toHaveText(/42 tokens$/);
  await expect(cells(page, "Estimated cost").nth(0)).toContainText("Free, on your machine Cheapest");
  await expect(cells(page, "Estimated cost").nth(1)).toHaveText(/About \$0\.0080 $/);
  await expect(results(page).getByText("Cheapest")).toHaveCount(1);
  await expect(cells(page, "Model calls").nth(2)).toHaveText(/1$/);
  await expect(cells(page, "Errors").nth(0)).toHaveText(/None$/);
  await expect(cells(page, "Matches the schema")).toHaveCount(0);
  await cells(page, "Trace").nth(1).getByText("Steps").click();
  await expect(cells(page, "Trace").nth(1)).toContainText("picked by the person who started the run");
  await expectAccessible(page);
  await shot(page, "compare-wide");
  await page.setViewportSize({ width: 390, height: 844 });
  await expectAccessible(page);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await shot(page, "compare-phone");
  await page.setViewportSize({ width: 1440, height: 900 });

  // It is still there after a look at a trace.
  await cells(page, "Trace").nth(1).getByRole("link", { name: "Open trace" }).click();
  await expect(page.getByRole("list", { name: "Spans" })).toContainText("claude-opus-5-6: picked by the person");
  await tab(page, "Playground");
  await expect(cells(page, "Response").nth(1)).toContainText("Claude read: Tea please");
  await page.getByRole("button", { name: "Back to conversation" }).click();
  await expect(page.getByRole("log")).toContainText("Turn 1. You said: Before");
  await expect(page.getByRole("log")).not.toContainText("Tea please");
  await expect(page.getByRole("button", { name: "Show the last comparison" })).toBeVisible();

  const schema = { type: "object", properties: { answer: { type: "string" } }, required: ["answer"] };
  await save(page, { models: { strategy: "fixed", bindings: [local("primary")], rules: [] }, output: { format: "json", json_schema: schema } });
  await openCompare(page, "Tea please");
  await expect(dialog(page).getByLabel("Revision 4")).toBeChecked();
  await expect(dialog(page).getByLabel("Revision 1")).toBeDisabled();
  await expect(dialog(page).getByRole("button", { name: "Compare 2 revisions" })).toBeEnabled();
  await expectAccessible(page);
  await shot(page, "compare-dialog-revisions");
  await dialog(page).getByRole("button", { name: "Compare 2 revisions" }).click();
  await expect(cells(page, "Matches the schema").nth(0)).toHaveText(/Yes$/);
  await expect(cells(page, "Matches the schema").nth(1)).toHaveText(/Free text, not checked$/);
  await expect(cells(page, "Model").nth(1)).toHaveText(/llama3.2$/);
  await expectAccessible(page);
  await shot(page, "compare-revisions");
});

test("a comparison warns about tools that change data, and each run asks for itself", async ({ page }) => {
  await localHarness(page);
  await saveRevision(page, 2);
  const refund = { name: "refund_order", description: "Refunds an order.", handler: { kind: "http", method: "POST", url: "https://tools.example.com/refunds" }, effect: "consequential", approval: "always" };
  await save(page, { models: { strategy: "fixed", bindings: [local("first"), local("second")], rules: [] }, tools: { items: [refund] } });
  await openCompare(page, "Refund it");
  await expect(dialog(page)).toContainText("refund_order changes data. Every run makes its own calls, so the same change could happen 2 times.");
  await expectAccessible(page);
  await dialog(page).getByRole("button", { name: "Compare 2 models" }).click();

  const asks = (id: string) => page.getByRole("region", { name: `Approve refund_order, llama3.2, ${id}` });
  await expect(asks("first")).toBeVisible();
  await expect(asks("second")).toContainText('"order_id": "A7"');
  await expectAccessible(page);
  await shot(page, "compare-approval");
  // An answer to one run leaves the other waiting.
  await asks("first").getByRole("button", { name: "Decline" }).click();
  await expect(cells(page, "Response").nth(0)).toContainText("No one approved this call.");
  await expect(cells(page, "Response").nth(1)).toContainText("Waiting for you");
  await asks("second").getByRole("button", { name: "Decline" }).click();
  await expect(cells(page, "Tool calls").nth(1)).toContainText("refund_order was declined");
  await expect(cells(page, "Total time").nth(1)).toContainText("waiting for a person");
  await expect(results(page).getByText("Fastest")).toHaveCount(0);
});

test("a run over the workspace's limit says so on its own, and one stop ends the rest", async ({ page }) => {
  await localHarness(page);
  await saveRevision(page, 2);
  await save(page, { models: { strategy: "fixed", bindings: ["a", "b", "c", "d", "e"].map((id) => local(id)), rules: [] } });
  const other = await page.context().newPage();
  await other.goto(page.url());
  await message(other).fill("Talk forever");
  await message(other).press("Enter");
  await expect(other.getByRole("log")).toContainText("Not accepted yet");

  await openCompare(page, "Go on forever");
  for (const id of ["c", "d"]) await dialog(page).getByRole("checkbox").nth("abcde".indexOf(id)).check();
  await expect(dialog(page).getByRole("checkbox").nth(4)).toBeDisabled();
  await dialog(page).getByRole("button", { name: "Compare 4 models" }).click();
  await expect(results(page).getByText("Not accepted yet")).toHaveCount(3);
  await expect(cells(page, "Errors").filter({ hasText: "This workspace already has 4 runs going. Wait for one." })).toHaveCount(1);
  await expectAccessible(page);
  await shot(page, "compare-limit");

  await other.getByRole("button", { name: "Stop" }).click();
  await expect(async () => {
    await results(page).getByRole("button", { name: "Try again" }).click();
    await expect(results(page).getByText("Not accepted yet")).toHaveCount(4, { timeout: 1_000 });
  }).toPass();
  await page.getByRole("button", { name: "Stop all" }).click();
  await expect(cells(page, "Errors").filter({ hasText: "You stopped this run." })).toHaveCount(4);
  await expect(results(page).getByText("Not measured").first()).toBeVisible();
  await expect(page.getByRole("button", { name: "Back to conversation" })).toBeVisible();
});
