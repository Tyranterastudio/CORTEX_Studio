import type { HarnessConfig } from "@/api/client";

type Variable = HarnessConfig["instructions"]["variables"][number];

/** Turns typed text into values. An empty field means "no value", not an empty string. */
export function parseTestValues(variables: readonly Variable[], inputs: Record<string, string>) {
  const values: Record<string, unknown> = {};
  const problems: Record<string, string> = {};
  const types = new Map(variables.filter((v) => !v.sensitive).map((v) => [v.name, v.type]));
  for (const [name, text] of Object.entries(inputs)) {
    if (text === "") continue;
    const type = types.get(name) ?? (BUILTIN.has(name) ? "string" : undefined);
    // The variable was renamed, removed or marked sensitive since this was typed.
    if (!type) continue;
    if (type === "string") {
      values[name] = text;
      continue;
    }
    try {
      values[name] = JSON.parse(text);
    } catch {
      problems[name] = type === "number" ? "This is not a number." : "This is not valid JSON.";
    }
  }
  return { values, problems };
}

const BUILTIN = new Set(["user_message", "conversation_history", "retrieved_context"]);

/** Items are separated by blank lines. */
export function splitItems(text: string): string[] {
  return text.split(/\n\s*\n/).map((item) => item.trim()).filter(Boolean);
}
