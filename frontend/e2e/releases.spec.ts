import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { expect, test, type Page } from "@playwright/test";
import { expectAccessible, localHarness, openModule, saveRevision, writePrompt } from "./helpers";

const tab = (page: Page, name: string) => page.getByRole("navigation", { name: "Harness", exact: true }).getByRole("link", { name }).click();
const stage = (page: Page, name: string) => page.getByRole("list", { name: "Stages" }).getByRole("listitem", { name });

async function putInStaging(page: Page, revision: number, note = "") {
  await page.getByRole("button", { name: "Put a revision in staging" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Revision", { exact: true }).selectOption(String(revision));
  await dialog.getByLabel("Note").fill(note);
  await dialog.getByRole("button", { name: "Put in staging" }).click();
  await expect(stage(page, "Staging")).toContainText(`Revision ${revision}`);
}

async function promote(page: Page) {
  await page.getByRole("button", { name: "Promote to production" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Promote" }).click();
}

test("release a revision, hold back one that misses its bar, and roll back", async ({ page }) => {
  test.slow();
  await localHarness(page);
  await openModule(page, "Instructions");
  await writePrompt(page, "Be kind.");
  await saveRevision(page, 2);
  await writePrompt(page, "Be brief.");
  await saveRevision(page, 3);

  await tab(page, "Releases");
  await expect(page.getByText("Nothing has been released yet.")).toBeVisible();
  await expectAccessible(page);
  await page.getByRole("button", { name: "Put a revision in staging" }).click();
  await expectAccessible(page);
  await page.keyboard.press("Escape");
  await putInStaging(page, 2, "First try");
  await expect(page.getByText("This revision sets no release bar")).toBeVisible();
  await promote(page);
  await expect(stage(page, "Production")).toContainText("Revision 2");
  await expect(page.getByText("First try")).toBeVisible();

  // Revision 4 asks for every case to pass, and has a case that does not.
  await tab(page, "Builder");
  await openModule(page, "Evaluation");
  await page.getByLabel("Lowest pass rate").fill("1");
  await saveRevision(page, 4);
  await tab(page, "Evaluations");
  await page.getByRole("button", { name: "Add test case" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Name").fill("Offers coffee");
  await dialog.getByLabel("User message").fill("Tea please");
  await dialog.getByRole("button", { name: "Add check" }).click();
  await dialog.getByLabel("Text", { exact: true }).fill("coffee");
  await dialog.getByRole("button", { name: "Add test case" }).click();

  await tab(page, "Releases");
  await putInStaging(page, 4);
  const before = page.getByRole("region", { name: "Before revision 4 goes live" });
  await expect(before.getByRole("status")).toHaveText("1 thing in the way");
  await before.getByRole("link", { name: "Evaluate revision 4" }).click();
  await page.getByRole("button", { name: "Evaluate revision 4" }).click();
  await expect(page.getByRole("region", { name: "Evaluation", exact: true })).toContainText("0 of 1 passed");
  await tab(page, "Releases");
  await expect(before).toContainText("Not met");
  await expectAccessible(page);

  // The server refuses it whatever the page shows.
  await promote(page);
  await expect(page.getByRole("dialog").getByRole("alert")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(stage(page, "Production")).toContainText("Revision 2");

  // An older revision than the latest can still be evaluated.
  await putInStaging(page, 3);
  await promote(page);
  await expect(stage(page, "Production")).toContainText("Revision 3");
  await page.getByRole("button", { name: "Roll back" }).click();
  await page.getByRole("dialog").getByLabel("Note").fill("Too brief");
  await page.getByRole("dialog").getByRole("button", { name: "Roll back" }).click();
  await expect(stage(page, "Production")).toContainText("Revision 2");
  await expect(page.getByText("Production went back to revision 2")).toBeVisible();
  await expect(page.getByText("Before revision 3 goes live")).toBeVisible();
  await page.getByRole("link", { name: "Evaluate revision 3" }).click();
  await page.getByRole("button", { name: "Evaluate revision 3" }).click();
  await expect(page.getByRole("region", { name: "Evaluation", exact: true })).toContainText("Revision 3");

  await tab(page, "Revisions");
  await expect(page.getByRole("button", { name: /Revision 2, in production/ })).toBeVisible();
  await expectAccessible(page);
});

test("an application calls production with a key, until the key is revoked", async ({ page }) => {
  await localHarness(page);
  await openModule(page, "Instructions");
  await writePrompt(page, "Be kind.");
  await saveRevision(page, 2);
  await tab(page, "Releases");
  await putInStaging(page, 2);
  await promote(page);
  await expect(stage(page, "Production")).toContainText("Revision 2");

  await page.getByRole("button", { name: "Make an access key" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Name").fill("Web shop");
  await expectAccessible(page);
  await dialog.getByRole("button", { name: "Make key" }).click();
  const key = await dialog.getByLabel("Access key", { exact: true }).inputValue();
  expect(key).toMatch(/^tyr_/);
  await expectAccessible(page);
  await dialog.getByRole("button", { name: "I have copied it" }).click();
  await expect(page.getByRole("list", { name: "Access keys" })).toContainText("Not used yet");
  await expectAccessible(page);
  expect(await page.content()).not.toContain(key);

  // The examples are run as they are, not only read.
  const run = promisify(execFile);
  const example = page.getByLabel("Example request");
  const env = { ...process.env, TYRANTERA_KEY: key };
  await page.getByRole("button", { name: "JavaScript" }).click();
  const script = await example.innerText();
  expect((await run("node", ["--input-type=module", "-e", script], { env })).stdout).toContain("You said: Hello");
  if (process.platform !== "win32") {
    await page.getByRole("button", { name: "curl" }).click();
    const answer = await run("sh", ["-c", `NO_PROXY=127.0.0.1,localhost; export NO_PROXY; ${await example.innerText()}`], { env });
    expect(JSON.parse(answer.stdout)).toMatchObject({ status: "completed", revision: 2, stage: "production" });
  }

  await tab(page, "Traces");
  await page.getByRole("link", { name: /^Completed/ }).first().click();
  await expect(page.getByText("Called by an application, with the access key Web shop, for production.")).toBeVisible();
  await tab(page, "Releases");
  await expect(page.getByRole("list", { name: "Access keys" })).toContainText("Last used");
  await page.getByRole("button", { name: "Revoke Web shop" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Revoke" }).click();
  await expect(page.getByRole("list", { name: "Access keys" })).toBeHidden();
  await expect(run("node", ["--input-type=module", "-e", script], { env })).rejects.toThrow("revoked");
});
