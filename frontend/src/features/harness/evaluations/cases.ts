import type { CaseContent, HarnessConfig } from "@/api/client";
import { missingFrom, type Recorded } from "../playground/again";

export type Check = NonNullable<CaseContent["checks"]>[number];
export type CheckKind = Check["kind"];

export const CHECKS: Record<CheckKind, { label: string; field: string; answerOnly: boolean }> = {
  contains: { label: "Response contains", field: "Text", answerOnly: true },
  not_contains: { label: "Response does not contain", field: "Text", answerOnly: true },
  equals: { label: "Response is exactly", field: "Text", answerOnly: true },
  field_equals: { label: "JSON field is", field: "Value", answerOnly: true },
  judged: { label: "A model judges that", field: "Statement", answerOnly: true },
  tool_used: { label: "Tool was used", field: "Tool", answerOnly: false },
  tool_not_used: { label: "Tool was not used", field: "Tool", answerOnly: false },
  model_used: { label: "Model that answered", field: "Model", answerOnly: false },
  max_duration: { label: "Finished within", field: "Milliseconds", answerOnly: false },
};

/** A check while it is being typed. Everything is text until it is saved. */
export interface CheckDraft {
  id: string;
  kind: CheckKind;
  path: string;
  value: string;
}

export function draftOf(check: Check): CheckDraft {
  const draft = { id: crypto.randomUUID(), kind: check.kind, path: "", value: "" };
  switch (check.kind) {
    case "field_equals":
      return { ...draft, path: check.path, value: typeof check.value === "string" ? check.value : JSON.stringify(check.value) };
    case "tool_used":
    case "tool_not_used":
      return { ...draft, value: check.tool };
    case "model_used":
      return { ...draft, value: check.model };
    case "max_duration":
      return { ...draft, value: String(check.ms) };
    case "judged":
      return { ...draft, value: check.criterion };
    default:
      return { ...draft, value: check.text };
  }
}

/** The check, or what is missing. A JSON value is read as JSON when it parses, and as text when not. */
export function checkOf({ kind, path, value }: CheckDraft): Check | string {
  if (!value.trim()) return `Fill in the ${CHECKS[kind].field.toLowerCase()}.`;
  switch (kind) {
    case "field_equals":
      return path.trim() ? { kind, path: path.trim(), value: jsonOrText(value) } : "Name the field.";
    case "tool_used":
    case "tool_not_used":
      return { kind, tool: value.trim() };
    case "model_used":
      return { kind, model: value.trim() };
    case "max_duration": {
      const ms = Number(value);
      return Number.isInteger(ms) && ms > 0 ? { kind, ms } : "This has to be a whole number of milliseconds.";
    }
    case "judged":
      return { kind, criterion: value.trim() };
    default:
      return { kind, text: value };
  }
}

function jsonOrText(text: string): Extract<Check, { kind: "field_equals" }>["value"] {
  try {
    return JSON.parse(text) as Extract<Check, { kind: "field_equals" }>["value"];
  } catch {
    return text;
  }
}

/** Tags as they are typed: separated by commas, or by semicolons where a comma would end a cell. */
export function tagsOf(text: string): string[] {
  return [...new Set(text.split(/[,;]/).map((t) => t.trim()).filter(Boolean))];
}

export function toJsonl(cases: readonly CaseContent[]): string {
  return cases.map(({ name, tags, values, history, expect, checks }) => JSON.stringify({ name, tags, values, history, expect, checks })).join("\n") + "\n";
}

/** One case per line. The server decides whether each is valid; this only finds lines that do not parse. */
export function fromJsonl(text: string): CaseContent[] {
  const cases: CaseContent[] = [];
  text.replace(/^\uFEFF/, "").split(/\r?\n/).forEach((line, index) => {
    if (!line.trim()) return;
    try {
      cases.push(JSON.parse(line) as CaseContent);
    } catch {
      throw new Error(`Line ${index + 1} is not valid JSON.`);
    }
  });
  if (!cases.length) throw new Error("This file has no test cases in it.");
  return cases;
}

/** Turns the server's field errors into a sentence that says which case is wrong. */
export function importProblem(details: unknown): string | null {
  if (!Array.isArray(details)) return null;
  const first = details[0] as { loc?: unknown[]; message?: string } | undefined;
  const index = first?.loc?.[2];
  if (typeof index !== "number") return null;
  const field = first?.loc?.slice(3).join(".");
  return `Case ${index + 1}${field ? `, ${field}` : ""}: ${first?.message ?? "not valid"}.`;
}

/** A test case from what a run was sent, and what could not be taken over. */
export function caseFrom(recorded: Recorded, variables: HarnessConfig["instructions"]["variables"]): { start: CaseContent; notes: string[] } {
  const notes: string[] = [];
  const usable = new Set(["user_message", "retrieved_context", ...variables.filter((v) => !v.sensitive).map((v) => v.name)]);
  const kept = Object.entries(recorded.values).filter(([name]) => usable.has(name));
  const left = Object.keys(recorded.values).filter((name) => !usable.has(name));
  const altered = missingFrom(recorded).filter((m) => m.why === "altered" && usable.has(m.key)).map((m) => m.label);
  const sensitive = recorded.withheld.filter((w) => w.why === "sensitive").map((w) => w.name);
  if (altered.length) notes.push(`Enter ${altered.join(", ")} again. Part of the text was removed before it was stored.`);
  if (sensitive.length) notes.push(`Left out, because a test case cannot hold sensitive values: ${sensitive.join(", ")}.`);
  if (left.length) notes.push(`Left out, because the latest revision has no such variable or marks it as sensitive: ${left.join(", ")}.`);
  const whole = recorded.history.every((turn) => !turn.altered);
  if (!whole) notes.push("The earlier messages are left out, because parts of them were removed before they were stored.");
  const message = recorded.values.user_message;
  return {
    notes,
    start: {
      name: typeof message === "string" ? message.slice(0, 80) : "",
      values: Object.fromEntries(kept) as CaseContent["values"],
      history: whole ? recorded.history.map(({ role, text }) => ({ role, text })) : [],
      expect: "answer",
      checks: [],
      tags: [],
    },
  };
}
