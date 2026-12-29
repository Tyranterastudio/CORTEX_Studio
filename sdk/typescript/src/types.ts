// Named as the server names them. test/types.check.ts compares them with its API document.

export interface Turn {
  role: "user" | "assistant";
  text: string;
}

interface Pending<Status> {
  id: string;
  status: Status;
  revision: number;
  stage: "staging" | "production";
}

/**
 * A run in the background that has not ended. It has no output yet, so the type has none either. It is
 * two types so that ruling out both of its statuses leaves an `EndedRun`.
 */
export type PendingRun = Pending<"queued"> | Pending<"running">;

export interface EndedRun {
  id: string;
  /** Only `completed` has an output. */
  status: "completed" | "failed" | "cancelled" | "timed_out";
  revision: number;
  stage: "staging" | "production";
  /**
   * The accepted response. With a JSON output contract, it is that JSON as text. When you look up a run,
   * null unless the harness stores content or the run was in the background within the last 24 hours.
   */
  output: string | null;
  /** What the harness says to its user on failure. Empty when completed, or when it was given none. */
  failure_message: string;
  /** Why it failed. For you, not for your users. */
  error: { code: string; message: string } | null;
  /** The model reached the output limit. */
  cut_off: boolean;
  input_tokens: number | null;
  output_tokens: number | null;
  /** An estimate from list prices, if known. */
  cost_usd: number | null;
  duration_ms: number;
}

/** A run as it was looked up. Read its `status` first: only a run that has ended can have an output. */
export type Run = PendingRun | EndedRun;

export type RunStatus = Run["status"];

/** A run as a call answers it. */
export interface Answer extends EndedRun {
  /** True when this is the result of an earlier call with the same idempotency key. False after a wait. */
  replayed: boolean;
}

export interface CompletedRun extends Answer {
  status: "completed";
  output: string;
}

export type StreamEvent =
  /** The run began. */
  | { type: "started"; run_id: string }
  /** More provisional text. It can still be taken back, so never store or act on it. */
  | {
      type: "delta";
      /** What was added. */
      text: string;
      /** All that counts so far. After a `reset` it starts afresh. */
      provisional: string;
    }
  /** Throw the provisional text away. Another attempt starts. */
  | { type: "reset" }
  /** A reviewer has to decide, which can take 10 minutes. */
  | { type: "waiting" }
  /** Always the last event. Only this holds the accepted response. */
  | { type: "result"; run: CompletedRun };
