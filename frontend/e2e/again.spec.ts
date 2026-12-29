import { expect, test, type Page } from "@playwright/test";
import { expectAccessible, localHarness, openModule, saveRevision } from "./helpers";

const tab = (page: Page, name: string) => page.getByRole("navigation", { name: "Harness", exact: true }).getByRole("link", { name }).click();
const shot = async (page: Page, name: string) => {
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/${name}.png`, fullPage: true });
};
/** Checks the page on a small screen too. */
async function onPhone(page: Page, name: string) {
  await page.setViewportSize({ width: 390, height: 844 });
  await expectAccessible(page);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await shot(page, `${name}-phone`);
  await page.setViewportSize({ width: 1440, height: 900 });
}

async function send(page: Page, text: string) {
  await tab(page, "Playground");
  await page.getByRole("textbox", { name: "User message" }).fill(text);
  await page.getByRole("textbox", { name: "User message" }).press("Enter");
  await expect(page.getByRole("log")).toContainText("Accepted");
}

async function openLatestTrace(page: Page) {
  await tab(page, "Traces");
  await page.getByRole("region", { name: "Runs" }).getByRole("link", { name: /^Completed/ }).first().click();
  await expect(page.getByRole("list", { name: "Spans" })).toBeVisible();
}

test("run a stored run again on its own revision, with what was removed entered anew", async ({ page }) => {
  test.slow();
  await localHarness(page);
  await openModule(page, "Observability");
  await page.getByLabel("Store prompts and responses").check();
  await openModule(page, "Guardrails");
  await page.getByRole("button", { name: "Add policy" }).click();
  await page.getByLabel("Looks for").selectOption("personal_information");
  await page.getByLabel("In", { exact: true }).selectOption("input");
  await page.getByLabel("Then", { exact: true }).selectOption("redact");
  await saveRevision(page, 2);
  await send(page, "Write to ada@example.com");
  // The latest revision answers in JSON. The recorded one does not.
  await tab(page, "Builder");
  await openModule(page, "Output contract");
  await page.getByLabel("Response format").selectOption("json");
  await saveRevision(page, 3);

  await openLatestTrace(page);
  await expectAccessible(page);
  await shot(page, "again-trace");
  await onPhone(page, "again-trace");
  await page.getByRole("link", { name: "Run again" }).click();
  await expect(page.getByRole("heading", { name: "Run revision 2 again" })).toBeVisible();
  expect(page.url()).toMatch(/\/playground\?again=[0-9a-f-]{36}$/);
  await page.reload();
  await expect(page.getByLabel("What was stored of User message")).toHaveText("Write to [email address removed]");
  const again = page.getByRole("button", { name: "Run again" });
  await again.click();
  await expect(page.getByText("Enter this again.")).toBeVisible();
  await expectAccessible(page);
  await page.getByRole("textbox", { name: "User message" }).fill("Write to [email address removed]");
  await expect(page.getByText("This is what was left of it. Enter the original.")).toBeVisible();
  await shot(page, "again-form");
  await onPhone(page, "again-form");
  await page.getByRole("textbox", { name: "User message" }).fill("Write to ada@example.com");
  await again.click();

  await expect(page.getByRole("heading", { name: "Revision 2, recorded and run again" })).toBeVisible();
  const answers = page.getByRole("table", { name: /^Results/ }).getByRole("row").filter({ has: page.getByRole("rowheader", { name: "Response", exact: true }) }).getByRole("cell");
  for (const n of [0, 1]) await expect(answers.nth(n)).toContainText("Turn 1. You said: Write to [email address removed]");
  await expect(answers.nth(1)).toContainText("Accepted");
  await expect(page.getByText("so its answer can differ")).toBeVisible();
  await expect(page.getByRole("link", { name: /^Open trace/ })).toHaveCount(2);
  await expect(page.getByRole("table", { name: /^Results/ }).getByText(/Fastest|Cheapest/)).toHaveCount(0);
  await expectAccessible(page);
  await shot(page, "again-result");
  await onPhone(page, "again-result");
  // The new run is stored as well, on the revision it ran.
  await page.getByRole("link", { name: "Open trace of Run again" }).click();
  await expect(page.getByLabel("Accepted response")).toHaveText("Turn 1. You said: Write to [email address removed]");

  await page.getByRole("button", { name: "Save as test case" }).click();
  const dialog = page.getByRole("dialog", { name: "New test case" });
  await expect(dialog.getByLabel("User message")).toHaveValue("");
  await expect(dialog).toContainText("Enter User message again.");
  await expectAccessible(page);
  await shot(page, "again-case");
  await dialog.getByLabel("Name").fill("Writes");
  await dialog.getByLabel("User message").fill("Write to ada@example.com");
  await dialog.getByRole("button", { name: "Add test case" }).click();
  await expect(page.getByText("Test case added")).toBeVisible();
});

test("a run that was not stored says why it cannot be run again", async ({ page }) => {
  await localHarness(page);
  await saveRevision(page, 2);
  await send(page, "Hello");
  await openLatestTrace(page);
  await expect(page.getByText("so this run cannot be run again")).toBeVisible();
  await expect(page.getByRole("link", { name: "Run again" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Save as test case" })).toHaveCount(0);
  await page.goto(page.url().replace(/traces\/(.+)$/, "playground?again=$1"));
  await expect(page.getByText("What this run was sent is not stored")).toBeVisible();
  await expectAccessible(page);
  await page.getByRole("link", { name: "Back to the trace" }).click();
  await page.getByRole("region", { name: "Content" }).getByRole("link", { name: "Observability" }).click();
  await expect(page.getByLabel("Store prompts and responses")).toBeVisible();
});

test("an evaluation and a release say that test cases changed since", async ({ page }) => {
  test.slow();
  await localHarness(page);
  await saveRevision(page, 2);
  await tab(page, "Evaluations");
  const addCase = async (name: string) => {
    await page.getByRole("button", { name: "Add test case" }).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByLabel("Name").fill(name);
    await dialog.getByLabel("User message").fill("Tea please");
    await dialog.getByRole("button", { name: "Add test case" }).click();
    await expect(page.getByRole("heading", { name })).toBeVisible();
  };
  await addCase("First");
  await page.getByRole("button", { name: "Evaluate revision 2" }).click();
  const report = page.getByRole("region", { name: "Evaluation", exact: true });
  await expect(report).toContainText("1 of 1 passed");
  await expect(report).not.toContainText("has changed since");

  await page.getByRole("link", { name: "Main 1 case" }).click();
  await addCase("Second");
  await page.getByRole("button", { name: "Edit First" }).click();
  await page.getByRole("dialog").getByLabel("User message").fill("Coffee please");
  await page.getByRole("dialog").getByRole("button", { name: "Save test case" }).click();
  await expect(page.getByText("Test case saved")).toBeVisible();
  await page.getByRole("link", { name: /1 of 1 passed/ }).click();
  await expect(report).toContainText("This test set has changed since: 1 case added, 1 case changed.");
  await expectAccessible(page);
  await shot(page, "since-report");
  await onPhone(page, "since-report");

  await tab(page, "Releases");
  await page.getByRole("button", { name: "Put a revision in staging" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Put in staging" }).click();
  await expect(page.getByRole("region", { name: "Before revision 2 goes live" })).toContainText("1 case added, 1 case changed");
  await page.getByRole("button", { name: "Promote to production" }).click();
  await expect(page.getByRole("dialog")).toContainText("Main: 1 case added, 1 case changed");
  await expectAccessible(page);
  await shot(page, "since-dialog");
  await onPhone(page, "since-dialog");
  await page.getByRole("dialog").getByRole("button", { name: "Promote" }).click();
  await expect(page.getByRole("list", { name: "Stages" }).getByRole("listitem", { name: "Production" })).toContainText("Revision 2");
  await expect(page.getByText("The test set had changed since: 1 case added, 1 case changed")).toBeVisible();
  await shot(page, "since-releases");
});

test("a person runs an application's run again, with its sensitive value and tools, on the revision it had", async ({ page }) => {
  await localHarness(page);
  await saveRevision(page, 2);
  const [, workspace, harness] = /\/w\/([^/]+)\/h\/([^/]+)/.exec(page.url()) ?? [];
  const runId = await page.evaluate(
    async ([base, harnessId]) => {
      const send = async (url: string, body: object, method = "POST", headers = {}) => {
        const response = await fetch(url, { method, headers: { "content-type": "application/json", ...headers }, body: JSON.stringify(body) });
        if (!response.ok) throw new Error(await response.text());
        return response.json();
      };
      const now = await (await fetch(base)).json();
      const refund = { name: "refund_order", description: "Refunds an order.", handler: { kind: "http", method: "POST", url: "https://tools.example.com/refunds" }, effect: "consequential", approval: "always" };
      const instructions = { ...now.config.instructions, variables: [{ name: "account", sensitive: true }] };
      const config = { ...now.config, instructions, tools: { items: [refund] }, observability: { capture_content: true } };
      await send(`${base}/config`, { base_revision: 2, config, message: "" }, "PUT");
      for (const stage of ["staging", "production"]) await send(`${base}/releases`, { stage, revision: 3, replaces: null });
      const { secret } = await send(`${base}/access-keys`, { name: "Shop", stage: "production", expires_in_days: null });
      const run = await send(`/v1/harnesses/${harnessId}/runs`, { values: { user_message: "Refund it", account: "acc-778" } }, "POST", { authorization: `Bearer ${secret}` });
      await send(`${base}/releases/withdraw`, { stage: "production", replaces: 3 });
      return String(run.id);
    },
    [`/v1/workspaces/${workspace}/harnesses/${harness}`, harness] as const,
  );
  await page.goto(`/w/${workspace}/h/${harness}/traces/${runId}`);
  await page.getByRole("link", { name: "Run again" }).click();
  await expect(page.getByText("refund_order changes data, so the same change could happen twice.")).toBeVisible();
  await expect(page.getByText("An application started the recorded run.")).toContainText("It runs revision 3, whatever is in production now.");
  await expectAccessible(page);
  await shot(page, "again-application");
  await page.getByLabel("account", { exact: true }).fill("acc-778");
  await page.getByRole("button", { name: "Run again" }).click();
  // Nobody was there to approve the application's call. This time there is.
  await page.getByRole("region", { name: "Approve refund_order, Run again" }).getByRole("button", { name: "Decline" }).click();
  // The stand-in for a model repeats what it was told, so the text alone is there twice in the end.
  await expect(page.getByLabel("What the model was told")).toContainText("No one approved this call.");
  await expect(page.locator(".answer-text").last()).toContainText("No one approved this call.");
  await page.getByText("Values that were sent").click();
  await expect(page.getByLabel("Values that were sent")).toContainText("(sensitive, not shown)");
  expect(await page.content()).not.toContain("acc-778");
  await shot(page, "again-application-result");
});
