import { readFile } from "node:fs/promises";
import { expect, test, type Page } from "@playwright/test";
import { expectAccessible, localHarness, openModule, saveRevision, writePrompt } from "./helpers";

const tab = (page: Page, name: string) => page.getByRole("navigation", { name: "Harness", exact: true }).getByRole("link", { name }).click();
const report = (page: Page) => page.getByRole("region", { name: "Evaluation", exact: true });

test("evaluate a revision, change the harness, and see what got worse", async ({ page }) => {
  await localHarness(page);
  await openModule(page, "Evaluation");
  await page.getByLabel("Lowest pass rate").fill("1");
  await page.getByLabel("Regressions allowed").fill("0");
  await saveRevision(page, 2);

  await tab(page, "Evaluations");
  await expect(page.getByRole("heading", { name: "Say what this harness should do" })).toBeVisible();
  await expectAccessible(page);
  await page.getByRole("button", { name: "Add test case" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("button", { name: "Add test case" }).click();
  await expect(dialog.getByRole("alert")).toBeVisible();
  await dialog.getByLabel("Name").fill("Repeats the message");
  await dialog.getByLabel("User message").fill("Tea please");
  await dialog.getByRole("button", { name: "Add check" }).click();
  await dialog.getByLabel("Text", { exact: true }).fill("you said: tea");
  await expectAccessible(page);
  await dialog.getByRole("button", { name: "Add test case" }).click();
  await expect(page.getByRole("heading", { name: "Repeats the message" })).toBeVisible();
  await expectAccessible(page);

  await page.getByRole("button", { name: "Evaluate revision 2" }).click();
  await expect(report(page)).toContainText("1 of 1 passed");
  await expect(report(page)).toContainText("needs an evaluation to compare with");
  await report(page).getByText("Repeats the message").click();
  await expect(report(page).getByLabel("Response")).toHaveText("Turn 1. You said: Tea please");
  await expectAccessible(page);

  await tab(page, "Builder");
  await openModule(page, "Output contract");
  await page.getByLabel("Response format").selectOption("json");
  await saveRevision(page, 3);
  await tab(page, "Evaluations");
  await page.getByRole("button", { name: "Evaluate revision 3" }).click();
  await expect(report(page)).toContainText("0 of 1 passed");
  await expect(report(page)).toContainText("Got worse");
  await expect(report(page)).toContainText("It does not clear 2 release bars.");
  await expectAccessible(page);
});

test("save a run from the Playground as a test case, export it and import it again", async ({ page }) => {
  await localHarness(page);
  await openModule(page, "Instructions");
  await writePrompt(page, "Be kind.");
  await saveRevision(page, 2);
  await tab(page, "Playground");
  for (const text of ["First", "Second"]) {
    await page.getByRole("textbox", { name: "User message" }).fill(text);
    await page.getByRole("textbox", { name: "User message" }).press("Enter");
    await expect(page.getByRole("log")).toContainText(`You said: ${text}`);
  }
  await page.getByRole("button", { name: "Save as test case" }).last().click();
  await expect(page.getByText("Follows 2 earlier messages.")).toBeVisible();
  await page.getByRole("button", { name: "Add test case" }).click();
  await expect(page.getByText("Test case added")).toBeVisible();

  await tab(page, "Evaluations");
  const downloading = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export" }).click();
  const file = await (await downloading).path();
  const line = await readFile(file, "utf8");
  await page.getByLabel("JSONL or CSV file").setInputFiles(file);
  await expect(page.getByRole("button", { name: "Edit Second" })).toHaveCount(2);
  const bad = Buffer.from(`${line}{"name": ""}\n`);
  await page.getByLabel("JSONL or CSV file").setInputFiles({ name: "bad.jsonl", mimeType: "application/jsonl", buffer: bad });
  await expect(page.getByRole("alert")).toContainText("Nothing was imported. Case 2, name");

  await page.getByRole("button", { name: "Remove Second" }).first().click();
  await page.getByRole("button", { name: "Remove", exact: true }).click();
  await expect(page.getByRole("button", { name: "Edit Second" })).toHaveCount(1);
  await page.getByRole("button", { name: "Evaluate revision 2" }).click();
  // The earlier turns are sent too, so the model sees its second user message.
  await report(page).getByText("Second").first().click();
  await expect(report(page).getByLabel("Response")).toHaveText("Turn 2. You said: Second");
});

test("stop an evaluation that would not end", async ({ page }) => {
  await localHarness(page);
  await saveRevision(page, 2);
  await tab(page, "Evaluations");
  await page.getByRole("button", { name: "Add test case" }).click();
  await page.getByRole("dialog").getByLabel("Name").fill("Endless");
  await page.getByRole("dialog").getByLabel("User message").fill("Talk forever");
  await page.getByRole("dialog").getByRole("button", { name: "Add test case" }).click();
  await page.getByRole("button", { name: "Evaluate revision 2" }).click();
  await expect(report(page)).toContainText("0 of 1 case done");
  await page.reload();
  await report(page).getByRole("button", { name: "Stop" }).click();
  await expect(report(page)).toContainText("No case ran");
  await expect(report(page)).toContainText("Not run");
});

test("say when an evaluation waits for a server, and why one was interrupted", async ({ page }) => {
  await localHarness(page);
  await saveRevision(page, 2);
  await tab(page, "Evaluations");
  await page.getByRole("button", { name: "Add test case" }).click();
  await page.getByRole("dialog").getByLabel("Name").fill("Offers tea");
  await page.getByRole("dialog").getByLabel("User message").fill("Tea please");
  await page.getByRole("dialog").getByRole("button", { name: "Add test case" }).click();
  await page.getByRole("button", { name: "Evaluate revision 2" }).click();
  await expect(report(page)).toContainText("1 of 1 passed");

  // This server is not going to stop, so its answers are changed to what they are when one does.
  const note = "The server stopped after a tool that can change something was called. It was not run again, because that could repeat the change.";
  let now: object = { status: "running", waiting: true, finished_at: null };
  await page.route(/\/v1\/.*\/evaluations(\/[^/]+)?$/, async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    await route.fulfill({ response, json: Array.isArray(body) ? body.map((e: object) => ({ ...e, ...now })) : { ...body, ...now } });
  });
  const list = page.getByRole("region", { name: "Evaluations", exact: true });
  await page.reload();
  await expect(report(page)).toContainText("waiting for a server");
  await expect(report(page)).toContainText("The next one with room goes on with it by itself");
  await expect(report(page).getByRole("button", { name: "Stop" })).toBeVisible();
  await expect(list).toContainText("Waiting for a server");
  await expectAccessible(page);
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/waiting.png`, fullPage: true });

  // The page asks again by itself.
  now = { status: "interrupted", waiting: false, note };
  await expect(report(page)).toContainText(note);
  await expect(list).toContainText("Interrupted");
  await expect(report(page).getByRole("button", { name: "Stop" })).toHaveCount(0);
  await expectAccessible(page);
  if (process.env.SHOTS) {
    await page.screenshot({ path: `${process.env.SHOTS}/interrupted.png`, fullPage: true });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.screenshot({ path: `${process.env.SHOTS}/interrupted-390.png`, fullPage: true });
    now = { status: "running", waiting: true, finished_at: null };
    await page.reload();
    await expect(report(page)).toContainText("waiting for a server");
    await page.screenshot({ path: `${process.env.SHOTS}/waiting-390.png`, fullPage: true });
  }
});

test("a model scores the answer against a statement", async ({ page }) => {
  await localHarness(page);
  await saveRevision(page, 2);
  await tab(page, "Evaluations");
  await page.getByRole("button", { name: "Add test case" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Name").fill("Offers tea");
  await dialog.getByLabel("User message").fill("Tea please");
  await dialog.getByRole("button", { name: "Add check" }).click();
  await dialog.getByLabel("Kind of check").selectOption("judged");
  await dialog.getByLabel("Statement").fill("It is about tea.");
  await expect(dialog.getByText("Choose the model that judges in the Builder")).toBeVisible();
  await expectAccessible(page);
  await dialog.getByRole("button", { name: "Add test case" }).click();
  await page.getByRole("button", { name: "Evaluate revision 2" }).click();
  await expect(page.getByRole("alert")).toContainText("Choose that model in the Builder");

  await tab(page, "Builder");
  await openModule(page, "Evaluation");
  await page.getByLabel("Model that scores answers").selectOption("primary");
  await expectAccessible(page);
  await saveRevision(page, 3);
  await tab(page, "Evaluations");
  await page.getByRole("button", { name: "Evaluate revision 3" }).click();
  await expect(report(page)).toContainText("1 of 1 passed");
  await report(page).getByText("Offers tea").click();
  await expect(report(page)).toContainText("judged that this holds");
  await expect(report(page)).toContainText("Its reason: The stand-in looks for tea.");
  await expect(report(page)).toContainText("A model’s opinion, not a measurement. Asking took 49 tokens, on top of the case.");
  await expectAccessible(page);
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/report.png`, fullPage: true });
});

