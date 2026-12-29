import { setTimeout as sleep } from "node:timers/promises";
import { ApiError, ConnectionError, RunFailedError, TimeoutError, TyranteraError } from "./errors.js";
import type { Answer, CompletedRun, EndedRun, Run, StreamEvent, Turn } from "./types.js";

export interface HarnessClientOptions {
  /** Where Tyrantera is, such as `https://tyrantera.example.com`. Plain http only for localhost. */
  baseUrl: string;
  /** The id of the harness that the access key is for. */
  harness: string;
  /** Made under Releases. It also decides the stage, so there is no option for that. */
  accessKey: string;
  /** The longest a call may take, with its retries. 15 minutes, since a reviewer has 10 to answer. */
  timeoutMs?: number | undefined;
  /** How often to try again when that cannot run the harness twice. 2 unless set. */
  maxRetries?: number | undefined;
}

export interface CallOptions {
  /** Aborting closes the connection, which stops the run. The call throws the signal's reason. */
  signal?: AbortSignal | undefined;
  timeoutMs?: number | undefined;
}

export interface RunInput extends CallOptions {
  /** Variables of the harness, and `user_message`. */
  values?: Record<string, unknown> | undefined;
  /** Earlier turns, oldest first. */
  history?: Turn[] | undefined;
  /** A name for this call that no other has. Repeating the call with it gives the same result. */
  idempotencyKey?: string | undefined;
}

export interface WaitOptions {
  /** Aborting ends the wait and not the run. The call throws the signal's reason. */
  signal?: AbortSignal | undefined;
  /** The longest to wait. Without it, the wait lasts until the run has ended. */
  timeoutMs?: number | undefined;
}

const TIMEOUT_MS = 15 * 60_000;
/** The longest that one look at a run may take while waiting for it. */
const LOOK_MS = 30_000;
/** Pauses between looks grow from the first to the longest. */
const FIRST_PAUSE_MS = 1_000;
const LONGEST_PAUSE_MS = 10_000;
/** A key may look 60 times a minute, so the waits of one client share a little less than that. */
const PACE_MS = 1_200;
/** How long a wait puts up with a server that is away, such as while it restarts. */
const OUTAGE_MS = 2 * 60_000;
/** Timers cannot wait longer, and would fire at once. */
const LONGEST_MS = 2 ** 31 - 1;
const ID = /^[\da-f]{8}(-[\da-f]{4}){3}-[\da-f]{12}$/i;

/** Runs one stage of one harness, which is what an access key is for. */
export class HarnessClient {
  readonly #runs: string;
  // Private, so that logging the client does not show it.
  readonly #accessKey: string;
  readonly #timeoutMs: number;
  readonly #maxRetries: number;
  /** How many runs are being waited for. */
  #waits = 0;

  // What is wrong with an option is said without its value, which could be the key in the wrong place.
  constructor({ baseUrl, harness, accessKey, timeoutMs = TIMEOUT_MS, maxRetries = 2 }: HarnessClientOptions) {
    if ("document" in globalThis) {
      throw new TyranteraError("Do not use an access key in a browser, where anyone can read it. Call your own server, and the harness from there.");
    }
    if (!/^tyr_[\w-]+$/.test(accessKey)) throw new TyranteraError("accessKey is not an access key. One starts with tyr_ and has no spaces.");
    if (!ID.test(harness)) throw new TyranteraError("harness is not the id of a harness, which is a UUID.");
    if (!Number.isInteger(maxRetries) || maxRetries < 0) throw new TyranteraError("maxRetries has to be 0 or a higher whole number.");
    this.#runs = `${address(baseUrl)}/v1/harnesses/${harness}/runs`;
    this.#accessKey = accessKey;
    this.#timeoutMs = timeoutMs;
    this.#maxRetries = maxRetries;
  }

