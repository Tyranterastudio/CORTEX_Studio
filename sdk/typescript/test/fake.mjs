import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import { once } from "node:events";
import { createServer } from "node:http";
import { fileURLToPath } from "node:url";
import { HarnessClient } from "@tyrantera/harness";

export const KEY = "tyr_test-key_0123456789";
export const HARNESS = "0b0e6a53-7d4c-4a30-9d2f-5c1f3a5b7e11";
export const RUN = "6f1c2a90-1111-4222-8333-444455556666";

/** @type {import("@tyrantera/harness").EndedRun} */
export const DONE = {
  id: RUN, status: "completed", revision: 2, stage: "production", output: "Hi", failure_message: "", error: null,
  cut_off: false, input_tokens: 42, output_tokens: 7, cost_usd: null, duration_ms: 12,
};
/** @type {import("@tyrantera/harness").EndedRun} */
export const FAILED = { ...DONE, status: "failed", output: null, failure_message: "Sorry.", error: { code: "policy_rejection", message: "A policy stopped it." } };

/**
 * @typedef {{ method: string, url: string, headers: import("node:http").IncomingHttpHeaders, body: any, closed: Promise<unknown> }} Asked
 * @typedef {(asked: Asked, response: import("node:http").ServerResponse) => unknown} Handler
 */

/**
 * A server that answers each request with the next handler, and the last one from then on.
 * @param {import("node:test").TestContext} t
 * @param {Handler[]} handlers
 */
export async function fake(t, ...handlers) {
  /** @type {Asked[]} */
  const asked = [];
  const server = createServer(async (request, response) => {
    let text = "";
    for await (const chunk of request) text += chunk;
    const got = { method: request.method ?? "", url: request.url ?? "", headers: request.headers, body: text && JSON.parse(text), closed: once(response, "close") };
    asked.push(got);
    await handlers[Math.min(asked.length, handlers.length) - 1]?.(got, response);
  });
  await once(server.listen(0, "127.0.0.1"), "listening");
  t.after(() => {
    server.closeAllConnections();
    server.close();
  });
  const baseUrl = `http://127.0.0.1:${/** @type {import("node:net").AddressInfo} */ (server.address()).port}`;
  /** @param {Partial<import("@tyrantera/harness").HarnessClientOptions>} [options] */
  const client = (options) => new HarnessClient({ baseUrl, harness: HARNESS, accessKey: KEY, ...options });
  return { asked, baseUrl, client };
}

/** @type {(status: number, body: unknown, headers?: Record<string, string>) => Handler} */
export const json = (status, body, headers) => (_, response) => response.writeHead(status, { "content-type": "application/json", ...headers }).end(JSON.stringify(body));

/** @type {(status: number, code: string, headers?: Record<string, string>) => Handler} */
export const refuse = (status, code, headers) => json(status, { error: { code, message: `Refused: ${code}`, details: null } }, headers);

/** What the server says about a run in the background before it has ended. */
const PENDING = { ...DONE, output: null, input_tokens: null, output_tokens: null, duration_ms: null };

/**
 * Runs in the background, as the server does them. One is queued when it starts, running at the first
 * look, and ends as `end` says at the look after `looks` others.
 * @param {{ looks?: number, end?: import("@tyrantera/harness").Run }} [options]
 * @returns {Handler}
 */
export function inBackground({ looks = 1, end = DONE } = {}) {
  /** @type {Map<string, { looked: number, answer: { id: string, status: string } }>} */
  const runs = new Map();
  /** @type {Map<unknown, { id: string, body: string }>} */
  const names = new Map();
  return (asked, response) => {
    const [id = "", action] = asked.url.split("/runs/")[1]?.split("/") ?? [];
    if (!id) {
      if (asked.body.background !== true || "stream" in asked.body) return refuse(422, "request_invalid")(asked, response);
      const name = asked.headers["idempotency-key"];
      const body = JSON.stringify(asked.body);
      const before = name && names.get(name);
      if (before && before.body !== body) return refuse(422, "idempotency_key_reused")(asked, response);
      if (before) return json(202, runs.get(before.id)?.answer, { "Idempotency-Replayed": "true" })(asked, response);
      const answer = { ...PENDING, id: randomUUID(), status: "queued" };
      runs.set(answer.id, { looked: 0, answer });
      if (name) names.set(name, { id: answer.id, body });
      return json(202, answer)(asked, response);
    }
    if (id === RUN && action) return refuse(409, "not_in_background")(asked, response);
    const run = runs.get(id);
    if (!run) return refuse(404, "not_found")(asked, response);
    const pending = run.answer.status === "queued" || run.answer.status === "running";
    if (action === "cancel") {
      if (pending) run.answer = { ...FAILED, id, status: "cancelled" };
    } else if (pending) {
      run.answer = run.looked++ < looks ? { ...PENDING, id, status: "running" } : { ...end, id };
    }
    return json(200, run.answer)(asked, response);
  };
}

/** @type {Handler} */
export const cut = (_, response) => response.destroy();

/**
 * @param {string} name
 * @param {Record<string, string>} env
 */
export async function example(name, env) {
  // Playwright sets FORCE_COLOR, which would put colour codes in the output.
  const plain = { ...process.env };
  delete plain.FORCE_COLOR;
  const child = spawn(process.execPath, [fileURLToPath(new URL(`../examples/${name}`, import.meta.url))], { env: { ...plain, ...env } });
  let output = "";
  for (const stream of [child.stdout, child.stderr]) stream.on("data", (data) => (output += data));
  const [code] = await once(child, "close");
  return { code, output };
}

/** @param {Promise<unknown>} promise @returns {Promise<any>} */
export const thrown = async (promise) => {
  const settled = await promise.then(() => null, (error) => ({ error }));
  return settled ? settled.error : assert.fail("it did not throw");
};
