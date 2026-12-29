import { describe, expect, it } from "vitest";
import type { HarnessConfig } from "@/api/client";
import type { Recorded } from "../playground/again";
import { changesText } from "./bars";
import { caseFrom, checkOf, draftOf, fromJsonl, importProblem, toJsonl, type Check } from "./cases";

describe("checks", () => {
  it("survive being edited without a change", () => {
    const checks: Check[] = [
      { kind: "contains", text: " spaced " },
      { kind: "field_equals", path: "a.0", value: { b: [1, null] } },
      { kind: "field_equals", path: "a", value: "plain" },
      { kind: "tool_used", tool: "find_order" },
      { kind: "model_used", model: "qwen3" },
      { kind: "max_duration", ms: 500 },
      { kind: "judged", criterion: "It is polite." },
    ];
    expect(checks.map((c) => checkOf(draftOf(c)))).toEqual(checks);
  });

  it("say what is missing", () => {
    const draft = { id: "x", path: "", value: "" };
    expect(checkOf({ ...draft, kind: "contains" })).toBe("Fill in the text.");
    expect(checkOf({ ...draft, kind: "field_equals", value: "1" })).toBe("Name the field.");
    expect(checkOf({ ...draft, kind: "max_duration", value: "1.5" })).toContain("whole number");
  });
});

describe("JSONL", () => {
  it("reads back what it writes, without the server's own fields", () => {
    const content = { name: "A", values: { user_message: "Hi\nthere" }, history: [], expect: "answer" as const, checks: [], tags: ["smoke"] };
    const stored = { ...content, id: "1", created_at: "now" };
    expect(fromJsonl(toJsonl([stored, stored]))).toEqual([content, content]);
  });

  it("names the line that does not parse", () => {
    expect(() => fromJsonl('{"name":"a"}\r\n\r\nnope')).toThrow("Line 3");
    expect(() => fromJsonl("\n")).toThrow("no test cases");
  });

  it("names the case the server refused", () => {
    expect(importProblem([{ loc: ["body", "cases", 1, "name"], message: "Field required" }])).toBe("Case 2, name: Field required.");
    expect(importProblem(["token"])).toBeNull();
  });
});

it("a stored run becomes a case, without what was not stored whole", () => {
  const variables = [{ name: "tier" }, { name: "mail" }, { name: "secret", sensitive: true }] as HarnessConfig["instructions"]["variables"];
  const recorded: Recorded = { model: null, values: { user_message: "Hello", tier: 3, gone: "x", secret: "y" }, withheld: [], history: [{ role: "user", text: "Earlier", altered: false }] };
  const whole = caseFrom(recorded, variables);
  expect(whole.start).toEqual({ name: "Hello", values: { user_message: "Hello", tier: 3 }, history: [{ role: "user", text: "Earlier" }], expect: "answer", checks: [], tags: [] });
  expect(whole.notes).toEqual(["Left out, because the latest revision has no such variable or marks it as sensitive: gone, secret."]);

  const parts = caseFrom(
    {
      model: null,
      values: {},
      withheld: [{ name: "user_message", why: "altered", left: "I am [removed]" }, { name: "mail", why: "altered", left: "[removed]" }, { name: "secret", why: "sensitive", left: null }],
      history: [{ role: "user", text: "[removed]", altered: true }, { role: "assistant", text: "Hi", altered: false }],
    },
    variables,
  );
  expect(JSON.stringify(parts.start)).not.toContain("[removed]");
  expect(parts.start).toMatchObject({ name: "", values: {}, history: [] });
  expect(parts.notes).toHaveLength(3);
  expect(parts.notes[0]).toContain("Enter User message, mail again.");
});

it("says how a test set changed only when it did", () => {
  expect(changesText({ added: 0, changed: 0, removed: 0 })).toBeNull();
  expect(changesText({ added: 1, changed: 0, removed: 2 })).toBe("1 case added, 2 cases removed");
});
