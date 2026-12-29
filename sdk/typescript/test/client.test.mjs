import assert from "node:assert/strict";
import { test } from "node:test";
import { inspect } from "node:util";
import { ApiError, ConnectionError, HarnessClient, RunFailedError, TimeoutError, TyranteraError } from "@tyrantera/harness";
import { cut, DONE, FAILED, fake, HARNESS, inBackground, json, KEY, refuse, RUN, thrown } from "./fake.mjs";

const HELLO = { values: { user_message: "Hello" } };
const WHOLE = { baseUrl: "https://tyrantera.example.com", harness: HARNESS, accessKey: KEY };

/** @param {AsyncIterable<import("@tyrantera/harness").StreamEvent>} stream */
async function all(stream) {
  const events = [];
  for await (const event of stream) events.push(event);
  return events;
}

test("a run sends what the server expects and returns the accepted response", async (t) => {
  const { client, asked } = await fake(t, json(200, DONE));
  const run = await client().run({ ...HELLO, history: [{ role: "user", text: "Earlier" }] });
  assert.deepEqual(run, { ...DONE, replayed: false });
  const [call] = asked;
  assert.equal(`${call?.method} ${call?.url}`, `POST /v1/harnesses/${HARNESS}/runs`);
  assert.equal(call?.headers.authorization, `Bearer ${KEY}`);
  assert.equal(call?.headers["content-type"], "application/json");
  assert.equal(call?.headers["idempotency-key"], undefined);
  assert.deepEqual(call?.body, { ...HELLO, history: [{ role: "user", text: "Earlier" }], stream: false });
});

test("a path in the base address is kept", async (t) => {
  const { baseUrl, client, asked } = await fake(t, json(200, DONE));
  await client({ baseUrl: `${baseUrl}/ai/` }).run(HELLO);
  assert.equal(asked[0]?.url, `/ai/v1/harnesses/${HARNESS}/runs`);
});

test("a run that failed throws, although the server answers 200", async (t) => {
  const { client, asked } = await fake(t, json(200, FAILED));
  const error = await thrown(client().run({ ...HELLO, idempotencyKey: "a" }));
  assert.ok(error instanceof RunFailedError);
  assert.equal(error.run.failure_message, "Sorry.");
  assert.equal(error.message, "The run ended as failed. policy_rejection: A policy stopped it.");
  assert.equal(asked.length, 1);
});

test("a refusal says why, in fields", async (t) => {
  const details = [{ loc: ["body", "values"], message: "Not valid" }];
  const { client } = await fake(t, json(422, { error: { code: "request_invalid", message: "Not valid.", details } }, { "X-Request-Id": "abc" }));
  const error = await thrown(client().run(HELLO));
  assert.ok(error instanceof ApiError);
  assert.deepEqual([error.status, error.code, error.message, error.details, error.requestId, error.retryAfter], [422, "request_invalid", "Not valid.", details, "abc", undefined]);
});

test("an answer from something else is not taken for a run", async (t) => {
  const page = await fake(t, (_, response) => response.end("<html>"));
  assert.match((await thrown(page.client().run(HELLO))).message, /not from Tyrantera/);
  assert.match((await thrown(all(page.client().stream(HELLO)))).message, /connection ended before the result/);
  const proxy = await fake(t, (_, response) => response.writeHead(502).end("<html>"));
  const error = await thrown(proxy.client().run(HELLO));
  assert.deepEqual([error.status, error.code], [502, "http_error"]);
  assert.equal(proxy.asked.length, 1);
});

test("a redirect is reported and gets no key", async (t) => {
  const target = await fake(t, json(200, DONE));
  const { client } = await fake(t, (_, response) => response.writeHead(307, { location: target.baseUrl }).end());
  assert.match((await thrown(client().run(HELLO))).message, /answered 307.*redirects/);
  assert.equal(target.asked.length, 0);
});

