import type { HarnessConfig } from "@/api/client";

export const LANGUAGES = ["Python", "JavaScript", "curl"] as const;
export type Language = (typeof LANGUAGES)[number];

const EXAMPLE: Record<string, unknown> = { string: "…", number: 1, integer: 1, boolean: true, array: [], object: {} };

/** Values a call has to give: the message, and variables that are required and have no default. */
export function exampleValues(config: HarnessConfig): Record<string, unknown> {
  const needed = config.instructions.variables.filter((v) => v.required && v.default === null && v.name !== "user_message");
  return { user_message: "Hello", ...Object.fromEntries(needed.map((v) => [v.name, EXAMPLE[v.type]])) };
}

/** A complete request that runs as it is, once the key is in TYRANTERA_KEY. */
export function snippet(language: Language, url: string, values: Record<string, unknown>): string {
  const json = JSON.stringify({ values }, null, 2);
  switch (language) {
    case "Python":
      return `import os
import requests

answer = requests.post(
    "${url}",
    headers={"Authorization": f"Bearer {os.environ['TYRANTERA_KEY']}"},
    json=${indent(python({ values }))},
)
answer.raise_for_status()
run = answer.json()
print(run["output"] if run["status"] == "completed" else run["failure_message"])`;
    case "JavaScript":
      return `const answer = await fetch("${url}", {
  method: "POST",
  headers: {
    Authorization: \`Bearer \${process.env.TYRANTERA_KEY}\`,
    "Content-Type": "application/json",
  },
  body: JSON.stringify(${json.replaceAll("\n", "\n  ")}),
});
if (!answer.ok) throw new Error(await answer.text());
const run = await answer.json();
console.log(run.status === "completed" ? run.output : run.failure_message);`;
    case "curl":
      return `curl "${url}" \\
  -H "Authorization: Bearer $TYRANTERA_KEY" \\
  -H "Content-Type: application/json" \\
  -d '${json.replaceAll("'", "'\\''")}'`;
  }
}

const indent = (text: string) => text.replaceAll("\n", "\n    ");

function python(value: unknown, depth = 0): string {
  if (typeof value === "boolean") return value ? "True" : "False";
  if (value === null || typeof value !== "object") return value === null ? "None" : JSON.stringify(value);
  const inner = "    ".repeat(depth + 1);
  const entries = Array.isArray(value)
    ? value.map((v) => python(v, depth + 1))
    : Object.entries(value).map(([k, v]) => `${JSON.stringify(k)}: ${python(v, depth + 1)}`);
  const [open, close] = Array.isArray(value) ? "[]" : "{}";
  if (entries.length === 0) return `${open}${close}`;
  return `${open}\n${entries.map((e) => `${inner}${e},\n`).join("")}${"    ".repeat(depth)}${close}`;
}
