// Named as the server names them. test/types.check.ts compares them with its API document.

export interface Turn {
  role: "user" | "assistant";
  text: string;
}

export type RunStatus =
  | "judging"
  | "assembling_context"
  | "classifying"
  | "routing"
  | "running"
  | "tool_pending"
  | "waiting_for_approval"
  | "validating_output"
  | "completed"
  | "failed"
  | "cancelled"
  | "timed_out";

export interface Run {
  id: string;
  /** Only `completed` has an output. */
  status: RunStatus;
  revision: number;
  stage: "staging" | "production";
  /** The accepted response. With a JSON output contract, it is that JSON as text. */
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

/** A run as a call answers it. */
export interface Answer extends Run {
  /** True when this is the result of an earlier call with the same idempotency key. */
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
