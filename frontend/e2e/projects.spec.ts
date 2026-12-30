import { expect, test, type Page } from "@playwright/test";
import { createHarness, expectAccessible, signUp } from "./helpers";

async function shot(page: Page, name: string) {
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/${name}.png`, fullPage: true });
}

test("a private project is hidden, and a role in it counts there only", async ({ page, browser }) => {
  test.slow();
  const other = await browser.newContext();
  const vic = await other.newPage();
  const email = await signUp(vic, "Vic");
  await signUp(page);
  const [workspace] = /\/w\/[^/?]+/.exec(page.url()) ?? [];

  await page.getByRole("link", { name: "Settings" }).click();
  await page.getByLabel("Email of the person to add").fill(email);
  await page.getByLabel("Role for the new member").selectOption("viewer");
  await page.getByRole("button", { name: "Add member" }).click();
  await expect(page.getByText("Added Vic", { exact: true })).toBeVisible();

  // A private project, without Vic at first.
  await expect(page.getByText("No projects yet.")).toBeVisible();
  await page.getByRole("button", { name: "New project" }).click();
  await page.getByLabel("Name", { exact: true }).fill("Refunds");
  await page.getByLabel("Description (optional)").fill("Everything about money");
  await page.getByLabel(/Private: only members/).check();
  await page.getByRole("button", { name: "Create project" }).click();
  const dialog = page.getByRole("dialog", { name: "Refunds" });
  await expect(dialog.getByText("Only these people, and owners and admins")).toBeVisible();
  await expectAccessible(page);
  await shot(page, "project-dialog");
  await dialog.getByRole("button", { name: "Close" }).click();
  await expect(page.getByRole("link", { name: "Refunds" })).toBeVisible();
  await shot(page, "project-settings");

  // One harness in it from the start, and one that is moved there.
  await page.goto(`${workspace}/harnesses`);
  await createHarness(page, "Open helper");
  await page.goto(`${workspace}/harnesses`);
  await page.getByRole("button", { name: "New harness" }).click();
  await page.getByLabel("Name", { exact: true }).fill("Refund helper");
  await page.getByLabel("Project", { exact: true }).last().selectOption({ label: "Refunds (private)" });
  await page.getByRole("button", { name: "Create harness" }).click();
  await expect(page.getByRole("region", { name: "Harness details" }).getByRole("link", { name: "Refunds" })).toBeVisible();
  const hidden = page.url();
  await page.goto(`${workspace}/harnesses`);
  await expect(page.getByRole("link", { name: /^Refund helper/ })).toContainText("In Refunds");
  await shot(page, "project-list");

  await vic.goto(`${workspace}/harnesses`);
  await expect(vic.getByRole("link", { name: /^Open helper/ })).toBeVisible();
  await expect(vic.getByRole("link", { name: /^Refund helper/ })).toHaveCount(0);
  await expect(vic.getByLabel("Project", { exact: true })).toHaveCount(0);
  await expect(vic.getByRole("button", { name: "New harness" })).toHaveCount(0);
  await vic.goto(hidden);
  await expect(vic.getByText("Harness not found.")).toBeVisible();

  // Now Vic develops there, and still only reads elsewhere.
  await page.getByRole("link", { name: "Settings" }).click();
  await page.getByRole("button", { name: "Manage Refunds" }).click();
  await dialog.getByLabel("Person to add").selectOption({ label: `Vic (${email})` });
  await dialog.getByRole("button", { name: "Add", exact: true }).click();
  await expect(dialog.getByLabel("Role of Vic in Refunds")).toHaveValue("developer");
  await expectAccessible(page);
  await shot(page, "project-members");
  await dialog.getByRole("button", { name: "Delete project" }).click();
  await dialog.getByRole("button", { name: "Delete Refunds for good" }).click();
  await expect(dialog.getByText("This project still has 1 harness")).toBeVisible();

  await vic.goto(hidden);
  await expect(vic.getByRole("heading", { level: 1, name: "Refund helper" })).toBeVisible();
  await vic.getByLabel("Harness actions").click();
  await expect(vic.getByRole("button", { name: "Rename or describe" })).toBeVisible();
  await expect(vic.getByRole("button", { name: "Move to a project" })).toHaveCount(0);
  await vic.goto(`${workspace}/harnesses`);
  await vic.getByRole("link", { name: /^Open helper/ }).click();
  await vic.getByLabel("Harness actions").click();
  await expect(vic.getByRole("button", { name: "Download as JSON" })).toBeVisible();
  await expect(vic.getByRole("button", { name: "Rename or describe" })).toHaveCount(0);
  // The only place to put a new harness is chosen already.
  await vic.goto(`${workspace}/harnesses`);
  await vic.getByRole("button", { name: "New harness" }).click();
  await expect(vic.getByRole("dialog").getByLabel("Project")).toHaveText("Refunds (private)");
  await createdByVic(vic);

  await page.goto(`${workspace}/harnesses`);
  await page.getByRole("link", { name: /^Open helper/ }).click();
  await page.getByLabel("Harness actions").click();
  await page.getByRole("button", { name: "Move to a project" }).click();
  await page.getByRole("dialog").getByLabel("Project").selectOption({ label: "Refunds (private)" });
  await expect(page.getByRole("dialog").getByText("Only members of this project")).toBeVisible();
  await expectAccessible(page);
  await shot(page, "project-move");
  await page.getByRole("button", { name: "Move", exact: true }).click();
  await expect(page.getByText("Moved to Refunds")).toBeVisible();
  await expect(page.getByRole("region", { name: "Harness details" }).getByRole("link", { name: "Refunds" })).toBeVisible();

  // The filter is in the address, and the audit log tells it all.
  await page.getByRole("region", { name: "Harness details" }).getByRole("link", { name: "Refunds" }).click();
  await expect(page).toHaveURL(/\?project=/);
  await expect(page.locator(".harness-row")).toHaveCount(3);
  await expectAccessible(page);
  await page.getByRole("link", { name: "Settings" }).click();
  await expect(page.getByText("Into Refunds")).toBeVisible();
  await expect(page.getByText(`${email}, developer`)).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  await shot(page, "project-settings-phone");
  await page.goto(`${workspace}/harnesses`);
  await expect(page.locator(".harness-row")).toHaveCount(3);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await shot(page, "project-list-phone");
  await other.close();
});

async function createdByVic(vic: Page) {
  await vic.getByLabel("Name", { exact: true }).fill("Vic's helper");
  await vic.getByRole("button", { name: "Create harness" }).click();
  await expect(vic.getByRole("heading", { level: 1, name: "Vic's helper" })).toBeVisible();
}
