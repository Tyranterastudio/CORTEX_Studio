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

test("only accepted responses are sent as history", () => {
  const good = applyEvents(newExchange("One", 1), [result("Two")]);
  const refused = applyEvents(newExchange("Three", 1), [result(null)]);
  expect(historyOf([good, refused, newExchange("Four", 1)])).toEqual([
    { role: "user", text: "One" },
    { role: "assistant", text: "Two" },
  ]);
});
