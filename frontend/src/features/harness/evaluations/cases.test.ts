import { describe, expect, it } from "vitest";
import { checkOf, draftOf, fromJsonl, importProblem, toJsonl, type Check } from "./cases";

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
