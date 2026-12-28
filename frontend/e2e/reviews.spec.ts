import { expect, test, type Page } from "@playwright/test";
import { expectAccessible, localHarness, openModule, saveRevision, signUp } from "./helpers";

const conversation = (page: Page) => page.getByRole("log", { name: "Conversation" });
const message = (page: Page) => page.getByRole("textbox", { name: "User message" });
const openPlayground = (page: Page) => page.getByRole("navigation", { name: "Harness", exact: true }).getByRole("link", { name: "Playground" }).click();

test("a guardrail hands a response to a reviewer, who lets one through and stops another", async ({ page, browser }) => {
  test.slow();
  const other = await browser.newContext();
  const reviewer = await other.newPage();
  const email = await signUp(reviewer, "Grace");

  await localHarness(page);
  const workspace = /\/w\/([^/]+)/.exec(page.url())?.[1] ?? "";
  await openModule(page, "Guardrails");
  await page.getByRole("button", { name: "Add policy" }).click();
  await page.getByLabel("Looks for").selectOption("prohibited_content");
  await page.getByLabel("In", { exact: true }).selectOption("output");
  await page.getByLabel("Words or phrases").fill("refund");
  await page.getByLabel("Then", { exact: true }).selectOption("escalate");
  await expect(page.getByText("another owner, admin or operator to answer under Reviews")).toBeVisible();
  await saveRevision(page, 2);

  // Alone in the workspace, there is nobody to pass it to.
  await openPlayground(page);
  await message(page).fill("Can I get a refund?");
  await message(page).press("Enter");
  await expect(conversation(page)).toContainText("There was nobody else to review it.");

  const harness = page.url();
  await page.getByRole("link", { name: "Settings" }).click();
  await page.getByLabel("Email of the person to add").fill(email);
  await page.getByLabel("Role for the new member").selectOption("operator");
  await page.getByRole("button", { name: "Add member" }).click();
  await expect(page.getByText("Added Grace", { exact: true })).toBeVisible();

  await reviewer.goto(`/w/${workspace}/reviews`);
  await expect(reviewer.getByRole("heading", { name: "Nothing is waiting" })).toBeVisible();
  await expectAccessible(reviewer);

  await page.goto(harness);
  await message(page).fill("Is my refund on its way?");
  await message(page).press("Enter");
  await expect(page.getByRole("heading", { name: "Waiting for a reviewer" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Approve" })).toHaveCount(0);
  await expect(conversation(page)).not.toContainText("You said: Is my refund");
  await expectAccessible(page);

  // It shows up without a reload.
  await expect(reviewer.getByRole("heading", { name: "Let this response through?" })).toBeVisible({ timeout: 10_000 });
  await expect(reviewer.getByRole("link", { name: "Reviews 1 waiting" })).toBeVisible();
  await expect(reviewer.getByRole("status").filter({ hasText: "1 run to review" })).toHaveCount(1);
  await expect(reviewer.getByLabel("Response", { exact: true })).toContainText("You said: Is my refund on its way?");
  await expect(reviewer.getByText("Started by Ada.")).toBeVisible();
  await expectAccessible(reviewer);
  await reviewer.getByRole("button", { name: "Let it through" }).click();
  await expect(conversation(page)).toContainText("You said: Is my refund on its way?");
  await expect(reviewer.getByRole("heading", { name: "Nothing is waiting" })).toBeVisible();

  await message(page).fill("Send the refund twice");
  await message(page).press("Enter");
  await reviewer.getByRole("button", { name: "Stop the run" }).click();
  await expect(conversation(page)).toContainText("A reviewer stopped it.");
  await expect(conversation(page)).not.toContainText("You said: Send the refund twice");

  await page.getByRole("link", { name: "Settings" }).click();
  await expect(page.getByText("Grace let a run go on in Local helper")).toBeVisible();
  await expect(page.getByText("Grace stopped a run of Local helper")).toBeVisible();
  await other.close();
});
