import { expect, test } from "@playwright/test";
import { expectAccessible, localHarness, openModule, saveRevision, signUp } from "./helpers";

test("the front page leads to a first run, and then shows what ran", async ({ page }) => {
  await localHarness(page);
  await saveRevision(page, 2);
  await page.getByRole("link", { name: "Overview" }).first().click();
  // The Builder has an Overview of its own, so this makes sure it is the other one.
  await page.getByRole("link", { name: "Cortex Studio home" }).click();
  await expect(page).toHaveTitle("Overview · Cortex Studio");
  const steps = page.getByRole("region", { name: "Engineer how intelligence behaves" }).getByRole("listitem");
  await expect(steps.nth(0)).toContainText("Create a harness (done)");
  await expect(steps.nth(1)).toHaveAttribute("aria-current", "step");
  await expectAccessible(page);

  await page.getByRole("link", { name: "Open the Playground" }).click();
  await page.getByRole("textbox", { name: "User message" }).fill("Hello");
  await page.getByRole("textbox", { name: "User message" }).press("Enter");
  await expect(page.getByRole("log").getByText("Accepted", { exact: true })).toBeVisible();

  await page.getByRole("link", { name: "Cortex Studio home" }).click();
  await expect(page.locator(".totals div").first()).toHaveText("Runs1");
  await expect(page.getByRole("region", { name: "Harnesses" }).getByRole("row", { name: /Local helper/ })).toContainText("Not released");
  await expectAccessible(page);
  await page.getByRole("button", { name: "Tokens" }).click();
  await expect(page.getByText("Tokens a day")).toBeVisible();
  await page.getByLabel("Period").selectOption("Last 30 days");
  await expect(page).toHaveURL(/\?days=30$/);
  await expect(page.locator(".daily-plot > div")).toHaveCount(30);

  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await expectAccessible(page);
  await page.getByRole("region", { name: "Latest runs" }).getByRole("link", { name: "Local helper" }).click();
  await expect(page).toHaveTitle("Trace · Local helper · Cortex Studio");
});

test("a new workspace starts with creating a harness", async ({ page }) => {
  await signUp(page);
  await expect(page.getByRole("button", { name: "New harness" })).toHaveCount(1);
  await expectAccessible(page);
  await page.getByRole("button", { name: "New harness" }).click();
  await page.getByLabel("Name", { exact: true }).fill("First");
  await page.getByRole("button", { name: "Create harness" }).click();
  await openModule(page, "Instructions");
});
