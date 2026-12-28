import { useMemo } from "react";

const VARIABLE = /\{\{\s*([a-z][a-z0-9_]{0,63})\s*\}\}/g;

/** Well-formed variable names in `text`, for the editor to mark. The server has the final say. */
export function useVariablesIn(text: string): ReadonlySet<string> {
  const names = [...new Set([...text.matchAll(VARIABLE)].map((match) => match[1] ?? ""))].sort().join(" ");
  // The same set while the names stay the same, so typing does not reconfigure the editor.
  return useMemo(() => new Set(names.split(" ")), [names]);
}
