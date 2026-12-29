import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { expect, test, type APIResponse } from "@playwright/test";

const run = promisify(execFile);
const policy = (id: string, term: string, enforcement: string) => ({ id, kind: "prohibited_content", stage: "output", enforcement, settings: { terms: [term] } });

/** What `sdk/typescript/test/live.mjs` checks, against a harness that is made here. */
test("the TypeScript client calls a released harness", async ({ request, baseURL }) => {
  test.slow();
  const cwd = "../sdk/typescript";
  await run(process.execPath, ["../../frontend/node_modules/typescript/bin/tsc"], { cwd });

  const json = async (asked: Promise<APIResponse>) => {
    const answer = await asked;
    expect(answer.ok(), await answer.text()).toBe(true);
    return answer.json();
  };
  const post = (path: string, data: object) => json(request.post(path, { data }));
  const me = await post("/v1/auth/register", { name: "Ada", email: `ada-${crypto.randomUUID()}@example.com`, password: "correct horse battery" });
  const workspace = `/v1/workspaces/${me.workspaces[0].id}`;
  const config = {
    instructions: { system: "Be brief." },
    reliability: { failure_message: "Please call us." },
    models: { bindings: [{ id: "main", provider: "ollama", model: "llama3.2:latest" }] },
    guardrails: { policies: [policy("no-forbidden", "forbidden", "block"), policy("refunds", "refund", "escalate")] },
  };
  const { id } = await post(`${workspace}/harnesses`, { name: "Called by the client", config });
  const harness = `${workspace}/harnesses/${id}`;
  await post(`${harness}/releases`, { stage: "staging", revision: 1, replaces: null });
  const key = async (runs_per_minute: number) => (await post(`${harness}/access-keys`, { name: "Client", stage: "staging", expires_in_days: null, runs_per_minute })) as { secret: string; key: { id: string } };
  const background = await key(60);

  const env = { ...process.env, TYRANTERA_URL: baseURL, HARNESS_ID: id, TYRANTERA_KEY: (await key(60)).secret, SLOW_KEY: (await key(1)).secret, BACKGROUND_KEY: background.secret };
  const ended = run(process.execPath, ["--test", "test/live.mjs"], { cwd, env }).then(
    () => "passed",
    (error: { stdout: string }) => {
      console.log(error.stdout);
      return "failed";
    },
  );
  // One of its calls waits for a reviewer.
  await expect.poll(async () => (await json(request.get(`${workspace}/reviews`))).length, { timeout: 30_000 }).toBe(1);
  const [review] = await json(request.get(`${workspace}/reviews`));
  expect((await request.post(`${workspace}/reviews/${review.id}`, { data: { approved: true } })).status()).toBe(204);
  expect(await ended).toBe("passed");

  // The call that took too long closed its connection, and the server stopped the run.
  const called = (r: { access_key_id: string }) => r.access_key_id !== background.key.id;
  await expect.poll(async () => (await json(request.get(`${harness}/runs?outcome=unsuccessful`))).items.filter(called).map((r: { status: string }) => r.status).sort()).toEqual(["cancelled", "failed"]);
});
