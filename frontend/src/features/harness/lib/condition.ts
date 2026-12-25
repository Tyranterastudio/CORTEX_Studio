import type { HarnessConfig } from "@/api/client";

type Variable = HarnessConfig["instructions"]["variables"][number];
export type Condition = HarnessConfig["instructions"]["conditional"][number]["when"];

export const OPERATORS = [
  ["equals", "Equal to"],
  ["not_equals", "Not equal to"],
  ["in", "One of"],
  ["greater_than", "Greater than"],
  ["less_than", "Less than"],
] as const;

const EMPTY: Record<Variable["type"], unknown> = { string: "", number: 0, boolean: true, object: {}, array: [] };

function hasType(value: unknown, type: Variable["type"]): boolean {
  if (type === "array") return Array.isArray(value);
  if (type === "object") return typeof value === "object" && value !== null && !Array.isArray(value);
  return typeof value === type;
}

export function operatorsFor(type: Variable["type"] | undefined, current: Condition["operator"]) {
  return OPERATORS.filter(([key]) => key === current || !type || type === "number" || !key.endsWith("_than"));
}

/** Keeps the value when it still fits the variable and operator, otherwise starts a new one. */
export function fitValue(value: unknown, operator: Condition["operator"], type: Variable["type"]): unknown {
  if (operator !== "in") return hasType(value, type) ? value : EMPTY[type];
  if (Array.isArray(value) && value.every((v) => hasType(v, type))) return value;
  return hasType(value, type) && value !== "" ? [value] : [];
}

export function newCondition(variable: Variable): Condition {
  return { variable: variable.name, operator: "equals", value: EMPTY[variable.type] };
}