test("import a CSV file, copy the set, and evaluate only one of them", async ({ page }) => {
  await localHarness(page);
  await saveRevision(page, 2);
  await tab(page, "Evaluations");
  const upload = (text: string) => page.getByLabel("JSONL or CSV file").setInputFiles({ name: "cases.csv", mimeType: "text/csv", buffer: Buffer.from(text) });
  await upload("user_message,colour\nTea please,red\n");
  await expect(page.getByRole("alert")).toContainText("Nothing was imported. “colour” is not a variable of this harness");
  await upload('user_message,name,tags,contains\n"Tea, please",Tea,smoke;drinks,tea\nCake,Cake,smoke,pie\nHello,,,\n');
  await expect(page.getByRole("heading", { name: "Main" })).toBeVisible();
  await expect(page.getByRole("button", { name: /^Edit / })).toHaveCount(3);
  await page.getByLabel("Tag", { exact: true }).selectOption("drinks");
  await expect(page.getByRole("button", { name: /^Edit / })).toHaveCount(1);
  await expectAccessible(page);

  await page.getByRole("button", { name: "Copy test set" }).click();
  await page.getByRole("dialog").getByLabel("Name").fill("Main");
  await page.getByRole("dialog").getByRole("button", { name: "Copy test set" }).click();
  await expect(page.getByRole("dialog").getByRole("alert")).toContainText("already a test set called “Main”");
  await page.getByRole("dialog").getByLabel("Name").fill("Drinks");
  await expectAccessible(page);
  await page.getByRole("dialog").getByRole("button", { name: "Copy test set" }).click();
  await expect(page.getByRole("heading", { name: "Drinks" })).toBeVisible();
  for (const name of ["Cake", "Hello"]) {
    await page.getByRole("button", { name: `Remove ${name}` }).click();
    await page.getByRole("button", { name: "Remove", exact: true }).click();
    await expect(page.getByRole("button", { name: `Edit ${name}` })).toHaveCount(0);
  }
  await expect(page.getByText("Runs Drinks, 1 case.")).toBeVisible();
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/sets.png`, fullPage: true });
  await page.getByRole("button", { name: "Evaluate revision 2" }).click();
  await expect(report(page)).toContainText("1 of 1 passed");

  await page.getByRole("link", { name: "Main 3 cases" }).click();
  await page.getByRole("button", { name: "Evaluate revision 2" }).click();
  await expect(report(page)).toContainText("2 of 3 passed");
  // The other set shares no cases with this one, so it is not offered to compare with.
  await expect(report(page).getByText("compared with")).toHaveCount(0);
  await report(page).getByLabel("Tag", { exact: true }).selectOption("smoke");
  await expect(report(page)).toContainText("1 of 2 cases shown passed.");
  await expectAccessible(page);
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/setreport.png`, fullPage: true });

  await page.getByRole("link", { name: "Drinks 1 case" }).click();
  await page.getByRole("button", { name: "Remove test set" }).click();
  await page.getByRole("button", { name: "Remove", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Main" })).toBeVisible();
  await expect(page.getByRole("link", { name: /^Drinks/ })).toHaveCount(0);
});
