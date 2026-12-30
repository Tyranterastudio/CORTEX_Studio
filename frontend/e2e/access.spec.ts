import { expect, test, type Locator, type Page } from "@playwright/test";
import { createHarness, localHarness, openModule, saveRevision, signUp } from "./helpers";

/** What someone at a keyboard or with a screen reader needs, which an automated check cannot see. */

const tab = (page: Page, name: string) => page.getByRole("navigation", { name: "Harness", exact: true }).getByRole("link", { name });
const announced = (page: Page, text: string) => expect(page.getByRole("status").filter({ hasText: text })).toHaveCount(1);
/** Not under something else, such as a bar that sticks to the bottom. */
const uncovered = (target: Locator) =>
  target.evaluate((e) => {
    const box = e.getBoundingClientRect();
    return e.contains(document.elementFromPoint(box.left + 6, box.top + 6)) && e.contains(document.elementFromPoint(box.left + 6, box.bottom - 6));
  });

test("a dialog starts in its first field and gives focus back when it closes", async ({ page }) => {
  await signUp(page);
  const open = page.getByRole("button", { name: "New harness" }).first();
  await open.press("Enter");
  await expect(page.getByLabel("Name", { exact: true })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(open).toBeFocused();

  // An action in a menu is hidden again by the time its dialog closes, so the menu button takes focus.
  const menu = page.locator("summary", { hasText: "workspace" });
  await menu.press("Enter");
  await page.getByRole("button", { name: "New workspace" }).press("Enter");
  await expect(page.getByRole("dialog").getByLabel("Name")).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(menu).toBeFocused();
});

test("a menu closes on Escape, on a click elsewhere and when focus moves on", async ({ page }) => {
  await signUp(page);
  const menu = page.locator("summary", { hasText: "Ada" }).last();
  const item = page.getByRole("button", { name: "Sign out" });
  await menu.press("Enter");
  await item.focus();
  await page.keyboard.press("Escape");
  await expect(item).toBeHidden();
  await expect(menu).toBeFocused();
  await menu.press("Enter");
  await expect(item).toBeVisible();
  await page.getByRole("heading", { level: 1 }).click();
  await expect(item).toBeHidden();
  await menu.press("Enter");
  await item.focus();
  await page.keyboard.press("Tab");
  await expect(item).toBeHidden();
});

test("focus stays on the page when what had it is removed, and each page is announced", async ({ page }) => {
  await signUp(page);
  await createHarness(page, "Keyboard");
  await expect(page).toHaveTitle("Builder · Keyboard · Cortex Studio");
  await expect(page.getByRole("main")).toBeFocused();
  await openModule(page, "Tools");
  await expect(page).toHaveTitle("Tools · Keyboard · Cortex Studio");
  await announced(page, "Tools · Keyboard");

  await page.getByRole("button", { name: "Add tool" }).press("Enter");
  await page.getByRole("button", { name: "Remove tool_1" }).press("Enter");
  await expect(page.locator("ul.items")).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(page.getByRole("button", { name: "Add tool" })).toBeFocused();

  await openModule(page, "Execution limits");
  await page.getByLabel("Model steps").fill("5");
  await announced(page, "You have unsaved changes, with 2 errors.");
  await page.getByRole("button", { name: "Save revision 2" }).press("Enter");
  await expect(page.getByText("Saved revision 2")).toBeVisible();
  await expect(page.getByRole("main")).toBeFocused();

  for (const name of ["Playground", "Evaluations", "Traces", "Revisions", "Releases"]) {
    await tab(page, name).press("Enter");
    await expect(page).toHaveTitle(`${name} · Keyboard · Cortex Studio`);
    await announced(page, `${name} · Keyboard`);
  }
  await page.goto("/nowhere");
  await expect(page).toHaveTitle("Page not found · Cortex Studio");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
});

test("copying from a dialog says so in the dialog", async ({ page, context, browserName }) => {
  // The others allow it after a click, and do not know these permissions.
  if (browserName === "chromium") await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await signUp(page);
  await createHarness(page, "Copy");
  await openModule(page, "Reliability");
  await page.getByRole("button", { name: "Edit as JSON" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Copy" }).click();
  await expect(page.getByRole("dialog").getByRole("status")).toHaveText("Copied");
});

test("nothing is out of reach on a smaller screen", async ({ page }) => {
  await signUp(page);
  await createHarness(page, "A harness with quite a long name for returns");
  await page.setViewportSize({ width: 1024, height: 700 });
  await page.getByLabel("Harness actions").click();
  const box = await page.getByRole("button", { name: "Rename or describe" }).boundingBox();
  expect(box?.x).toBeGreaterThan(0);

  await page.setViewportSize({ width: 390, height: 700 });
  await page.getByLabel("Harness actions").press("Escape");
  await openModule(page, "Execution limits");
  await expect(page.getByRole("link", { name: /^Execution limits/ }).first()).toBeInViewport({ ratio: 0.95 });
  // The save bar comes up over the lower part of the screen while someone types there.
  const field = page.getByLabel("Model steps");
  await field.evaluate((e) => window.scrollBy(0, e.getBoundingClientRect().bottom - window.innerHeight + 10));
  await field.fill("5");
  await expect(page.getByRole("region", { name: "Unsaved changes" })).toBeVisible();
  await expect.poll(() => uncovered(field)).toBe(true);
  await page.getByRole("button", { name: "Discard" }).click();
  await page.getByRole("button", { name: "Discard changes" }).click();
  await tab(page, "Releases").click();
  await expect(tab(page, "Releases")).toBeInViewport({ ratio: 0.95 });
});

test("a finished answer is in view beside longer run details, and is announced", async ({ page }) => {
  await localHarness(page);
  await saveRevision(page, 2);
  await page.setViewportSize({ width: 1440, height: 500 });
  await tab(page, "Playground").click();
  await page.getByRole("textbox", { name: "User message" }).fill("Hello");
  await page.getByRole("textbox", { name: "User message" }).press("Enter");
  await announced(page, "The run ended. Accepted");
  await expect.poll(() => uncovered(page.getByRole("log").getByText("Accepted", { exact: true }))).toBe(true);
});

test("the current page can be told apart in high contrast, and changes without colour", async ({ page }) => {
  await signUp(page);
  await createHarness(page, "Contrast");
  await openModule(page, "Execution limits");
  await page.getByLabel("Model steps").fill("5");
  await saveRevision(page, 2);
  await page.emulateMedia({ forcedColors: "active" });
  await tab(page, "Revisions").click();
  const border = (name: string) => tab(page, name).evaluate((e) => getComputedStyle(e).borderBottomColor);
  expect(await border("Revisions")).not.toBe(await border("Traces"));
  expect(await page.locator(".line-diff .added").first().evaluate((e) => getComputedStyle(e, "::before").content)).toContain("+");
});
