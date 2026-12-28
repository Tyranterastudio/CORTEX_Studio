import { describe, expect, it } from "vitest";
import type { HarnessConfig, ModelSpec } from "@/api/client";
import { compactTokens, costLabel, priceRows, rate, shownParameters, usd } from "./registry";
import { parseTestValues } from "./testValues";

const parameters: HarnessConfig["models"]["bindings"][number]["parameters"] = {
  max_output_tokens: null,
  temperature: null,
  top_p: null,
  stop: [],
  seed: null,
  frequency_penalty: null,
  presence_penalty: null,
  reasoning_effort: null,
};
const spec = { parameters: ["max_output_tokens", "stop"] } as unknown as ModelSpec;

describe("shownParameters", () => {
  it("hides what the model refuses, but keeps a value that has to be cleared", () => {
    expect([...shownParameters(parameters, spec)]).toEqual(["max_output_tokens", "stop"]);
    expect(shownParameters({ ...parameters, temperature: 0 }, spec).has("temperature")).toBe(true);
  });
  it("offers everything for a model it does not know", () => {
    expect(shownParameters(parameters, undefined).size).toBe(8);
  });
});

it("never rounds a cost down to nothing", () => {
  expect(usd(0.00001)).toBe("$0.0001");
  expect(usd(0.0052)).toBe("$0.0052");
  expect(usd(1.5)).toBe("$1.50");
});

it("shows today's price and the ones that will replace it", () => {
  const flash = { input: 0.75, cached_input: 0.075, output: 3.75, above_input_tokens: 0, cache_write_minimum: 0 };
  const prices: ModelSpec["prices"] = [flash, { ...flash, from_date: "2027-01-01", input: 1.5 }];
  const rows = (today: string) => priceRows(prices, today).map(({ label, price }) => [label, price.input]);
  expect(rows("2026-12-31")).toEqual([
    ["Now", 0.75],
    ["From 2027-01-01", 1.5],
  ]);
  expect(rows("2027-01-01")).toEqual([["Now", 1.5]]);
  expect([0.075, 4].map(rate)).toEqual(["$0.075", "$4.00"]);
});

it("shortens token counts", () => {
  expect([900, 128_000, 1_000_000].map(compactTokens)).toEqual(["900", "128K", "1M"]);
});

it("parses test values by type and drops sensitive or unknown names", () => {
  const variable = { description: "", source: "request", required: true, default: null } as const;
  const { values, problems } = parseTestValues(
    [
      { ...variable, name: "count", type: "number", sensitive: false },
      { ...variable, name: "bad", type: "object", sensitive: false },
      { ...variable, name: "key", type: "string", sensitive: true },
    ],
    { count: "3", bad: "{", key: "secret", gone: "x", user_message: "12", retrieved_context: "" },
  );
  expect(values).toEqual({ count: 3, user_message: "12" });
  expect(Object.keys(problems)).toEqual(["bad"]);
});

it("an unknown cost is not shown as free", () => {
  expect([null, 0, 0.008].map(costLabel)).toEqual(["Not known", "Free, on your machine", "About $0.0080"]);
});
