// Run by frontend/e2e/sdk.spec.ts against the real server, whose model is a stand-in.
import assert from "node:assert/strict";
import { test } from "node:test";
import { ApiError, HarnessClient, RunFailedError, TimeoutError } from "@tyrantera/harness";
import { example, thrown } from "./fake.mjs";

const { TYRANTERA_URL: baseUrl = "", HARNESS_ID: harness = "", TYRANTERA_KEY: accessKey = "", SLOW_KEY = "" } = process.env;
const support = new HarnessClient({ baseUrl, harness, accessKey });
const say = (/** @type {string} */ user_message) => ({ values: { user_message } });

test("run", async () => {
  const run = await support.run({ ...say("And now?"), history: [{ role: "user", text: "Hi" }, { role: "assistant", text: "Hello" }] });
  assert.equal(run.output, "Turn 2. You said: And now?");
  assert.deepEqual([run.stage, run.revision, run.input_tokens, run.output_tokens, run.replayed], ["staging", 1, 42, 7, false]);
});

test("stream, and wait for a reviewer", async () => {
  const seen = [];
  for await (const event of support.stream(say("A refund, please"))) seen.push(event);
  const types = seen.map((event) => event.type);
  assert.equal(types[0], "started");
  assert.ok(types.includes("waiting"));
  const last = seen.at(-1);
  assert.ok(last?.type === "result");
  assert.equal(last.run.output, "Turn 1. You said: A refund, please");
});

test("a run that a policy stops throws", async () => {
  const error = await thrown(support.run(say("Something forbidden")));
  assert.ok(error instanceof RunFailedError);
  assert.equal(error.run.status, "failed");
  assert.equal(error.run.output, null);
  assert.equal(error.run.failure_message, "Please call us.");
  assert.equal(error.run.error?.code, "policy_blocked");
});

test("refusals", async () => {
  const unknown = await thrown(new HarnessClient({ baseUrl, harness, accessKey: "tyr_unknown" }).run(say("Hello")));
  assert.ok(unknown instanceof ApiError);
  assert.deepEqual([unknown.status, unknown.code], [401, "unauthenticated"]);
  assert.match(unknown.requestId ?? "", /^[\da-f]{32}$/);

  // This key may start one run a minute.
  const slow = new HarnessClient({ baseUrl, harness, accessKey: SLOW_KEY, maxRetries: 0 });
  await slow.run(say("Hello"));
  const soon = await thrown(slow.run(say("Hello")));
  assert.equal(soon.code, "rate_limited");
  assert.ok(soon.retryAfter > 0 && soon.retryAfter <= 60);
});

test("a call that takes too long is stopped", async () => {
  assert.ok((await thrown(support.run({ ...say("Go on forever"), timeoutMs: 1_500 }))) instanceof TimeoutError);
});

test("a repeat gets the same answer, and the same key for other input is refused", async () => {
  const call = { ...say("Hello"), idempotencyKey: "live-1" };
  const first = await support.run(call);
  const again = await support.run(call);
  assert.deepEqual([again.id, again.output, again.replayed], [first.id, first.output, true]);
  const other = await thrown(support.run({ ...say("Something else"), idempotencyKey: "live-1" }));
  assert.deepEqual([other.status, other.code], [422, "idempotency_key_reused"]);
  const found = await support.getRun(first.id);
  assert.ok(found.status === "completed");
  assert.equal(found.output, null);
});

test("a run in the background", async () => {
  const call = { ...say("Hello"), idempotencyKey: "live-background" };
  const { id } = await support.startRun(call);
  assert.equal((await support.startRun(call)).id, id);
  const run = await support.waitForRun(id, { timeoutMs: 20_000 });
  assert.deepEqual([run.id, run.output, run.stage, run.input_tokens], [id, "Turn 1. You said: Hello", "staging", 42]);
  await support.cancelRun(id);
  const found = await support.getRun(id);
  assert.ok(found.status === "completed");
  assert.equal(found.output, run.output);
});

test("a run in the background that a policy stops, and one that is cancelled", async () => {
  // A key of its own, so that the trace list can tell these runs from the others.
  const other = new HarnessClient({ baseUrl, harness, accessKey: process.env.BACKGROUND_KEY ?? "" });
  const stopped = await other.startRun(say("Something forbidden"));
  const blocked = await thrown(other.waitForRun(stopped.id, { timeoutMs: 20_000 }));
  assert.ok(blocked instanceof RunFailedError);
  assert.deepEqual([blocked.run.failure_message, blocked.run.error?.code], ["Please call us.", "policy_blocked"]);

  const { id } = await other.startRun({ ...say("Go on forever"), timeoutMs: 10_000 });
  assert.ok((await thrown(other.waitForRun(id, { timeoutMs: 1_500 }))) instanceof TimeoutError);
  const going = await other.getRun(id);
  assert.ok(going.status === "queued" || going.status === "running");
  await other.cancelRun(id);
  await other.cancelRun(id);
  assert.equal((await thrown(other.waitForRun(id, { timeoutMs: 20_000 }))).run.status, "cancelled");

  // Another key does not find it.
  assert.equal((await thrown(support.getRun(id))).status, 404);
  assert.equal((await thrown(support.cancelRun(id))).status, 404);
});

test("the examples in the README", async () => {
  assert.deepEqual(await example("run.mjs", {}), { code: 0, output: "Turn 1. You said: Hello\n" });
  assert.deepEqual(await example("failures.mjs", {}), { code: 0, output: "Turn 1. You said: Hello\n" });
  assert.deepEqual(await example("repeat.mjs", {}), { code: 0, output: "true true\ncompleted\n" });
  assert.deepEqual(await example("background.mjs", {}), { code: 0, output: "Turn 1. You said: Hello\n" });
  const streamed = await example("stream.mjs", {});
  assert.equal(streamed.code, 0);
  assert.match(streamed.output, /Accepted: Turn 1\. You said: Hello\n$/);
});
