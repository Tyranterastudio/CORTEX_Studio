import { expect, test } from "vitest";
import type { HarnessConfig, Trace } from "@/api/client";
import { conditionsFrom, missingFrom, recordedVariant, type Recorded } from "./again";
import { inputFor, isRunning, newComparison } from "./compare";

const variables = [{ name: "tier", type: "string" }, { name: "limit", type: "number" }, { name: "token", type: "string", sensitive: true }] as HarnessConfig["instructions"]["variables"];
const whole: Recorded = { model: "fast", values: { user_message: "Hello", tier: "gold", limit: 3 }, withheld: [], history: [{ role: "user", text: "Earlier", altered: false }] };
const parts: Recorded = {
  model: null,
  values: { tier: "gold" },
  withheld: [{ name: "user_message", why: "altered", left: "I am [removed]" }, { name: "limit", why: "altered", left: "[removed]" }, { name: "token", why: "sensitive", left: null }],
  history: [{ role: "user", text: "Write to [removed]", altered: true }, { role: "assistant", text: "Done", altered: false }],
};

test("a run that was stored whole is sent as it was", () => {
  expect(missingFrom(whole)).toEqual([]);
  const { conditions } = conditionsFrom(whole, variables, {});
  const subject = { revision: 4, model: whole.model, name: "Run again", detail: "", json: false };
  expect(conditions && inputFor(newComparison(conditions, [subject]), subject)).toEqual({ revision: 4, model: "fast", values: whole.values, history: [{ role: "user", text: "Earlier" }] });
});

test("nothing is sent until everything that is missing was entered", () => {
  expect(missingFrom(parts).map((m) => m.label)).toEqual(["User message", "limit", "token", "Earlier message 1, from the user"]);
  expect(Object.keys(conditionsFrom(parts, variables, {}).problems)).toHaveLength(4);
  const typed = { user_message: "I am [removed]", limit: "many", token: "t0p", "history 0": "Write to ada@example.com" };
  const refused = conditionsFrom(parts, variables, typed);
  expect(refused.conditions).toBeNull();
  expect(refused.problems).toEqual({ user_message: "This is what was left of it. Enter the original.", limit: "This is not a number." });

  const { conditions } = conditionsFrom(parts, variables, { ...typed, user_message: "I am ada@example.com", limit: "5" });
  expect(conditions).toEqual({
    kind: "again",
    message: "I am ada@example.com",
    values: { tier: "gold", limit: 5, token: "t0p" },
    history: [{ role: "user", text: "Write to ada@example.com" }, { role: "assistant", text: "Done" }],
    hidden: ["token"],
    entered: true,
  });
  expect(JSON.stringify(conditions)).not.toContain("[removed]");
});

test("the recorded run stands beside the new one and is not run", () => {
  const config = { output: { format: "text" }, reliability: { failure_message: "Sorry." } } as HarnessConfig;
  const trace = { run: { id: "r1", revision: 4, steps: [], started_at: "2026-12-29T10:00:00Z", error_message: "Gone." }, content: { messages: [], output: null, request: whole }, spans: [] } as unknown as Trace;
  const recorded = recordedVariant(trace, config, "Hello");
  expect(recorded.exchange).toMatchObject({ running: false, runId: "r1", result: { output: null, failure_message: "Sorry." } });
  const comparison = newComparison({ kind: "again", message: "Hello", values: {}, history: [] }, [{ revision: 4, model: null, name: "Run again", detail: "", json: false }], [recorded]);
  expect(comparison.variants.map((v) => v.exchange.running)).toEqual([false, true]);
  expect(isRunning(comparison)).toBe(true);
});
