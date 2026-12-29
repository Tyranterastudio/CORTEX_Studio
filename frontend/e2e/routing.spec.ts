import { expect, test } from "@playwright/test";
import { expectAccessible, localHarness, openModule, saveRevision } from "./helpers";

test("the cheapest model that fits answers, and the trace says why", async ({ page }) => {
  await localHarness(page);
  await page.getByRole("button", { name: "Add model" }).click();
  const second = page.getByRole("listitem").filter({ has: page.getByRole("heading", { name: "model_1" }) });
  await second.getByLabel("Provider").selectOption("self_hosted");
  await second.getByLabel("Model ID").fill("mixtral");
  await second.getByLabel("Address").fill("https://models.example.com/v1");
  await page.getByLabel("How a model is chosen").selectOption("cheapest");
  await expect(page.getByText("A model whose price is not known comes after all others")).toBeVisible();
  const inspector = page.getByRole("complementary", { name: "Inspector" });
  await expect(inspector).toContainText("The cheapest model that fits");
  await expect(inspector).toContainText("is only tried after the models with a price");
  await expectAccessible(page);

  await openModule(page, "Reliability");
  const breaker = page.getByLabel("Leave a failing model alone for a while");
  await expect(breaker).toBeChecked();
  await breaker.uncheck();
  await expectAccessible(page);
  await saveRevision(page, 2);
  await page.reload();
  await expect(breaker).not.toBeChecked();

  await page.getByRole("link", { name: "Playground" }).first().click();
  await expect(page.getByText("on the cheapest model that fits")).toBeVisible();
  await page.getByRole("textbox", { name: "User message" }).fill("Hello");
  await page.getByRole("button", { name: "Run", exact: true }).click();
  await expect(page.getByText("You said: Hello")).toBeVisible();
  const why = /the cheapest that fits\. In order: primary \(llama3\.2:latest\) at \$0, as it runs on your own machine; .*\(mixtral\), whose price is not known/;
  await expect(page.getByRole("complementary", { name: "Run details" })).toContainText(why);
  await page.getByRole("link", { name: "Traces", exact: true }).click();
  await page.getByRole("region", { name: "Runs" }).getByRole("link", { name: /Completed/ }).click();
  await expect(page.getByRole("list", { name: "Spans" })).toContainText(why);
  await expectAccessible(page);
});

test("a model that keeps failing is left alone, and the run says so", async ({ page }) => {
  await localHarness(page);
  await openModule(page, "Reliability");
  await page.getByLabel("Attempts per model").fill("10");
  await page.getByLabel("First wait").fill("0");
  await openModule(page, "Models and routing");
  await page.getByLabel("Provider").selectOption("self_hosted");
  await page.getByLabel("Model ID").fill("away");
  // Nothing has this name, now or ever.
  await page.getByLabel("Address").fill("https://models.invalid/v1");
  await saveRevision(page, 2);
  await page.getByRole("link", { name: "Playground" }).first().click();
  const details = page.getByRole("complementary", { name: "Run details" });
  const send = async () => {
    await page.getByRole("textbox", { name: "User message" }).fill("Hello");
    await page.getByRole("button", { name: "Run", exact: true }).click();
  };
  await send();
  await expect(details).toContainText("away has failed several times in a row, so it is not called again for 30 seconds.");
  await send();
  await expect(details).toContainText("Model not called");
  await expect(details).toContainText("away was not called, because it failed several times in a row.");
  await expectAccessible(page);
  await page.getByRole("link", { name: "Traces", exact: true }).click();
  await page.getByRole("region", { name: "Runs" }).getByRole("link", { name: /Failed/ }).first().click();
  await expect(page.getByRole("list", { name: "Spans" })).toContainText("away was not called");
  await expectAccessible(page);
});
