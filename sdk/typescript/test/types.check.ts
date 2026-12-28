import type { components } from "../../../frontend/src/api/schema.gen.js";
import type { ApiError, Run, RunInput, StreamEvent } from "../src/index.js";

// Only compiled, never run. It fails to compile when the types here and the server's differ. CI checks
// that schema.gen.ts is what openapi.json says, and that openapi.json is what the server says.

type Server = components["schemas"];
/** Each fits the other, and neither has a field the other lacks. */
type Same<A, B> = [A, B, keyof A, keyof B] extends [B, A, keyof B, keyof A] ? true : false;
type Event<T extends StreamEvent["type"]> = Extract<StreamEvent, { type: T }>;

const same: {
  run: Same<Run, Server["CallOut"]>;
  runError: Same<NonNullable<Run["error"]>, Server["CallError"]>;
  input: Same<{ [K in "values" | "history"]-?: NonNullable<RunInput[K]> }, Omit<Server["CallIn"], "stream">>;
  turn: Same<NonNullable<RunInput["history"]>[number], Server["CallIn"]["history"][number]>;
  started: Same<Event<"started">, Required<Server["StartedEvent"]>>;
  reset: Same<Event<"reset">, Required<Server["ResetEvent"]>>;
  delta: Same<Pick<Event<"delta">, "type" | "text">, Pick<Required<Server["DeltaEvent"]>, "type" | "text">>;
  refusal: Same<Pick<ApiError, "code" | "message">, Omit<Server["ErrorBody"], "details">>;
} = { run: true, runError: true, input: true, turn: true, started: true, reset: true, delta: true, refusal: true };

export default same;
