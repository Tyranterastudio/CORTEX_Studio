import assert from "node:assert/strict";
import { readdir, readFile } from "node:fs/promises";
import { test } from "node:test";
import { DONE, example, FAILED, fake, HARNESS, inBackground, json, KEY, RUN } from "./fake.mjs";

/** @param {string} path */
const read = async (path) => (await readFile(new URL(path, import.meta.url), "utf8")).replaceAll("\r\n", "\n");

/** @param {string} baseUrl */
const env = (baseUrl) => ({ TYRANTERA_URL: baseUrl, HARNESS_ID: HARNESS, TYRANTERA_KEY: KEY });

test("the examples in the README are the ones that are run here", async () => {
  const shown = [...(await read("../README.md")).matchAll(/```js\n(.*?)```/gs)].map((match) => match[1]);
  const files = await Promise.all((await readdir(new URL("../examples", import.meta.url))).map((name) => read(`../examples/${name}`)));
  assert.deepEqual(shown.sort(), files.sort());
});

test("run", async (t) => {
  const { baseUrl } = await fake(t, json(200, DONE));
  assert.deepEqual(await example("run.mjs", env(baseUrl)), { code: 0, output: "Hi\n" });
});

test("stream", async (t) => {
  const events = [{ type: "started", run_id: RUN }, { type: "delta", text: "Oh" }, { type: "reset" }, { type: "delta", text: "Hi" }, { type: "waiting" }, { type: "result", run: DONE }];
  const { baseUrl } = await fake(t, (_, response) => response.end(events.map((event) => `${JSON.stringify(event)}\n`).join("")));
  assert.deepEqual(await example("stream.mjs", env(baseUrl)), {
    code: 0,
    output: "So far: Oh\nThat is taken back. Trying again.\nSo far: Hi\nSomeone has to check this first.\nAccepted: Hi\n",
  });
});

test("failures", async (t) => {
  const { baseUrl } = await fake(t, json(200, FAILED));
  assert.deepEqual(await example("failures.mjs", env(baseUrl)), { code: 0, output: `${RUN} failed policy_rejection\nSorry.\n` });
});

test("background", async (t) => {
  const { baseUrl } = await fake(t, inBackground());
  assert.deepEqual(await example("background.mjs", env(baseUrl)), { code: 0, output: "Hi\n" });
  const failing = await fake(t, inBackground({ looks: 0, end: FAILED }));
  assert.deepEqual(await example("background.mjs", env(failing.baseUrl)), { code: 0, output: "failed policy_rejection\nSorry.\n" });
});

test("repeat", async (t) => {
  const { baseUrl, asked } = await fake(t, json(200, DONE), json(200, DONE, { "Idempotency-Replayed": "true" }), json(200, DONE));
  assert.deepEqual(await example("repeat.mjs", env(baseUrl)), { code: 0, output: "true true\ncompleted\n" });
  assert.deepEqual(asked.map((call) => call.headers["idempotency-key"]), ["welcome-A7", "welcome-A7", undefined]);
});
