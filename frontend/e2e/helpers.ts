import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";

const PASSWORD = "correct horse battery";

export async function signUp(page: Page, name = "Ada"): Promise<string> {
  const email = `${name.toLowerCase()}-${crypto.randomUUID()}@example.com`;
  await page.goto("/sign-up");
  await page.getByLabel("Name").fill(name);
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("heading", { name: "Overview", level: 1 })).toBeVisible();
  return email;
}

export async function createHarness(page: Page, name: string) {
  await page.getByRole("button", { name: "New harness" }).first().click();
  await page.getByLabel("Name", { exact: true }).fill(name);
  await page.getByRole("button", { name: "Create harness" }).click();
  await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();
}

export const rail = (page: Page) => page.getByRole("navigation", { name: "Harness modules" });
export const inspector = (page: Page) => page.getByRole("complementary", { name: "Inspector" });

export async function openModule(page: Page, name: string) {
  await rail(page).getByRole("link", { name }).click();
  await expect(page.getByRole("heading", { level: 2, name })).toBeVisible();
}

export async function writePrompt(page: Page, text: string) {
  const editor = page.getByRole("textbox", { name: "System instructions" });
  await editor.click();
  await page.keyboard.press("ControlOrMeta+a");
  await page.keyboard.type(text);
  await expect(editor).toHaveText(text);
}

export async function expectAccessible(page: Page) {
  await expect(page.getByRole("status", { name: "Loading" })).toHaveCount(0);
  // Something still fading in has less contrast than it will have a moment later.
  await page.evaluate(() =>
    Promise.allSettled(document.getAnimations().filter((a) => a.effect?.getComputedTiming().endTime !== Infinity).map((a) => a.finished)),
  );
  const { violations } = await new AxeBuilder({ page }).analyze();
  expect(violations.map((v) => `${v.id}: ${v.nodes[0]?.target} ${v.nodes[0]?.failureSummary}`)).toEqual([]);
}

/** A harness on the stand-in local model, not saved yet. */
export async function localHarness(page: Page) {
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

export async function saveRevision(page: Page, revision: number) {
  await page.getByRole("button", { name: `Save revision ${revision}` }).click();
  await expect(page.getByText(`Saved revision ${revision}`)).toBeVisible();
}
