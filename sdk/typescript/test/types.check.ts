import type { components } from "../../../frontend/src/api/schema.gen.js";
import type { ApiError, EndedRun, PendingRun, Run, RunInput, RunStatus, StreamEvent } from "../src/index.js";

// Only compiled, never run. It fails to compile when the types here and the server's differ. CI checks
// that schema.gen.ts is what openapi.json says, and that openapi.json is what the server says.

type Server = components["schemas"];
/** Each fits the other, and neither has a field the other lacks. */
type Same<A, B> = [A, B, keyof A, keyof B] extends [B, A, keyof B, keyof A] ? true : false;
type Event<T extends StreamEvent["type"]> = Extract<StreamEvent, { type: T }>;

type Answered = Server["CallOut"];
/** The steps of a run, which only its trace shows. A call and a lookup never answer them. */
type Step = "judging" | "assembling_context" | "classifying" | "routing" | "tool_pending" | "waiting_for_approval" | "validating_output";

const same: {
  // The time is null and the status is another until a run has ended, so those two are compared below.
  run: Same<Omit<EndedRun, "status" | "duration_ms">, Omit<Answered, "status" | "duration_ms">>;
  runTime: Same<EndedRun["duration_ms"], NonNullable<Answered["duration_ms"]>>;
  pending: Same<Omit<PendingRun, "status">, Pick<Answered, "id" | "revision" | "stage">>;
  noUnknownStatus: Same<Exclude<Answered["status"], RunStatus | Step>, never>;
  noInventedStatus: Same<Exclude<RunStatus, Answered["status"] | "queued">, never>;
  runError: Same<NonNullable<EndedRun["error"]>, Server["CallError"]>;
  input: Same<{ [K in "values" | "history"]-?: NonNullable<RunInput[K]> }, Omit<Server["CallIn"], "stream" | "background">>;
  turn: Same<NonNullable<RunInput["history"]>[number], Server["CallIn"]["history"][number]>;
  started: Same<Event<"started">, Required<Server["StartedEvent"]>>;
  reset: Same<Event<"reset">, Required<Server["ResetEvent"]>>;
  delta: Same<Pick<Event<"delta">, "type" | "text">, Pick<Required<Server["DeltaEvent"]>, "type" | "text">>;
  refusal: Same<Pick<ApiError, "code" | "message">, Omit<Server["ErrorBody"], "details">>;
} = { run: true, runTime: true, pending: true, noUnknownStatus: true, noInventedStatus: true, runError: true, input: true, turn: true, started: true, reset: true, delta: true, refusal: true };

/** An output can only be read from a run that is known to have ended. */
export function output(run: Run): string | null {
  // @ts-expect-error It may still be going on.
  void run.output;
  // @ts-expect-error The same for why it failed.
  void run.failure_message;
  if (run.status === "queued" || run.status === "running") return null;
  return run.output;
}

export default same;
