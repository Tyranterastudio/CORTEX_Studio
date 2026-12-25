import { ApiError, type Issue } from "@/api/client";
import { isModule } from "./modules";

interface Detail {
  loc: (string | number)[];
  message: string;
  type: string;
}

const FRIENDLY: Record<string, string> = {
  string_pattern_mismatch: "Start with a lowercase letter, then use lowercase letters, digits or underscores.",
  string_too_short: "Fill this in.",
  int_type: "Enter a whole number.",
  int_from_float: "Enter a whole number.",
  int_parsing: "Enter a whole number.",
  float_type: "Enter a number.",
};

export function formatPath(parts: (string | number)[]): string {
  return parts.reduce<string>(
    (path, part) => (typeof part === "number" ? `${path}[${part}]` : path ? `${path}.${part}` : part),
    "",
  );
}

/** Structural errors from a refused configuration, in the same shape as the server's own issues. */
export function structuralIssues(error: unknown): Issue[] {
  if (!(error instanceof ApiError) || error.code !== "request_invalid") return [];
  if (!Array.isArray(error.details)) return [];
  return (error.details as Detail[]).flatMap(({ loc, message, type }) => {
    // Validate posts the config as the body; save nests it under "config".
    const parts = loc.slice(loc[1] === "config" ? 2 : 1);
    const module = parts[0];
    if (typeof module !== "string" || !isModule(module)) return [];
    return [
      { module, path: formatPath(parts), severity: "error" as const, code: type, message: FRIENDLY[type] ?? message },
    ];
  });
}