test("a stream keeps provisional text apart, wherever its lines are split", async (t) => {
  const events = [
    { type: "started", run_id: RUN },
    { type: "delta", text: "Wröng 🙂", thinking: false },
    { type: "reset" },
    { type: "something_new" },
    { type: "delta", text: "H", thinking: false },
    { type: "delta", text: "i\n", thinking: false },
    { type: "waiting" },
    { type: "result", run: DONE },
  ];
  const bytes = Buffer.from(events.map((event) => `${JSON.stringify(event)}\n`).join(""));
  // Splits every line and every character of more than one byte somewhere.
  for (const size of [1, 7, bytes.length]) {
    const { client, asked } = await fake(t, async (_, response) => {
      response.socket?.setNoDelay(true);
      for (let at = 0; at < bytes.length; at += size) await new Promise((sent) => response.write(bytes.subarray(at, at + size), sent));
      response.end();
    });
    assert.deepEqual(await all(client().stream(HELLO)), [
      { type: "started", run_id: RUN },
      { type: "delta", text: "Wröng 🙂", provisional: "Wröng 🙂" },
      { type: "reset" },
      { type: "delta", text: "H", provisional: "H" },
      { type: "delta", text: "i\n", provisional: "Hi\n" },
      { type: "waiting" },
      { type: "result", run: { ...DONE, replayed: false } },
    ]);
    assert.equal(asked[0]?.body.stream, true);
  }
});

test("a stream throws when the run failed or the connection broke, and is not started again", async (t) => {
  const delta = `${JSON.stringify({ type: "delta", text: "H" })}\n`;
  const failed = await fake(t, (_, response) => response.end(`${delta}${JSON.stringify({ type: "result", run: FAILED })}\n`));
  assert.ok((await thrown(all(failed.client().stream(HELLO)))) instanceof RunFailedError);

  const half = `${delta}${JSON.stringify({ type: "result", run: DONE }).slice(0, 40)}`;
  const ended = await fake(t, (_, response) => response.end(half));
  assert.ok((await thrown(all(ended.client().stream({ ...HELLO, idempotencyKey: "a" })))) instanceof ConnectionError);
  const broken = await fake(t, (_, response) => response.write(half, () => response.destroy()));
  assert.ok((await thrown(all(broken.client().stream({ ...HELLO, idempotencyKey: "a" })))) instanceof ConnectionError);
  assert.deepEqual([ended.asked.length, broken.asked.length], [1, 1]);
});

test("leaving a stream early closes the connection, which stops the run", async (t) => {
  const { client, asked } = await fake(t, (_, response) => response.write(`${JSON.stringify({ type: "delta", text: "H" })}\n`));
  for await (const event of client().stream(HELLO)) {
    assert.equal(event.type, "delta");
    break;
  }
  await asked[0]?.closed;
});

test("time running out and aborting both close the connection", async (t) => {
  const { client, asked } = await fake(t, () => {});
  const late = await thrown(client({ timeoutMs: 100 }).run(HELLO));
  assert.ok(late instanceof TimeoutError);
  assert.match(late.message, /within 0.1 seconds/);
  assert.ok((await thrown(client().run({ ...HELLO, timeoutMs: 100, idempotencyKey: "a" }))) instanceof TimeoutError);
  assert.ok((await thrown(all(client().stream({ ...HELLO, timeoutMs: 100 })))) instanceof TimeoutError);

  const controller = new AbortController();
  const reason = new Error("The visitor left");
  setTimeout(() => controller.abort(reason), 100);
  assert.equal(await thrown(client().run({ ...HELLO, signal: controller.signal })), reason);
  assert.equal(asked.length, 4);
  await Promise.all(asked.map((call) => call.closed));

  assert.equal(await thrown(client().run({ ...HELLO, signal: controller.signal })), reason);
  assert.equal(asked.length, 4);
});

test("what never ran is tried again, after the time the server asks for", async (t) => {
  const { client, asked } = await fake(t, refuse(429, "rate_limited", { "Retry-After": "1" }), refuse(503, "database_unavailable"), json(200, DONE));
  const started = performance.now();
  assert.equal((await client().run(HELLO)).output, "Hi");
  assert.equal(asked.length, 3);
  assert.ok(performance.now() - started >= 1_900);
});

test("nothing else is tried again", async (t) => {
  for (const [status, code] of /** @type {const} */ ([[429, "too_many_runs"], [401, "unauthenticated"], [500, "internal_error"], [422, "idempotency_key_reused"]])) {
    const { client, asked } = await fake(t, refuse(status, code));
    assert.equal((await thrown(client().run({ ...HELLO, idempotencyKey: "a" }))).code, code);
    assert.equal(asked.length, 1, code);
  }
  const { client, asked } = await fake(t, cut);
  assert.ok((await thrown(client().run(HELLO))) instanceof ConnectionError);
  assert.equal(asked.length, 1);
});

