import type { HarnessConfig, RunInput } from "@/api/client";
import { newExchange, type Exchange, type Step } from "./session";

export const MOST = 4;

/** What is compared: one model of a revision, or a revision with its own way of choosing one. */
export interface Subject {
  revision: number;
  /** The id of the only model to use. Null leaves the choice to the revision. */
  model: string | null;
  name: string;
  /** Tells two of the same name apart. */
  detail: string;
  /** Its revision asks for JSON, so its answers are checked against a schema. */
  json: boolean;
}

export interface Variant extends Subject {
  exchange: Exchange;
}

/** One message sent to several variants. What it holds is the same for all of them. */
export interface Comparison {
  id: string;
  /** `again` holds a stored run next to one that was sent the same. */
  kind: "models" | "revisions" | "again";
  message: string;
  values: RunInput["values"];
  history: RunInput["history"];
  /** Values that are sent and not shown. */
  hidden?: readonly string[];
  /** Something was not stored whole and typed in again, so nobody can say that it is the same. */
  entered?: boolean;
  variants: Variant[];
}

export type Conditions = Pick<Comparison, "kind" | "message" | "values" | "history" | "hidden" | "entered">;

/** `recorded` runs have ended before, so only the subjects are run. */
export function newComparison(conditions: Conditions, subjects: readonly Subject[], recorded: readonly Variant[] = []): Comparison {
  return {
    ...conditions,
    id: crypto.randomUUID(),
    variants: [...recorded, ...subjects.map((s) => ({ ...s, exchange: newExchange(conditions.message, s.revision) }))],
  };
}

export function inputFor(comparison: Comparison, variant: Subject): RunInput {
  return {
    revision: variant.revision,
    ...(variant.model === null ? {} : { model: variant.model }),
    values: { ...comparison.values, user_message: comparison.message },
    history: comparison.history,
  };
}

/** The comparison with one variant's run changed. */
export function changeRun(comparison: Comparison, runId: string, change: (exchange: Exchange) => Exchange): Comparison {
  return { ...comparison, variants: comparison.variants.map((v) => (v.exchange.id === runId ? { ...v, exchange: change(v.exchange) } : v)) };
}

export const isRunning = (comparison: Comparison) => comparison.variants.some((v) => v.exchange.running);

/** How long a run stood still for a person to decide. Its total time includes this. */
export function waitedMs(steps: readonly Step[]): number {
  return steps.reduce((sum, step, index) => {
    const next = steps[index + 1];
    return step.type === "stage" && step.state === "waiting_for_approval" && next ? sum + next.at_ms - step.at_ms : sum;
  }, 0);
}

export interface Lowest {
  fastest: ReadonlySet<string>;
  cheapest: ReadonlySet<string>;
}

/**
 * The ids of the runs with the lowest time and cost, among accepted answers.
 *
 * Empty while a run goes on, when there is nothing to compare with, when all are equal, and when a
 * number is missing, since the missing one could be the lowest. Waiting for a person says nothing
 * about a model, so a run that did leaves the times without a winner.
 */
export function lowest(variants: readonly Variant[]): Lowest {
  if (variants.some((v) => v.exchange.running)) return { fastest: new Set(), cheapest: new Set() };
  const accepted = variants.flatMap(({ exchange: { id, result } }) => (result && result.output !== null ? [{ id, run: result.run }] : []));
  const least = (measure: (run: (typeof accepted)[number]["run"]) => number | null) => {
    const numbers = accepted.map((a) => measure(a.run)).filter((n) => n !== null);
    if (numbers.length < accepted.length || new Set(numbers).size < 2) return new Set<string>();
    const min = Math.min(...numbers);
    return new Set(accepted.filter((a) => measure(a.run) === min).map((a) => a.id));
  };
  return {
    fastest: least((run) => (waitedMs(run.steps) > 0 ? null : run.duration_ms)),
    cheapest: least((run) => run.cost_usd),
  };
}

export const isJson = (config: HarnessConfig) => config.output.format === "json";

/** Whether the answer matched its schema. */
export function schemaVerdict({ json, exchange: { result } }: Variant): { text: string; ok: boolean | null } {
  if (!json) return { text: "Free text, not checked", ok: null };
  if (!result) return { text: "Not checked", ok: null };
  const refused = result.run.steps.filter((s) => s.type === "failure" && s.kind === "output_invalid").length;
  if (result.output !== null) return { text: refused ? "Yes, after a correction" : "Yes", ok: true };
  return result.run.error_code === "output_invalid" ? { text: "No", ok: false } : { text: "Not accepted", ok: null };
}

/** Tools that change something, which each variant can call for itself. */
export function changingTools(configs: readonly HarnessConfig[]): string[] {
  return [...new Set(configs.flatMap((c) => c.tools.items.filter((t) => t.enabled && t.effect !== "read").map((t) => t.name)))];
}
