import { describe, expect, it } from "vitest";
import { fitValue } from "./condition";
import { editableType, otherKeywords, propertiesOf, withProperties } from "./schema";

const order = {
  type: "object",
  title: "Order",
  properties: { id: { type: "string", pattern: "^o_" }, total: { type: "number" }, ref: { $ref: "#/$defs/x" } },
  required: ["id", "elsewhere"],
  $defs: { x: { type: "string" } },
};

describe("schema fields", () => {
  it("writes back exactly what it read", () => {
    expect(withProperties(order, propertiesOf(order))).toEqual(order);
  });
  it("carries a rename and a removal into required, and keeps other keywords", () => {
    const renamed = propertiesOf(order).slice(0, 1).map((p) => ({ ...p, name: "order_id" }));
    expect(withProperties(order, renamed)).toEqual({
      ...order,
      properties: { order_id: { type: "string", pattern: "^o_" } },
      required: ["order_id", "elsewhere"],
    });
  });
  it("only offers fields for what it can show in full", () => {
    expect(editableType(order)).toBe("object");
    expect(otherKeywords(order, "object")).toEqual(["title", "$defs"]);
    for (const schema of [{ $ref: "#" }, { type: ["string", "null"] }, { type: "array" }, { type: "string", enum: ["a, b"] }, { type: "string", enum: [1] }, { type: "object", properties: { a: true } }]) {
      expect(editableType(schema)).toBeNull();
    }
  });
  it("handles a field named __proto__ as an ordinary field", () => {
    const next = withProperties({ type: "object" }, [{ name: "__proto__", schema: { type: "string" }, required: false }]);
    expect(propertiesOf(next).map((p) => p.name)).toEqual(["__proto__"]);
  });
});

describe("fitValue", () => {
  it("keeps values that fit and replaces those that do not", () => {
    expect(fitValue("gold", "equals", "string")).toBe("gold");
    expect(fitValue("gold", "in", "string")).toEqual(["gold"]);
    expect(fitValue(["gold"], "equals", "string")).toBe("");
    expect(fitValue("gold", "greater_than", "number")).toBe(0);
    expect(fitValue(["a"], "in", "number")).toEqual([]);
  });
});