test("a wait that would pass the time limit is not begun, and one can be aborted", async (t) => {
  const { client, asked } = await fake(t, refuse(429, "rate_limited", { "Retry-After": "30" }));
  const error = await thrown(client({ timeoutMs: 5_000 }).run(HELLO));
  assert.deepEqual([error.code, error.retryAfter, asked.length], ["rate_limited", 30, 1]);
  const reason = new Error("Enough");
  assert.equal(await thrown(client().run({ ...HELLO, signal: AbortSignal.any([signalIn(200, reason)]) })), reason);
  assert.equal((await thrown(client({ maxRetries: 0 }).run(HELLO))).code, "rate_limited");
  assert.equal(asked.length, 3);
});

/** @param {number} ms @param {Error} reason */
function signalIn(ms, reason) {
  const controller = new AbortController();
  setTimeout(() => controller.abort(reason), ms);
  return controller.signal;
}

test("with an idempotency key, a broken connection is tried again with the same key", async (t) => {
  // The first call can still be going on when the second arrives.
  const { client, asked } = await fake(t, cut, refuse(409, "call_in_progress"), json(200, DONE, { "Idempotency-Replayed": "true" }));
  const run = await client().run({ ...HELLO, idempotencyKey: "order-7" });
  assert.equal(run.replayed, true);
  assert.deepEqual(asked.map((call) => call.headers["idempotency-key"]), ["order-7", "order-7", "order-7"]);

  const stream = await fake(t, cut, (_, response) => response.writeHead(200, { "Idempotency-Replayed": "true" }).end(`${JSON.stringify({ type: "result", run: DONE })}\n`));
  assert.deepEqual(await all(stream.client().stream({ ...HELLO, idempotencyKey: "a" })), [{ type: "result", run: { ...DONE, replayed: true } }]);
});

test("a run can be looked up, whatever became of it", async (t) => {
  const { client, asked } = await fake(t, cut, json(200, FAILED));
  assert.deepEqual(await client().getRun(RUN), FAILED);
  assert.equal(`${asked[1]?.method} ${asked[1]?.url}`, `GET /v1/harnesses/${HARNESS}/runs/${RUN}`);
  await assert.rejects(client().getRun("../../elsewhere"), TyranteraError);
  assert.equal(asked.length, 2);
});

test("a run in the background is started, looked up and waited for, with growing pauses", async (t) => {
  /** @type {number[]} */
  const looks = [];
  const server = inBackground({ looks: 4 });
  const { client, asked } = await fake(t, (call, response) => {
    if (call.method === "GET") looks.push(performance.now());
    return server(call, response);
  });
  const started = await client().startRun({ ...HELLO, idempotencyKey: "report" });
  assert.equal(started.status, "queued");
  assert.deepEqual(asked[0]?.body, { ...HELLO, history: [], background: true });
  assert.equal((await client().getRun(started.id)).status, "running");

  const run = await client().waitForRun(started.id);
  assert.deepEqual(run, { ...DONE, id: started.id, replayed: false });
  const [first = 0, second = 0, third = 0, fourth = 0] = looks.slice(1);
  assert.equal(looks.length, 5);
  assert.ok(second - first >= 790 && third - second >= 1_190 && fourth - third >= 1_790, String(looks));
  // One that has ended needs a single look.
  await client().waitForRun(started.id);
  assert.equal(looks.length, 6);
});

test("starting in the background is always safe to try again", async (t) => {
  const server = inBackground();
  // The server starts the run, and the connection breaks before the answer.
  const lost = await fake(t, (call, response) => {
    if (lost.asked.length > 1) return server(call, response);
    return server(call, /** @type {any} */ ({ writeHead: () => ({ end: () => response.destroy() }) }));
  });
  const { id } = await lost.client().startRun(HELLO);
  const [one, two] = lost.asked.map((call) => call.headers["idempotency-key"]);
  assert.match(String(one), /^[\da-f-]{36}$/);
  assert.equal(one, two);
  assert.equal((await lost.client().waitForRun(id)).output, "Hi");

  const other = await lost.client().startRun(HELLO);
  assert.notEqual(other.id, id);
  const named = await lost.client().startRun({ ...HELLO, idempotencyKey: "a" });
  assert.equal((await lost.client().startRun({ ...HELLO, idempotencyKey: "a" })).id, named.id);
  assert.equal((await thrown(lost.client().startRun({ values: {}, idempotencyKey: "a" }))).code, "idempotency_key_reused");
});

