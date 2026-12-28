import { expect, test } from "@playwright/test";
import { createHarness, expectAccessible, openModule, saveRevision, signUp, writePrompt } from "./helpers";

test("a fragment is shared, pinned, and updated only when someone asks", async ({ page }) => {
  await signUp(page);
  await page.getByRole("link", { name: "Fragments" }).click();
  await expect(page.getByRole("heading", { name: "Write it once, use it in every harness" })).toBeVisible();
  await expectAccessible(page);

  await page.getByRole("button", { name: "New fragment" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Name").fill("refund-policy");
  await dialog.getByLabel("Description").fill("What we refund, and when");
  await dialog.getByRole("textbox", { name: "Text" }).click();
  await page.keyboard.type("Refund {{product}} within 30 days.");
  await expectAccessible(page);
  await dialog.getByRole("button", { name: "Create fragment" }).click();
  await expect(page.getByRole("heading", { level: 2, name: "refund-policy" })).toBeVisible();
  await expect(page.getByText("No harness has it yet.")).toBeVisible();

  await page.getByRole("link", { name: "Harnesses" }).click();
  await createHarness(page, "Support");
  await openModule(page, "Instructions");
  await writePrompt(page, "Be kind. {{> refund-policy }}");
  await expect(page.getByText("is used here but is not in the fragment list").first()).toBeVisible();
  await page.getByRole("button", { name: "Add fragment" }).click();
  await expect(page.getByText("{{product}} is used here but is not in the variable list").first()).toBeVisible();
  await page.getByRole("button", { name: "Add variable" }).click();
  await page.getByLabel("Name", { exact: true }).fill("product");
  await expect(page.getByText("is used here but is not in")).toHaveCount(0);
  await expectAccessible(page);

  await page.getByRole("button", { name: "Preview prompt" }).click();
  await dialog.getByLabel("product").fill("shoes");
  await expect(dialog.getByLabel("System instructions")).toHaveText("Be kind. Refund shoes within 30 days.");
  await expect(dialog.getByText("From a fragment")).toBeVisible();
  await expectAccessible(page);
  await dialog.getByRole("button", { name: "Close" }).click();
  await saveRevision(page, 2);
  const harness = page.url();

  await page.getByRole("link", { name: "Fragments", exact: true }).click();
  await expect(page.getByText("Up to date")).toBeVisible();
  const editor = page.getByRole("textbox", { name: "Text of refund-policy" });
  await editor.click();
  await page.keyboard.press("ControlOrMeta+a");
  await page.keyboard.type("Refund {{product}} within 14 days.");
  await page.getByRole("link", { name: "Settings" }).click();
  await expect(dialog).toContainText("Leave without saving?");
  await dialog.getByRole("button", { name: "Cancel" }).click();
  await expect(dialog).toHaveCount(0);
  await page.getByLabel("What changed").fill("Shorter window");
  await page.getByRole("button", { name: "Save revision 2" }).click();
  await expect(page.getByText("Has revision 1")).toBeVisible();
  await page.getByText("Shorter window").click();
  await expect(page.locator(".fragment-history .removed")).toContainText("30 days");
  await expectAccessible(page);

  await page.goto(harness);
  await expect(page.getByText("Revision 2 is out, by Ada.")).toBeVisible();
  await page.getByRole("button", { name: "See changes" }).click();
  await expect(page.locator(".notice .added")).toContainText("14 days");
  await expectAccessible(page);
  await page.getByRole("button", { name: "Use revision 2" }).click();
  await expect(page.getByLabel("Text of refund-policy")).toContainText("14 days");
  await saveRevision(page, 3);
  await page.getByRole("link", { name: "Fragments", exact: true }).click();
  await expect(page.getByText("Up to date")).toBeVisible();

  await page.getByRole("button", { name: "Archive" }).click();
  await expect(page.getByText("This fragment is archived.")).toBeVisible();
  await page.getByRole("button", { name: "Restore" }).click();
  await expect(page.getByText("This fragment is archived.")).toHaveCount(0);
});

test("two people editing a fragment cannot overwrite each other", async ({ page, context }) => {
  await signUp(page);
  await page.getByRole("link", { name: "Fragments" }).click();
  await page.getByRole("button", { name: "New fragment" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Name").fill("tone");
  await dialog.getByRole("textbox", { name: "Text" }).click();
  await page.keyboard.type("Be warm.");
  await dialog.getByRole("button", { name: "Create fragment" }).click();
  await expect(page.getByRole("heading", { level: 2, name: "tone" })).toBeVisible();

  const other = await context.newPage();
  await other.goto(page.url());
  for (const [tab, words] of [[page, "Mine. "], [other, "Theirs. "]] as const) {
    await tab.bringToFront();
    await tab.getByRole("textbox", { name: "Text of tone" }).click();
    await tab.keyboard.type(words);
    await tab.getByRole("button", { name: "Save revision 2" }).click();
  }
  await expect(other.getByText("saved revision 2 while you were editing")).toBeVisible();
  await expect(other.getByRole("textbox", { name: "Text of tone" })).toContainText("Theirs.");
  await other.getByRole("button", { name: "Load revision 2" }).click();
  await expect(other.getByRole("textbox", { name: "Text of tone" })).toContainText("Mine.");
});
