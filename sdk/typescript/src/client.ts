import { setTimeout as sleep } from "node:timers/promises";
import { ApiError, ConnectionError, RunFailedError, TimeoutError, TyranteraError } from "./errors.js";
import type { Answer, CompletedRun, Run, StreamEvent, Turn } from "./types.js";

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

const TIMEOUT_MS = 15 * 60_000;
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
      return await this.#send(limit, this.#call(input, false), async (response) => accepted(parse(await response.text()), response));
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
      const response = await this.#send(limit, this.#call(input, true), async (response) => response);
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

  /** Look up a run that this key started. A run that failed is returned too, so read its `status`. */
  async getRun(id: string, options: CallOptions = {}): Promise<Run> {
    if (!ID.test(id)) throw new TyranteraError("This is not the id of a run, which is a UUID.");
    const limit = new Limit(options, this.#timeoutMs);
    try {
      return await this.#send(limit, { url: `${this.#runs}/${id}`, method: "GET", repeatable: true }, async (response) => known(parse(await response.text())));
    } finally {
      limit.done();
    }
  }

  #call({ values = {}, history = [], idempotencyKey }: RunInput, stream: boolean): Call {
    const headers: Record<string, string> = { "Content-Type": "application/json" };
    if (idempotencyKey !== undefined) headers["Idempotency-Key"] = idempotencyKey;
    return { url: this.#runs, method: "POST", headers, body: JSON.stringify({ values, history, stream }), repeatable: idempotencyKey !== undefined };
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
      await sleep(wait * 1000, undefined, { signal: limit.signal }).catch((cause: unknown) => {
        throw limit.explain(cause);
      });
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
  readonly #timer: NodeJS.Timeout;
  readonly #ends: number;

  constructor({ signal, timeoutMs }: CallOptions, standard: number) {
    const most = timeoutMs ?? standard;
    if (!(most > 0 && most <= LONGEST_MS)) throw new TyranteraError(`timeoutMs has to be above 0 and at most ${LONGEST_MS}.`);
    this.#ends = Date.now() + most;
    this.#timer = setTimeout(() => {
      this.#controller.abort(new TimeoutError(`There was no result within ${most / 1000} seconds, so the connection was closed.`));
    }, most);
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

function accepted(answer: unknown, response: Response): CompletedRun {
  const run: Answer = { ...known(answer), replayed: response.headers.get("Idempotency-Replayed") === "true" };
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