test("waiting throws when the run failed, or its output is gone", async (t) => {
  const failed = await fake(t, inBackground({ looks: 0, end: FAILED }));
  const { id } = await failed.client().startRun(HELLO);
  const error = await thrown(failed.client().waitForRun(id));
  assert.ok(error instanceof RunFailedError);
  assert.equal(error.run.failure_message, "Sorry.");

  const old = await fake(t, json(200, { ...DONE, output: null }));
  const gone = await thrown(old.client().waitForRun(RUN));
  assert.ok(!(gone instanceof RunFailedError));
  assert.match(gone.message, /completed, but the server does not have its output/);
});

test("ending a wait does not stop the run", async (t) => {
  const { client, asked } = await fake(t, inBackground({ looks: 3 }));
  const { id } = await client().startRun(HELLO);
  const late = await thrown(client().waitForRun(id, { timeoutMs: 300 }));
  assert.ok(late instanceof TimeoutError);
  assert.match(late.message, /not ended after 0.3 seconds. It goes on/);
  const reason = new Error("Enough");
  assert.equal(await thrown(client().waitForRun(id, { signal: signalIn(200, reason) })), reason);
  assert.equal(await thrown(client().waitForRun(id, { signal: AbortSignal.abort(reason) })), reason);
  assert.ok(asked.every((call) => !call.url.endsWith("/cancel")));
  assert.equal((await client().waitForRun(id)).output, "Hi");

  // Also while the server is silent. The time limit of the client is for calls and not for the wait.
  const silent = await fake(t, () => {});
  assert.equal(await thrown(silent.client().waitForRun(RUN, { signal: signalIn(200, reason) })), reason);
  await silent.asked[0]?.closed;
});

test("a wait goes on through a restart and keeps to the pace of the key", async (t) => {
  /** @type {number[]} */
  const looks = [];
  const answers = [cut, refuse(503, "database_unavailable"), refuse(502, "bad_gateway"), refuse(429, "rate_limited", { "Retry-After": "3" }), json(200, DONE)];
  const { client } = await fake(t, (call, response) => answers[Math.min(looks.push(performance.now()), answers.length) - 1]?.(call, response));
  assert.equal((await client({ maxRetries: 0 }).waitForRun(RUN)).output, "Hi");
  assert.equal(looks.length, 5);
  assert.ok((looks[4] ?? 0) - (looks[3] ?? 0) >= 2_990);

  // A look that gets no answer is given up, and the next one tried.
  const stuck = await fake(t, () => {}, json(200, DONE));
  assert.equal((await stuck.client({ timeoutMs: 200 }).waitForRun(RUN)).output, "Hi");

  for (const [status, code] of /** @type {const} */ ([[401, "unauthenticated"], [404, "not_found"]])) {
    const { client, asked } = await fake(t, refuse(status, code));
    assert.equal((await thrown(client().waitForRun(RUN))).code, code);
    assert.equal(asked.length, 1);
  }
});

test("a wait gives up on a server that stays away", async (t) => {
  const { client, asked } = await fake(t, cut);
  // Moves the clock on by more than 2 minutes at the second look.
  const now = Date.now;
  t.after(() => (Date.now = now));
  Date.now = () => now() + (asked.length > 1 ? 121_000 : 0);
  assert.ok((await thrown(client({ maxRetries: 0 }).waitForRun(RUN))) instanceof ConnectionError);
  assert.equal(asked.length, 2);
});

test("waits of one client share the pace of its key", async (t) => {
  /** @type {number[]} */
  const looks = [];
  const { client } = await fake(t, (call, response) => {
    looks.push(performance.now());
    return json(200, looks.length > 3 ? DONE : { ...DONE, status: "running", output: null, duration_ms: null })(call, response);
  });
  const one = client();
  await Promise.all([one.waitForRun(RUN), one.waitForRun(RUN), one.waitForRun(RUN)]);
  assert.equal(looks.length, 6);
  assert.ok((looks[3] ?? 0) - (looks[0] ?? 0) >= 3_500, String(looks));
});

