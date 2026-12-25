import { expect, test } from "@playwright/test";
import { expectAccessible, localHarness, openModule, saveRevision } from "./helpers";

test("look back at runs, filter them, and read what a stored one sent", async ({ page }) => {
  await localHarness(page);
  await openModule(page, "Observability");
  await page.getByLabel("Store prompts and responses").check();
  await saveRevision(page, 2);
  const tab = (name: string) => page.getByRole("navigation", { name: "Harness", exact: true }).getByRole("link", { name }).click();
  const send = async (text: string) => {
    await page.getByRole("textbox", { name: "User message" }).fill(text);
    await page.getByRole("textbox", { name: "User message" }).press("Enter");
  };
  await tab("Traces");
  await expect(page.getByText("No runs")).toBeVisible();
  await tab("Playground");
  await expect(page.getByRole("log")).toContainText("are stored in its traces");
  await send("Hello");
  await expect(page.getByRole("log")).toContainText("You said: Hello");
  await send("Talk forever");
  await expect(page.getByRole("log")).toContainText("Not accepted yet");
  await page.getByRole("button", { name: "Stop" }).click();
  await expect(page.getByRole("complementary", { name: "Values and recent runs" })).toContainText("Stopped");

  await tab("Traces");
  await expect(page.getByText("1 of 2 runs completed")).toBeVisible();
  await expect(page.getByRole("row", { name: /llama3.2:latest/ })).toContainText("49");
  await page.getByText("Show as a table").click();
  await expectAccessible(page);

  const runs = page.getByRole("region", { name: "Runs" });
  await runs.getByLabel("Result").selectOption("unsuccessful");
  await expect(runs.getByRole("listitem")).toHaveCount(1);
  await runs.getByLabel("Result").selectOption("completed");
  await runs.getByRole("link", { name: /Completed/ }).click();
  await expect(page.getByRole("list", { name: "Spans" })).toContainText("Ask the model");
  await expect(page.getByLabel("User message")).toHaveText("Hello");
  await expect(page.getByLabel("Accepted response")).toHaveText("Turn 1. You said: Hello");
  await expectAccessible(page);
});
