import { expect, test } from "vitest";
import type { Run, RunEvent } from "@/api/client";
import { applyEvents, historyOf, newExchange } from "./session";

const result = (output: string | null) =>
  ({ type: "result", run: {} as Run, recorded: true, output, failure_message: "" }) satisfies RunEvent;

test("a retry discards provisional text but keeps the failure", () => {
  const done = applyEvents(newExchange("Hi", 1), [
    { type: "delta", text: "Hmm", thinking: true },
    { type: "delta", text: "Half an ans", thinking: false },
    { type: "failure", at_ms: 5, kind: "network", model: "m", detail: "Broke.", then: "retry" },
    { type: "reset" },
    { type: "delta", text: "Whole", thinking: false },
    result("Whole"),
  ]);
  expect(done).toMatchObject({ provisional: "Whole", thinking: "", running: false });
  expect(done.steps).toHaveLength(1);
});

test("a policy's question goes away once it is decided", () => {
  const question = { type: "approval", approval_id: "a", escalated: false, policy: "p", stage: "output", detail: "Found.", reason: "", text: "Hi" } as const;
  const decision = { type: "policy", at_ms: 1, policy: "p", kind: "secret_leakage", stage: "output", severity: "high", judged_by: null, detail: "" } as const;
  const asked = applyEvents(newExchange("Hi", 1), [{ ...decision, decision: "held" }, question]);
  expect(asked.question).toEqual(question);
  const decided = applyEvents(asked, [{ ...decision, decision: "declined" }]);
  expect(decided.question).toBeNull();
  expect(decided.steps).toHaveLength(2);
});

test("only accepted responses are sent as history", () => {
  const good = applyEvents(newExchange("One", 1), [result("Two")]);
  const refused = applyEvents(newExchange("Three", 1), [result(null)]);
  expect(historyOf([good, refused, newExchange("Four", 1)])).toEqual([
    { role: "user", text: "One" },
    { role: "assistant", text: "Two" },
  ]);
});