test("a run in the background can be cancelled, more than once", async (t) => {
  const { client, asked } = await fake(t, inBackground({ looks: 99 }));
  const { id } = await client().startRun(HELLO);
  assert.equal(await client().cancelRun(id), undefined);
  assert.equal(`${asked[1]?.method} ${asked[1]?.url}`, `POST /v1/harnesses/${HARNESS}/runs/${id}/cancel`);
  await client().cancelRun(id);
  assert.equal((await thrown(client().waitForRun(id))).run.status, "cancelled");
  assert.equal((await thrown(client().cancelRun(RUN))).status, 409);
  assert.equal((await thrown(client().cancelRun(HARNESS))).status, 404);
  await assert.rejects(client().cancelRun("../../elsewhere"), TyranteraError);

  const broken = await fake(t, cut, (_, response) => response.writeHead(204).end());
  await broken.client().cancelRun(RUN);
  assert.equal(broken.asked.length, 2);
});

test("a server may be silent for longer than Node's fetch waits, whatever connects for it", async (t) => {
  const version = Number.parseInt(process.versions.undici ?? "") >= 8 ? 2 : 1;
  const symbol = Symbol.for(`undici.globalDispatcher.${version}`);
  await fetch("data:,").then((response) => response.text());
  const all = /** @type {any} */ (globalThis);
  const before = all[symbol];
  t.after(() => (all[symbol] = before));
  // Stands in for the 5 minutes that are the default.
  all[symbol] = new before.constructor({ headersTimeout: 500, bodyTimeout: 500 });

  /** @type {import("./fake.mjs").Handler} */
  const slow = async (_, response) => {
    await new Promise((resolve) => setTimeout(resolve, 2_500));
    return json(200, DONE)(_, response);
  };
  const { baseUrl, client } = await fake(t, slow);
  const cause = (await thrown(fetch(baseUrl))).cause;
  assert.equal(cause.code, "UND_ERR_HEADERS_TIMEOUT");
  assert.equal((await client().run(HELLO)).output, "Hi");
});

test("a client refuses to be made where or how it would give the key away", (t) => {
  const make = (/** @type {object} */ options) => () => new HarnessClient({ ...WHOLE, ...options });
  for (const baseUrl of ["http://tyrantera.example.com", "http://localhost.example.com", "http://127.0.0.1.example.com", "http://10.0.0.5:8000", "ftp://localhost"]) {
    assert.throws(make({ baseUrl }), /https/, baseUrl);
  }
  for (const baseUrl of ["https://a.example", "http://localhost:8000", "http://127.0.0.1:8000", "http://[::1]:8000"]) assert.doesNotThrow(make({ baseUrl }));
  assert.throws(make({ baseUrl: "https://ada:secret@a.example" }), /password/);
  assert.throws(make({ harness: "customer-support" }), /UUID/);
  assert.throws(make({ harness: undefined }), /UUID/);
  assert.throws(make({ accessKey: undefined }), /access key/);
  assert.throws(make({ maxRetries: -1 }), /maxRetries/);

  Object.assign(globalThis, { document: {} });
  t.after(() => Reflect.deleteProperty(globalThis, "document"));
  assert.throws(make({}), /browser/);
});

test("the key is in no error and not in a logged client", async (t) => {
  const seen = [inspect(new HarnessClient(WHOLE), { depth: 9, showHidden: true }), JSON.stringify(new HarnessClient(WHOLE))];
  for (const swapped of [{ baseUrl: KEY }, { harness: KEY }, { accessKey: `${KEY}\n` }, { accessKey: `Bearer ${KEY}` }]) {
    assert.throws(() => new HarnessClient({ ...WHOLE, ...swapped }), (error) => seen.push(inspect(error, { depth: 9, showHidden: true })) > 0);
  }
  const echo = await fake(t, json(401, { error: { code: "unauthenticated", message: `Unknown: ${KEY}`, details: { key: KEY } } }), cut);
  const refused = await thrown(echo.client().run(HELLO));
  assert.equal(refused.message, "Unknown: [access key]");
  seen.push(inspect(refused, { depth: 9, showHidden: true }));
  seen.push(inspect(await thrown(echo.client().run(HELLO)), { depth: 9, showHidden: true }));
  seen.push(inspect(await thrown(echo.client({ baseUrl: "http://127.0.0.1:1" }).run(HELLO)), { depth: 9, showHidden: true }));
  for (const text of seen) assert.ok(!text.includes(KEY), text);
});

test("a time limit that cannot be kept is refused", async () => {
  for (const timeoutMs of [0, -1, Number.NaN, Infinity, 2 ** 31]) assert.match((await thrown(new HarnessClient(WHOLE).run({ timeoutMs }))).message, /timeoutMs/);
});
