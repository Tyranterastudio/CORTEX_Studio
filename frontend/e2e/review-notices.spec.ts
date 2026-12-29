import { expect, test } from "@playwright/test";
import { expectAccessible, signUp } from "./helpers";

const ESCALATES = {
  instructions: { system: "Be brief." },
  models: { bindings: [{ id: "local", provider: "ollama", model: "llama3.2:latest" }] },
  guardrails: { policies: [{ id: "no-refunds", kind: "prohibited_content", stage: "output", enforcement: "escalate", settings: { terms: ["refund"] } }] },
};

test("reviewers are told in a chat, and an admin sees what came of it", async ({ page, browser, baseURL }) => {
  const other = await browser.newContext();
  const email = await signUp(await other.newPage(), "Grace");
  await signUp(page);
  const workspace = `/v1/workspaces/${/\/w\/([^/]+)/.exec(page.url())?.[1]}`;
  const headers = { origin: baseURL ?? "" };
  // The stand-in is also what this server takes for OpenAI, so its address is known here.
  const { model_origins } = await (await page.request.get(`${workspace}/credentials`)).json();
  const hooks = `${model_origins.openai}/hooks`;
  const name = crypto.randomUUID();

  await page.getByRole("link", { name: "Settings" }).click();
  await expect(page.getByText("Nobody is told outside the Studio.")).toBeVisible();
  await page.getByRole("button", { name: "Set up notices" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Address").fill("http://hooks.example.com/T0/secret");
  await dialog.getByRole("button", { name: "Store address" }).click();
  await expect(dialog.getByRole("alert")).toContainText("start with https://");
  await expectAccessible(page);

  // One that the service no longer has.
  await dialog.getByLabel("Address").fill(`${hooks}/gone-${name}`);
  await dialog.getByRole("button", { name: "Store address" }).click();
  await expect(page.getByText("Nothing sent yet.")).toBeVisible();
  await page.getByRole("button", { name: "Send a test" }).click();
  await expect(page.getByText(/The last message failed.*status 404/)).toBeVisible();
  await expect(page.getByRole("main")).not.toContainText(name);
  await expectAccessible(page);

  await page.getByRole("button", { name: "Replace the address for review notices" }).click();
  await dialog.getByLabel("Address").fill(`${hooks}/${name}`);
  await dialog.getByRole("button", { name: "Store address" }).click();
  await expect(page.getByText("Nothing sent yet.")).toBeVisible();

  expect((await page.request.post(`${workspace}/members`, { headers, data: { email, role: "operator" } })).ok()).toBe(true);
  const harness = await (await page.request.post(`${workspace}/harnesses`, { headers, data: { name: "Desk @everyone <!channel>", config: ESCALATES } })).json();
  const running = page.request.post(`${workspace}/harnesses/${harness.id}/runs`, { headers, data: { values: { user_message: "Can I get a refund?" } } });
  const seen = async () => (await page.request.get(`${hooks}/${name}`)).json();
  await expect.poll(async () => (await seen()).length).toBe(1);
  const said = JSON.stringify(await seen());
  expect(said).toContain("Desk @everyone &lt;!channel&gt;");
  expect(said).toContain(`${baseURL}/w/${workspace.slice(15)}/reviews`);
  expect(said).not.toContain("refund?");
  const [review] = await (await other.request.get(`${workspace}/reviews`)).json();
  await other.request.post(`${workspace}/reviews/${review.id}`, { headers, data: { approved: true } });
  await running;

  await page.reload();
  await expect(page.getByText(/The last message was delivered/)).toBeVisible();
  await page.getByRole("button", { name: "Remove the address for review notices" }).click();
  await dialog.getByRole("button", { name: "Remove" }).click();
  await expect(page.getByText("Nobody is told outside the Studio.")).toBeVisible();
  await expect(page.getByText("turned off review notices to")).toBeVisible();
  await other.close();
});

test("a server of one's own gets a key to check signatures with, shown once", async ({ page }) => {
  await signUp(page);
  await page.getByRole("link", { name: "Settings" }).click();
  await page.getByRole("button", { name: "Set up notices" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Where to send them").selectOption("own");
  await dialog.getByLabel("Address").fill("https://hooks.example.com/reviews");
  await dialog.getByRole("button", { name: "Store address" }).click();
  await expect(dialog.getByLabel("Signing key")).toHaveValue(/^whsec_/);
  await expectAccessible(page);
  await dialog.getByRole("button", { name: "I have copied it" }).click();
  await expect(page.getByText("hooks.example.com", { exact: true }).first()).toBeVisible();
  await expect(page.getByText("whsec_")).toHaveCount(0);
});
