import type { HarnessConfig, Module } from "@/api/client";

/** The five questions a harness answers. Each has its own wire colour throughout the Studio. */
export type Group = "sees" | "behaves" | "allowed" | "fails" | "proof";

export const GROUPS: { id: Group; label: string }[] = [
  { id: "sees", label: "What it sees" },
  { id: "behaves", label: "How it behaves" },
  { id: "allowed", label: "What it may do" },
  { id: "fails", label: "When things fail" },
  { id: "proof", label: "How you know" },
];

export interface ModuleInfo {
  id: Module;
  group: Group;
  label: string;
  purpose: string;
}

export const MODULES: ModuleInfo[] = [
  { id: "instructions", group: "sees", label: "Instructions", purpose: "The prompts sent with every request, and the variables they use." },
  { id: "context", group: "sees", label: "Context", purpose: "What is added to the prompt, in what order, and what is cut first when space runs out." },
  { id: "models", group: "behaves", label: "Models and routing", purpose: "Which models can answer, and how one is chosen." },
  { id: "behaviour", group: "behaves", label: "Behaviour", purpose: "How the model should sound, and what it does when it is unsure." },
  { id: "output", group: "behaves", label: "Output contract", purpose: "The shape a response must have before it is accepted." },
  { id: "tools", group: "allowed", label: "Tools", purpose: "Actions the model can ask for. It can never call anything that is not listed here." },
  { id: "guardrails", group: "allowed", label: "Guardrails", purpose: "Policies that check requests, context, tool calls and responses." },
  { id: "reliability", group: "fails", label: "Reliability", purpose: "When to retry a failed model call, and how long to wait." },
  { id: "limits", group: "fails", label: "Execution limits", purpose: "Hard ceilings on tokens, steps, time and cost for one run." },
  { id: "evaluation", group: "proof", label: "Evaluation", purpose: "The bar a revision has to clear before release." },
  { id: "observability", group: "proof", label: "Observability", purpose: "What is recorded about each run, and for how long." },
];

const BY_ID = new Map(MODULES.map((m) => [m.id, m]));

export function moduleInfo(id: Module): ModuleInfo {
  const info = BY_ID.get(id);
  if (!info) throw new Error(`Unknown module ${id}`);
  return info;
}

export function isModule(value: string | undefined): value is Module {
  return value !== undefined && BY_ID.has(value as Module);
}

type Strategy = HarnessConfig["models"]["strategy"];

/** Which model answers, for the ways of choosing one that depend on the request. */
export const CHOSEN: Partial<Record<Strategy, string>> = {
  cheapest: "the cheapest model that fits",
  fastest: "the fastest model that fits",
  classified: "the model for its category",
};

const PAGES: Record<string, string> = { playground: "Playground", evaluations: "Evaluations", traces: "Traces", revisions: "Revisions", releases: "Releases" };

/** What a page of a harness is called, from its address after the harness. */
export function pageName(address: string): string {
  const [page = "", part] = address.split("/");
  if (page === "build") return isModule(part) ? moduleInfo(part).label : "Builder";
  if (page === "traces" && part) return "Trace";
  if (page === "evaluations" && part) return "Evaluation report";
  return PAGES[page] ?? "Harness";
}

export function plural(count: number, one: string, many = `${one}s`): string {
  return `${count.toLocaleString("en")} ${count === 1 ? one : many}`;
}

/** One line that says what a module is set to. */
export function summarize(module: Module, config: HarnessConfig): string {
  switch (module) {
    case "instructions": {
      const words = config.instructions.system.trim().split(/\s+/).filter(Boolean).length;
      if (!words) return "No system instructions";
      const variables = config.instructions.variables.length;
      return plural(words, "word") + (variables ? `, ${plural(variables, "variable")}` : "");
    }
    case "context":
      return plural(config.context.sources.filter((s) => s.enabled).length, "source");
    case "models":
      return config.models.bindings.map((b) => b.model).join(", ") || "No model";
    case "behaviour":
      return `${config.behaviour.tone.charAt(0).toUpperCase()}${config.behaviour.tone.slice(1)} tone, ${config.behaviour.verbosity}`;
    case "output":
      return config.output.format === "json" ? "JSON, checked against a schema" : "Free text";
    case "tools":
      return plural(config.tools.items.filter((t) => t.enabled).length, "tool");
    case "guardrails":
      return plural(config.guardrails.policies.filter((p) => p.enabled).length, "policy", "policies");
    case "reliability":
      return `Up to ${plural(config.reliability.max_attempts, "attempt")}`;
    case "limits":
      return `${plural(config.limits.max_steps, "step")}, ${config.limits.max_wall_clock_seconds} s`;
    case "evaluation":
      return config.evaluation.min_pass_rate === null
        ? "No release bar"
        : `${Math.round(config.evaluation.min_pass_rate * 100)}% must pass`;
    case "observability":
      return `Traces kept ${plural(config.observability.retention_days, "day")}`;
  }
}