  /** Run the harness and wait for the accepted response. Throws `RunFailedError` when there is none. */
  async run(input: RunInput): Promise<CompletedRun> {
    const limit = new Limit(input, this.#timeoutMs);
    try {
      return await this.#send(limit, this.#call(input, { stream: false }), async (response) => accepted(parse(await response.text()), response));
    } finally {
      limit.done();
    }
  }

  /**
   * Run the harness and get events as they come. The last one is the result. Throws `RunFailedError`
   * instead when there is none. Leaving the loop early stops the run.
   */
  async *stream(input: RunInput): AsyncGenerator<StreamEvent, void, undefined> {
    const limit = new Limit(input, this.#timeoutMs);
    try {
      const response = await this.#send(limit, this.#call(input, { stream: true }), async (response) => response);
      let provisional = "";
      for await (const line of lines(response)) {
        const event = parse(line) as { type: string; run_id: string; text: string; run: unknown };
        if (event.type === "result") return yield { type: "result", run: accepted(event.run, response) };
        if (event.type === "started") yield { type: "started", run_id: event.run_id };
        if (event.type === "waiting") yield { type: "waiting" };
        if (event.type === "delta") {
          provisional += event.text;
          yield { type: "delta", text: event.text, provisional };
        }
        if (event.type === "reset") {
          provisional = "";
          yield { type: "reset" };
        }
      }
      throw new ConnectionError("The connection ended before the result.");
    } catch (cause) {
      throw limit.explain(cause);
    } finally {
      limit.done();
    }
  }

  /**
   * Start a run in the background and return at once. It goes on when this process ends or the server
   * restarts. A broken connection is always tried again, under an idempotency key that is made up if
   * you give none. Aborting does not stop a run that has begun.
   */
  async startRun(input: RunInput): Promise<Run> {
    const limit = new Limit(input, this.#timeoutMs);
    try {
      const call = this.#call({ ...input, idempotencyKey: input.idempotencyKey ?? crypto.randomUUID() }, { background: true });
      return await this.#send(limit, call, async (response) => known(parse(await response.text())));
    } finally {
      limit.done();
    }
  }

  /**
   * Wait until a run in the background has ended, and return its accepted response. Throws
   * `RunFailedError` when there is none. Aborting the wait, or its `timeoutMs`, does not stop the run:
   * you can wait again, or call `cancelRun`.
   */
  async waitForRun(id: string, options: WaitOptions = {}): Promise<CompletedRun> {
    const limit = new Limit(options, undefined, (seconds) => `The run had not ended after ${seconds} seconds. It goes on, and you can wait for it again.`);
    this.#waits++;
    let pause = FIRST_PAUSE_MS;
    let away: number | undefined;
    try {
      for (;;) {
        let asked = 0;
        const run = await this.getRun(id, { signal: limit.signal, timeoutMs: Math.min(LOOK_MS, this.#timeoutMs) }).catch((error: unknown) => {
          if (limit.signal.aborted) throw limit.signal.reason;
          if (error instanceof ApiError && error.status === 429 && error.retryAfter !== undefined) {
            asked = error.retryAfter * 1000;
            return undefined;
          }
          const passing = error instanceof ConnectionError || error instanceof TimeoutError || (error instanceof ApiError && error.status >= 500);
          away ??= Date.now();
          if (!passing || Date.now() - away > OUTAGE_MS) throw error;
          return undefined;
        });
        if (run) away = undefined;
        if (run && hasEnded(run)) {
          if (run.status === "completed" && run.output === null) throw new TyranteraError("The run completed, but the server does not have its output any more.");
          return completed({ ...run, replayed: false });
        }
        await limit.pause(Math.max(pause * (0.8 + Math.random() / 5), this.#waits * PACE_MS, asked));
        pause = Math.min(pause * 1.5, LONGEST_PAUSE_MS);
      }
    } finally {
      this.#waits--;
      limit.done();
    }
  }

  /** Stop a run in the background. Doing it twice does no harm, and a run that has ended stays as it is. */
  async cancelRun(id: string, options: CallOptions = {}): Promise<void> {
    const limit = new Limit(options, this.#timeoutMs);
    try {
      await this.#send(limit, { url: this.#run(id, "/cancel"), method: "POST", repeatable: true }, (response) => response.text());
    } finally {
      limit.done();
    }
  }

  /**
   * Look up a run that this key started. A run that failed is returned too, and so is one in the background
   * that has not ended, so read its `status`.
   */
  async getRun(id: string, options: CallOptions = {}): Promise<Run> {
    const limit = new Limit(options, this.#timeoutMs);
    try {
      return await this.#send(limit, { url: this.#run(id), method: "GET", repeatable: true }, async (response) => known(parse(await response.text())));
    } finally {
      limit.done();
    }
  }

  #run(id: string, action = ""): string {
    if (!ID.test(id)) throw new TyranteraError("This is not the id of a run, which is a UUID.");
    return `${this.#runs}/${id}${action}`;
  }

  #call({ values = {}, history = [], idempotencyKey }: RunInput, how: { stream: boolean } | { background: true }): Call {
    const headers: Record<string, string> = { "Content-Type": "application/json" };
    if (idempotencyKey !== undefined) headers["Idempotency-Key"] = idempotencyKey;
    return { url: this.#runs, method: "POST", headers, body: JSON.stringify({ values, history, ...how }), repeatable: idempotencyKey !== undefined };
  }

  async #send<T>(limit: Limit, { url, repeatable, ...call }: Call, read: (response: Response) => Promise<T>): Promise<T> {
    const headers = new Headers({ ...call.headers, Authorization: `Bearer ${this.#accessKey}` });
    // A redirect is reported and not followed, since it could lead the key elsewhere.
    const init = { ...call, headers, redirect: "manual", signal: limit.signal, dispatcher: patient } as unknown as RequestInit;
    for (let attempt = 0; ; attempt++) {
      let problem: unknown;
      let again: boolean;
      let wait = 2 ** attempt * (0.5 + Math.random() / 2);
      try {
        limit.signal.throwIfAborted();
        const response = await fetch(url, init);
        if (response.ok) return await read(response);
        const refused = refusal(response, (await response.text()).replaceAll(this.#accessKey, "[access key]"));
        // None of these ran anything. `call_in_progress` can be this very call, before its connection broke.
        again = refused.status === 503 || (refused.status === 429 && refused.retryAfter !== undefined) || refused.code === "call_in_progress";
        wait = refused.retryAfter ?? wait;
        problem = refused;
      } catch (cause) {
        problem = limit.explain(cause);
        again = repeatable && problem instanceof ConnectionError;
      }
      if (!again || attempt >= this.#maxRetries || wait * 1000 >= limit.left()) throw problem;
      await limit.pause(wait * 1000);
    }
  }
}

interface Call {
  url: string;
  method: string;
  headers?: Record<string, string>;
  body?: string;
  /** Whether doing it twice does no harm. */
  repeatable: boolean;
}

/** Ends a call when its time is up or its caller aborts it. */
class Limit {
  readonly #controller = new AbortController();
  readonly #caller: AbortSignal | undefined;
  readonly #timer: NodeJS.Timeout | undefined;
  readonly #ends: number;

  constructor(
    { signal, timeoutMs }: CallOptions,
    standard: number | undefined,
    late = (seconds: number) => `There was no result within ${seconds} seconds, so the connection was closed.`,
  ) {
    const most = timeoutMs ?? standard;
    if (most !== undefined && !(most > 0 && most <= LONGEST_MS)) throw new TyranteraError(`timeoutMs has to be above 0 and at most ${LONGEST_MS}.`);
    this.#ends = Date.now() + (most ?? Infinity);
    if (most !== undefined) this.#timer = setTimeout(() => this.#controller.abort(new TimeoutError(late(most / 1000))), most);
    this.#caller = signal;
    if (signal?.aborted) this.#pass();
    signal?.addEventListener("abort", this.#pass);
  }

  readonly #pass = () => this.#controller.abort(this.#caller?.reason);

  get signal(): AbortSignal {
    return this.#controller.signal;
  }

  left(): number {
    return this.#ends - Date.now();
  }

  /** Throws as soon as the call has to end. */
  async pause(ms: number): Promise<void> {
    await sleep(Math.min(ms, LONGEST_MS), undefined, { signal: this.signal }).catch((cause: unknown) => {
      throw this.explain(cause);
    });
  }

  /** What to throw for what went wrong. */
  explain(cause: unknown): unknown {
    if (cause instanceof TyranteraError) return cause;
    if (this.signal.aborted) return this.signal.reason;
    return new ConnectionError("The connection to Tyrantera failed.", { cause });
  }

  done(): void {
    clearTimeout(this.#timer);
    this.#caller?.removeEventListener("abort", this.#pass);
  }
}

/**
 * Node's fetch gives up when a server is silent for 5 minutes, and a reviewer has 10. This lifts that
 * through whatever connects for fetch now, such as a proxy that was set up. Other platforms ignore it.
 */
const patient = {
  dispatch(options: object, handler: object): boolean {
    const version = Number.parseInt(process.versions.undici ?? "") >= 8 ? 2 : 1;
    const current = (globalThis as Record<symbol, unknown>)[Symbol.for(`undici.globalDispatcher.${version}`)] as typeof patient;
    return current.dispatch({ ...options, headersTimeout: 0, bodyTimeout: 0 }, handler);
  },
};

function address(baseUrl: string): string {
  if (!URL.canParse(baseUrl)) throw new TyranteraError("baseUrl is not an address. It looks like https://tyrantera.example.com.");
  const { protocol, hostname, origin, pathname, username, password } = new URL(baseUrl);
  const local = hostname === "localhost" || hostname === "[::1]" || /^127(\.\d+){3}$/.test(hostname);
  if (protocol !== "https:" && !(protocol === "http:" && local)) {
    throw new TyranteraError("baseUrl has to start with https://, or the access key could be read on its way. Only localhost may use http://.");
  }
  if (username || password) throw new TyranteraError("baseUrl may not hold a user name or a password.");
  return origin + pathname.replace(/\/+$/, "");
}

async function* lines(response: Response): AsyncGenerator<string> {
  let rest = "";
  for await (const text of (response.body ?? new ReadableStream()).pipeThrough(new TextDecoderStream())) {
    const parts = (rest + text).split("\n");
    rest = parts.pop() ?? "";
    yield* parts;
  }
}

const foreign = () => new TyranteraError("This answer is not from Tyrantera. Check baseUrl.");

function parse(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    throw foreign();
  }
}

function known(run: unknown): Run {
  if (typeof (run as Run | null)?.status !== "string") throw foreign();
  return run as Run;
}

const ENDED: readonly string[] = ["completed", "failed", "cancelled", "timed_out"] satisfies EndedRun["status"][];

function hasEnded(run: Run): run is EndedRun {
  return ENDED.includes(run.status);
}

function accepted(answer: unknown, response: Response): CompletedRun {
  return completed({ ...(known(answer) as EndedRun), replayed: response.headers.get("Idempotency-Replayed") === "true" });
}

function completed(run: Answer): CompletedRun {
  if (run.status !== "completed" || run.output === null) throw new RunFailedError(run);
  return run as CompletedRun;
}

function refusal(response: Response, text: string): ApiError {
  const { status, headers } = response;
  let error: { code: string; message: string; details?: unknown } = {
    code: "http_error",
    message: `The server answered ${status}.${status < 400 ? " Set baseUrl to the address that it redirects to." : ""}`,
  };
  try {
    const given = JSON.parse(text).error;
    if (typeof given?.code === "string" && typeof given.message === "string") error = given;
  } catch {
    // From something in front of Tyrantera, such as a proxy. The status has to do.
  }
  const after = headers.get("Retry-After");
  const seconds = after?.trim() ? Number(after) : Number.NaN;
  return new ApiError(error.message, status, error.code, error.details ?? null, headers.get("X-Request-Id") ?? undefined, seconds >= 0 ? seconds : undefined);
}
