import { expect, test } from "vitest";
import type { HarnessConfig, Run, RunEvent } from "@/api/client";
import { changeRun, changingTools, inputFor, lowest, newComparison, schemaVerdict, waitedMs, type Subject, type Variant } from "./compare";
import { applyEvents, type Step } from "./session";

const model = (id: string, json = false): Subject => ({ revision: 5, model: id, name: `Model ${id}`, detail: id, json });
const asked = { kind: "models", message: "Hi", values: { tier: "gold" }, history: [{ role: "user", text: "Earlier" }] } as const;
const compare = (...subjects: Subject[]) => newComparison({ ...asked, history: [...asked.history] }, subjects);

function finished(variant: Variant, output: string | null, run: Partial<Run>): Variant {
  const result = { type: "result", run: { steps: [], ...run } as unknown as Run, recorded: true, output, failure_message: "" } satisfies RunEvent;
  return { ...variant, exchange: applyEvents(variant.exchange, [result]) };
}

const stage = (state: string, at_ms: number) => ({ type: "stage", state, at_ms, detail: "" }) as Step;

/** Which of these runs are marked, by position. */
function marked(...runs: [output: string | null, duration_ms: number, cost_usd: number | null, steps?: Step[]][]) {
  const variants = runs.flatMap(([output, duration_ms, cost_usd, steps = []], i) =>
    compare(model(`m${i}`)).variants.map((v) => finished(v, output, { duration_ms, cost_usd, steps })),
  );
  const { fastest, cheapest } = lowest(variants);
  const at = (ids: ReadonlySet<string>) => variants.flatMap((v, i) => (ids.has(v.exchange.id) ? [i] : []));
  return { fastest: at(fastest), cheapest: at(cheapest) };
}

test("variants are sent the same thing, apart from what is compared", () => {
  const models = compare(model("a"), model("b"));
  const [a, b] = models.variants.map((v) => inputFor(models, v));
  expect(a).toEqual({ revision: 5, model: "a", values: { tier: "gold", user_message: "Hi" }, history: [{ role: "user", text: "Earlier" }] });
  expect(b).toEqual({ ...a, model: "b" });
  // A revision chooses its own model, so none is named.
  expect(inputFor(models, { ...model("a"), model: null, revision: 4 })).toEqual({ revision: 4, values: a?.values, history: a?.history });
});

test("the events of one run change only that variant", () => {
  const before = compare(model("a"), model("b"));
  const after = changeRun(before, before.variants[1]?.exchange.id ?? "", (e) => ({ ...e, provisional: "Hey" }));
  expect(after.variants.map((v) => v.exchange.provisional)).toEqual(["", "Hey"]);
  expect(after.variants[0]).toBe(before.variants[0]);
});

test("the lowest time and cost are marked, also when two share them", () => {
  expect(marked(["x", 900, 0.02], ["y", 400, 0.01], ["z", 700, 0.01])).toEqual({ fastest: [1], cheapest: [1, 2] });
  expect(marked(["x", 900, 0.02], ["y", 900, 0.02])).toEqual({ fastest: [], cheapest: [] });
});

test("nothing is marked on a number that is missing or cannot be compared", () => {
  // The unknown price could be the lowest.
  expect(marked(["x", 900, 0.02], ["y", 400, null], ["z", 500, 0.01])).toEqual({ fastest: [1], cheapest: [] });
  // An answer that was refused is not a fast or cheap answer.
  expect(marked(["x", 900, 0.02], [null, 10, 0])).toEqual({ fastest: [], cheapest: [] });
  const held = [stage("waiting_for_approval", 100), stage("completed", 4_100)];
  expect(marked(["x", 4_200, 0.02, held], ["y", 900, 0.01])).toEqual({ fastest: [], cheapest: [1] });
  const [a, b, c] = compare(model("a"), model("b"), model("c")).variants as [Variant, Variant, Variant];
  const two = [finished(a, "x", { duration_ms: 1, cost_usd: 1 }), finished(b, "y", { duration_ms: 2, cost_usd: 2 })];
  expect(lowest(two).fastest.size).toBe(1);
  expect(lowest([...two, c]).fastest.size).toBe(0);
});

test("only the time that a person took counts as waiting", () => {
  const steps = [stage("running", 0), stage("waiting_for_approval", 300), stage("running", 1_300), stage("waiting_for_approval", 1_500), stage("completed", 1_700)];
  expect(waitedMs(steps)).toBe(1_200);
  expect(waitedMs(steps.slice(0, 2))).toBe(0);
});

test("says whether an answer matched its schema only when that was checked", () => {
  const [text, json] = compare(model("a"), model("b", true)).variants as [Variant, Variant];
  const invalid = { type: "failure", at_ms: 1, kind: "output_invalid", model: "m", detail: "", then: "repair" } as Step;
  expect(schemaVerdict(finished(text, "Hi", {})).ok).toBeNull();
  expect(schemaVerdict(json).text).toBe("Not checked");
  expect(schemaVerdict(finished(json, "{}", {}))).toEqual({ text: "Yes", ok: true });
  expect(schemaVerdict(finished(json, "{}", { steps: [invalid] })).text).toBe("Yes, after a correction");
  expect(schemaVerdict(finished(json, null, { error_code: "output_invalid" }))).toEqual({ text: "No", ok: false });
  expect(schemaVerdict(finished(json, null, { error_code: "policy_blocked" })).ok).toBeNull();
});

test("names tools that change something once, and leaves out those that are off", () => {
  const config = (...items: object[]) => ({ tools: { items } }) as unknown as HarnessConfig;
  const refund = { name: "refund", effect: "consequential", enabled: true };
  expect(changingTools([config(refund, { name: "find", effect: "read", enabled: true }), config(refund, { name: "note", effect: "write", enabled: false })])).toEqual(["refund"]);
});
