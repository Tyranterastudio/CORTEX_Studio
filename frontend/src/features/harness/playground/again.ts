import type { HarnessConfig, Trace } from "@/api/client";
import { parseTestValues } from "../lib/testValues";
import { isJson, type Conditions, type Variant } from "./compare";
import { newExchange } from "./session";

export type Recorded = NonNullable<NonNullable<Trace["content"]>["request"]>;
type Variable = HarnessConfig["instructions"]["variables"][number];

/** Something a run was given that was not stored as it was, so someone has to enter it again. */
export interface Missing {
  key: string;
  label: string;
  why: Recorded["withheld"][number]["why"];
  /** What was left of it. Shown as a reminder, and never sent. */
  left: string;
}

const BUILT_IN: Record<string, string> = { user_message: "User message", retrieved_context: "Retrieved context" };
const turnKey = (index: number) => `history ${index}`;

export function missingFrom({ withheld, history }: Recorded): Missing[] {
  return [
    ...withheld.map((w) => ({
      key: w.name,
      label: BUILT_IN[w.name] ?? w.name,
      why: w.why,
      left: w.left === null ? "" : typeof w.left === "string" ? w.left : JSON.stringify(w.left, null, 2),
    })),
    ...history.flatMap((turn, index) =>
      turn.altered ? [{ key: turnKey(index), label: `Earlier message ${index + 1}, from the ${turn.role}`, why: "altered" as const, left: turn.text }] : [],
    ),
  ];
}

/** What to send, with everything that was typed in its place, or what is wrong with it. */
export function conditionsFrom(recorded: Recorded, variables: readonly Variable[], typed: Record<string, string>): { conditions: Conditions | null; problems: Record<string, string> } {
  const missing = missingFrom(recorded);
  const texts = Object.fromEntries(recorded.withheld.map((w) => [w.name, typed[w.name] ?? ""]));
  const parsed = parseTestValues(variables.map((v) => ({ ...v, sensitive: false })), texts);
  const problems = { ...parsed.problems };
  for (const { key, left } of missing) {
    const text = typed[key]?.trim();
    if (!text) problems[key] = "Enter this again.";
    else if (text === left.trim()) problems[key] = "This is what was left of it. Enter the original.";
  }
  if (Object.keys(problems).length) return { conditions: null, problems };
  const { user_message, ...values } = { ...recorded.values, ...parsed.values } as Conditions["values"] & object;
  return {
    problems,
    conditions: {
      kind: "again",
      message: typeof user_message === "string" ? user_message : "",
      values,
      history: recorded.history.map(({ role, text }, index) => ({ role, text: typed[turnKey(index)] ?? text })),
      hidden: recorded.withheld.filter((w) => w.why === "sensitive").map((w) => w.name),
      entered: missing.length > 0,
    },
  };
}

/** The stored run as the first column of a comparison. It has ended, so nothing runs for it. */
export function recordedVariant({ run, content }: Trace, config: HarnessConfig, message: string): Variant {
  const output = content?.output ?? null;
  return {
    revision: run.revision,
    model: content?.request?.model ?? null,
    name: "Recorded",
    detail: new Date(run.started_at).toLocaleString("en", { dateStyle: "medium", timeStyle: "short" }),
    json: isJson(config),
    exchange: {
      ...newExchange(message, run.revision),
      running: false,
      steps: run.steps,
      runId: run.id,
      result: { type: "result", run, recorded: true, output, failure_message: output === null ? config.reliability.failure_message : "" },
    },
  };
}
