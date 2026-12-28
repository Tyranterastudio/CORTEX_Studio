import { describe, expect, it } from "vitest";
import { ApiError } from "@/api/client";
import { formatPath, structuralIssues } from "./issues";
import { diffLines } from "@/components/diffLines";
import { pageName } from "./modules";

const show = (before: string, after: string) =>
  diffLines(before, after).map((l) => ({ same: " ", added: "+", removed: "-" })[l.kind] + l.text);

describe("diffLines", () => {
  it("keeps common lines and marks the rest", () => {
    expect(show("a\nb\nc", "a\nx\nc\nd")).toEqual([" a", "-b", "+x", " c", "+d"]);
  });
  it("treats empty text as no lines", () => {
    expect(show("", "a")).toEqual(["+a"]);
    expect(show("", "")).toEqual([]);
  });
});

describe("structuralIssues", () => {
  const refused = (loc: (string | number)[], type = "int_type") =>
    new ApiError(422, "request_invalid", "", [{ loc, message: "raw", type }]);

  it("formats paths the way the server's own findings do", () => {
    expect(formatPath(["models", "bindings", 0, "model"])).toBe("models.bindings[0].model");
  });
  it("finds the module whether the config was validated or saved", () => {
    for (const loc of [["body", "limits", "max_steps"], ["body", "config", "limits", "max_steps"]]) {
      expect(structuralIssues(refused(loc))).toEqual([
        { module: "limits", path: "limits.max_steps", severity: "error", code: "int_type", message: "Enter a whole number." },
      ]);
    }
  });
  it("ignores other failures", () => {
    expect(structuralIssues(new Error("x"))).toEqual([]);
    expect(structuralIssues(refused(["body", "name"]))).toEqual([]);
  });
});

describe("pageName", () => {
  it("names each page of a harness from its address", () => {
    expect(["build", "build/limits", "build/nope", "traces", "traces/r1", "evaluations/e1", "releases"].map(pageName)).toEqual(["Builder", "Execution limits", "Builder", "Traces", "Trace", "Evaluation report", "Releases"]);
  });
});
