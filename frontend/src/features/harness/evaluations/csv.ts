import type { CaseContent, HarnessConfig } from "@/api/client";
import { parseTestValues } from "../lib/testValues";
import type { Check } from "./cases";
import { tagsOf } from "./cases";

const CHECK_COLUMNS = ["contains", "not_contains", "equals", "judged"] as const;
const OWN_COLUMNS = ["name", "expect", "tags", ...CHECK_COLUMNS] as const;
const BUILT_IN = ["user_message", "retrieved_context"];

/**
 * One case per row, with column names in the first row: `user_message` and any variable, and
 * optionally `name`, `tags`, `expect` and one column per kind of text check.
 */
export function fromCsv(text: string, variables: HarnessConfig["instructions"]["variables"]): CaseContent[] {
  const [head, ...rows] = parseCsv(text);
  const columns = (head?.cells ?? []).map((c) => c.trim());
  if (!columns.includes("user_message")) throw new Error("The first row has to name the columns, and one of them has to be user_message.");
  const twice = columns.find((c, i) => c && columns.indexOf(c) !== i);
  if (twice) throw new Error(`There are two columns called “${twice}”.`);
  const known = new Set<string>([...OWN_COLUMNS, ...BUILT_IN, ...variables.map((v) => v.name)]);
  const unknown = columns.find((c) => !known.has(c));
  if (unknown !== undefined) throw new Error(unknown ? `“${unknown}” is not a variable of this harness, nor a column that means something here.` : "A column has no name.");
  // Left to the server, a sensitive value would be dropped here without a word.
  const secret = variables.find((v) => v.sensitive && columns.includes(v.name));
  if (secret) throw new Error(`“${secret.name}” is sensitive, so a test case cannot store a value for it.`);
  if (!rows.length) throw new Error("This file has no test cases in it.");

  return rows.map(({ line, cells }) => {
    const fail = (why: string) => new Error(`Line ${line}: ${why}`);
    if (cells.length !== columns.length) throw fail(`it has ${cells.length} cells, and the first row has ${columns.length}.`);
    const row = Object.fromEntries(columns.map((c, i) => [c, cells[i] ?? ""]));
    const message = (row.user_message ?? "").trim();
    if (!message) throw fail("user_message is empty.");
    const inputs = Object.fromEntries(Object.entries(row).filter(([c]) => BUILT_IN.includes(c) || variables.some((v) => v.name === c)));
    const { values, problems } = parseTestValues(variables, inputs);
    const [problem] = Object.entries(problems);
    if (problem) throw fail(`${problem[0]}. ${problem[1]}`);
    const expect = row.expect?.trim() || "answer";
    if (expect !== "answer" && expect !== "blocked") throw fail("expect has to be answer or blocked.");
    const checks = CHECK_COLUMNS.flatMap((kind): Check[] => {
      const cell = row[kind] ?? "";
      if (!cell.trim()) return [];
      return [kind === "judged" ? { kind, criterion: cell.trim() } : { kind, text: cell }];
    });
    return {
      name: row.name?.trim() || message.slice(0, 80),
      values: values as CaseContent["values"],
      history: [],
      expect,
      checks,
      tags: tagsOf(row.tags ?? ""),
    };
  });
}

interface Row {
  line: number;
  cells: string[];
}

/** RFC 4180, with commas, semicolons or tabs between cells, as spreadsheets write them. */
export function parseCsv(text: string): Row[] {
  const source = text.replace(/^\uFEFF/, "");
  const first = source.split(/\r?\n/, 1)[0] ?? "";
  const separator = [",", ";", "\t"].reduce((best, s) => (first.split(s).length > first.split(best).length ? s : best));
  const rows: Row[] = [];
  let line = 1;
  let row: Row = { line, cells: [] };
  let cell = "";
  let quoted = false;
  const endRow = () => {
    row.cells.push(cell);
    // A blank line is not a row.
    if (row.cells.length > 1 || cell.trim()) rows.push(row);
    cell = "";
  };
  for (let i = 0; i < source.length; i++) {
    const c = source[i];
    if (c === "\n") line++;
    if (quoted) {
      if (c !== '"') cell += c;
      else if (source[i + 1] === '"') cell += source[++i];
      else quoted = false;
    } else if (c === '"' && !cell) quoted = true;
    else if (c === separator) {
      row.cells.push(cell);
      cell = "";
    } else if (c === "\n") {
      endRow();
      row = { line, cells: [] };
    } else if (c !== "\r") cell += c;
  }
  if (quoted) throw new Error(`Line ${row.line}: a quote is never closed.`);
  endRow();
  return rows;
}
