import { expect, test, type Page } from "@playwright/test";
import { expectAccessible, inspector, localHarness, openModule, saveRevision } from "./helpers";

/** A second name for the one model the stand-in has. */
async function addSecond(page: Page, strategy: string) {
  await page.getByRole("button", { name: "Add model" }).click();
  const second = page.getByRole("listitem").filter({ has: page.getByRole("heading", { name: "model_1" }) });
  await second.getByLabel("Model ID").fill("llama3.2:latest");
  await page.getByLabel("How a model is chosen").selectOption(strategy);
}

async function send(page: Page, message: string) {
  await page.getByRole("textbox", { name: "User message" }).fill(message);
  await page.getByRole("button", { name: "Run", exact: true }).click();
  await expect(page.getByText(`You said: ${message}`)).toBeVisible();
}

test("a model sorts the request, and its category decides who answers", async ({ page }) => {
  await localHarness(page);
  await addSecond(page, "classified");
  await expect(page.getByText("not to decide what someone may do")).toBeVisible();
  await expect(inspector(page)).toContainText("Add at least two categories.");
  await page.getByRole("button", { name: "Start with simple and complex" }).click();
  await expect(inspector(page)).toContainText("Configuration is complete");
  await expect(inspector(page)).toContainText("The model for its category");
  // The default follows a category that gets another name.
  const hard = page.getByRole("listitem").filter({ has: page.getByRole("heading", { name: "complex" }) });
  await hard.getByLabel("Category").fill("hard");
  await expect(page.getByLabel("Default category")).toHaveValue("hard");
  await expectAccessible(page);
  await saveRevision(page, 2);

  await page.getByRole("link", { name: "Playground" }).first().click();
  await expect(page.getByText("on the model for its category")).toBeVisible();
  const details = page.getByRole("complementary", { name: "Run details" });
  await send(page, "Hello");
  await expect(details).toContainText("Sorted as simple");
  await expect(details).toContainText("“simple” uses primary. If it fails, model_1 answers, as for “hard”.");
  await send(page, "Perhaps");
  await expect(details).toContainText("was not sure, so the default category counts.");
  await expectAccessible(page);

  await page.getByRole("link", { name: "Traces", exact: true }).click();
  await page.getByRole("region", { name: "Runs" }).getByRole("link", { name: /Completed/ }).last().click();
  const spans = page.getByRole("list", { name: "Spans" });
  await expect(spans).toContainText("Sort the request simple");
  await expect(spans).toContainText("chose this category.");
  await expectAccessible(page);

  await page.getByRole("link", { name: "Builder" }).first().click();
  await openModule(page, "Models and routing");
  await expect(page.getByLabel("Model that sorts")).toHaveValue("primary");
});

test("the fastest strategy measures each model and shows the figures", async ({ page }) => {
  await localHarness(page);
  await addSecond(page, "fastest");
  await expect(page.getByText("A model with fewer than 3 measurements goes first")).toBeVisible();
  await expect(inspector(page)).toContainText("The fastest model that fits");
  await expectAccessible(page);
  await saveRevision(page, 2);
  await page.getByRole("link", { name: "Playground" }).first().click();
  const details = page.getByRole("complementary", { name: "Run details" });
  await send(page, "One");
  await expect(details).toContainText("not measured often enough yet, so it goes first.");
  await expect(details).toContainText("primary (llama3.2:latest), measured 0 of the 3 times needed");
  await send(page, "Two");
  await expect(details).toContainText("primary (llama3.2:latest), measured 1 of the 3 times needed");
  await send(page, "Three");
  await expect(details).toContainText("measured 2 of the 3 times needed");
  await send(page, "Four");
  await expect(details).toContainText(/model_1 \(llama3\.2:latest\), measured 0 of the 3 times needed; primary \(llama3\.2:latest\) at \d+\.\d\d seconds, the median of 3 measurements/);
  await expectAccessible(page);
});
