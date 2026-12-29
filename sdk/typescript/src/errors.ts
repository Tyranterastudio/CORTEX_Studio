import type { Answer } from "./types.js";

/** What everything this package throws has in common. */
export class TyranteraError extends Error {
  override name = "TyranteraError";
}

/** The server answered with an error instead of a run. Below 500, and for 503, nothing ran. */
export class ApiError extends TyranteraError {
  override name = "ApiError";
  constructor(
    message: string,
    /** The HTTP status, such as 401. */
    readonly status: number,
    /** Stays the same when the message is reworded, such as `rate_limited`. */
    readonly code: string,
    readonly details: unknown,
    /** Finds this call in the server's log. */
    readonly requestId: string | undefined,
    /** Seconds to wait before trying again. */
    readonly retryAfter: number | undefined,
  ) {
    super(message);
  }
}

/** The run ended without an accepted response. */
export class RunFailedError extends TyranteraError {
  override name = "RunFailedError";
  constructor(
    /** How it ended. `run.failure_message` is meant for your user. */
    readonly run: Answer,
  ) {
    super(`The run ended as ${run.status}. ${run.error ? `${run.error.code}: ${run.error.message}` : ""}`.trim());
  }
}

/** The connection failed or broke off, so it is not known whether the harness ran. */
export class ConnectionError extends TyranteraError {
  override name = "ConnectionError";
}

/**
 * The call took longer than `timeoutMs`. Its connection was closed, which stops the run. A run in the
 * background goes on.
 */
export class TimeoutError extends TyranteraError {
  override name = "TimeoutError";
}
