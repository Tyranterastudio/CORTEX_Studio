import { describe, expect, it } from "vitest";
import type { HarnessConfig } from "@/api/client";
import { fromCsv, parseCsv } from "./csv";

const variable = (name: string, type: string, sensitive = false) => ({ name, type, sensitive }) as HarnessConfig["instructions"]["variables"][number];
const VARIABLES = [variable("orders", "number"), variable("token", "string", true)];
const read = (text: string) => fromCsv(text, VARIABLES);

describe("CSV", () => {
  it("reads quotes, line breaks in cells and either separator", () => {
    expect(parseCsv('\uFEFFa,b\r\n"x, ""y""","1\n2"\r\n\r\nz,\r\n')).toEqual([
      { line: 1, cells: ["a", "b"] },
      { line: 2, cells: ['x, "y"', "1\n2"] },
      { line: 5, cells: ["z", ""] },
    ]);
    expect(parseCsv("a;b\n1,5;2").map((r) => r.cells)).toEqual([["a", "b"], ["1,5", "2"]]);
    expect(() => parseCsv('a,b\n"x,1')).toThrow("Line 2: a quote is never closed.");
  });

  it("turns a row into a case", () => {
    const [full, short] = read("user_message,name,orders,tags,expect,contains,judged\nWhere is it?,Late,2,smoke; late,answer,sorry,It apologises.\nBye,,,,,,\n");
    expect(full).toEqual({
      name: "Late",
      values: { user_message: "Where is it?", orders: 2 },
      history: [],
      expect: "answer",
      checks: [{ kind: "contains", text: "sorry" }, { kind: "judged", criterion: "It apologises." }],
      tags: ["smoke", "late"],
    });
    expect(short).toEqual({ name: "Bye", values: { user_message: "Bye" }, history: [], expect: "answer", checks: [], tags: [] });
  });

  it.each([
    ["name\nx", "user_message"],
    ["user_message,colour\nx,red", "“colour” is not a variable"],
    ["user_message,name,name\nx,a,b", "two columns"],
    ["user_message,token\nx,abc", "sensitive"],
    ["user_message\n", "no test cases"],
    ["user_message,name\nx", "Line 2: it has 1 cells"],
    ["user_message,name\n,a", "Line 2: user_message is empty"],
    ["user_message,orders\nx,many", "Line 2: orders. This is not a number."],
    ["user_message,expect\nx,maybe", "answer or blocked"],
  ])("says what is wrong with %j", (text, problem) => {
    expect(() => read(text)).toThrow(problem);
  });
});
