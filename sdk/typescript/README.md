# Tyrantera for TypeScript

Calls a harness from your server, with an access key. It has no dependencies and needs Node 20 or later.

It is not published to npm. Build it from this repository, once and after each change:

```sh
cd frontend && npm ci              # has the TypeScript compiler
cd ../sdk/typescript && npm pack   # builds, and makes tyrantera-harness-0.1.0.tgz
```

Then, in your application, run `npm install` with the path of that file.

## Run a harness

Under **Releases**, put a revision in a stage and make an access key. The page shows the address, which
has the harness's id in it. Keep the key in an environment variable or a secret store.

```js
import { HarnessClient } from "@tyrantera/harness";

const support = new HarnessClient({
  baseUrl: process.env.TYRANTERA_URL ?? "http://localhost:8000",
  harness: process.env.HARNESS_ID ?? "",
  accessKey: process.env.TYRANTERA_KEY ?? "",
});

const run = await support.run({ values: { user_message: "Hello" } });
console.log(run.output);
```

A key is for one stage of one harness, so a client is too. Make one client for each key, and use it for
as long as your server runs. `values` also takes the harness's variables, and `history` earlier turns, as
`{ role: "user", text: "Hi" }`. A run's fields have the names that the API uses, such as `duration_ms`.

## Show the response as it comes

```js
import { HarnessClient } from "@tyrantera/harness";

const support = new HarnessClient({
  baseUrl: process.env.TYRANTERA_URL ?? "http://localhost:8000",
  harness: process.env.HARNESS_ID ?? "",
  accessKey: process.env.TYRANTERA_KEY ?? "",
});

for await (const event of support.stream({ values: { user_message: "Hello" } })) {
  if (event.type === "delta") console.log("So far:", event.provisional);
  if (event.type === "reset") console.log("That is taken back. Trying again.");
  if (event.type === "waiting") console.log("Someone has to check this first.");
  if (event.type === "result") console.log("Accepted:", event.run.output);
}
```

Text in `delta` events is provisional: a check can still fail, and then `reset` takes it back.
`event.provisional` is all that counts at that moment. Only `result` holds the accepted response.
Leaving the loop closes the connection, which stops the run.

## When it goes wrong

`run` and `stream` throw when there is no accepted response, also when the server answered 200 and the
run failed. `run.failure_message` is what the harness says to its user then. You write it under
**Reliability**, and it is empty until you do.

| Error | Meaning |
|---|---|
| `RunFailedError` | The harness ran and gave no accepted response. `run` has the rest |
| `ApiError` | The server answered with an error. It has `status`, `code`, `details`, `requestId` and `retryAfter`. Below 500, and for 503, this call ran nothing |
| `ConnectionError` | The connection failed or broke, so it is not known whether the harness ran |
| `TimeoutError` | It took longer than `timeoutMs`. The connection was closed, which stops the run |

All are a `TyranteraError`. A wrong option or an answer that is not from Tyrantera is a plain one.

```js
import { ApiError, HarnessClient, RunFailedError } from "@tyrantera/harness";

const support = new HarnessClient({
  baseUrl: process.env.TYRANTERA_URL ?? "http://localhost:8000",
  harness: process.env.HARNESS_ID ?? "",
  accessKey: process.env.TYRANTERA_KEY ?? "",
});

/** @param {string} message */
async function reply(message) {
  try {
    const run = await support.run({ values: { user_message: message } });
    return run.output;
  } catch (error) {
    if (error instanceof RunFailedError) {
      // For your log. The harness's own words are for your user.
      console.error(error.run.id, error.run.status, error.run.error?.code);
      return error.run.failure_message;
    }
    if (error instanceof ApiError) {
      console.error(error.status, error.code, error.requestId);
    }
    throw error;
  }
}

console.log(await reply("Hello"));
```

## Time

A guardrail can make a call wait up to 10 minutes for a reviewer, so a call may take 15 minutes unless
you set `timeoutMs`, for a client or for one call. Raise it for a harness that may itself run for longer
than 5. To stop a call yourself, pass `signal`, and the call throws that signal's reason.

Node's `fetch` gives up when a server is silent for 5 minutes. This client lifts that. A proxy between
your server and Tyrantera has a limit of its own.

## Trying again

A call is tried again up to twice (`maxRetries`) when that cannot run the harness a second time:

- after `rate_limited`, when the seconds the server asked for have passed and that is within `timeoutMs`
- after a 503, when Tyrantera or its database is away for a moment
- after a broken connection, only if the call has an `idempotencyKey`, and not once a stream has begun

Everything else is yours to decide, such as `too_many_runs`.

Give a call an `idempotencyKey` that belongs to what it is for. Repeating the call with it gives the same
result, with `replayed` true, and does not run the harness again. While the first call is still going on,
the second gets `call_in_progress`. The same key with other input gets `idempotency_key_reused`.
`getRun` looks up a run by its id. It also returns runs that failed, so read `status`.

```js
import { HarnessClient } from "@tyrantera/harness";

const support = new HarnessClient({
  baseUrl: process.env.TYRANTERA_URL ?? "http://localhost:8000",
  harness: process.env.HARNESS_ID ?? "",
  accessKey: process.env.TYRANTERA_KEY ?? "",
});

const order = "A7";
const call = { values: { user_message: "Hello" }, idempotencyKey: `welcome-${order}` };

const run = await support.run(call);
const again = await support.run(call);
console.log(again.id === run.id, again.replayed);

const found = await support.getRun(run.id);
console.log(found.status);
```

## Keep the key safe

The client refuses to run in a browser, where anyone could read the key. Have the browser call your
server, and your server the harness. It also refuses plain http, except to localhost, and does not follow
redirects. The key is not in its errors, and logging a client does not show it.

## Work on it

`npm test` checks the types against the API document (`frontend/openapi.json`) and runs the tests, with
every example above. `npm run lint` checks the style. `frontend/e2e/sdk.spec.ts` calls the real server.
