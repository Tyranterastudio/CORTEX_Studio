import type { Budget, HarnessConfig, LocalModels, ModelSpec } from "@/api/client";

type Binding = HarnessConfig["models"]["bindings"][number];
type Parameters = Binding["parameters"];

export const EFFORTS = [
  ["low", "Low"],
  ["medium", "Medium"],
  ["high", "High"],
  ["xhigh", "Extra high"],
  ["max", "Maximum"],
] as const;

export const BUDGET_LABELS: Record<Budget["parts"][number]["key"], string> = {
  system: "System instructions",
  behaviour: "Behaviour settings",
  developer: "Developer instructions",
  conditional: "Conditional instructions",
  task: "Task and user message",
  tools: "Tool definitions",
  output_schema: "Output schema",
};

export function findModel(models: readonly ModelSpec[], provider: Binding["provider"], id: string): ModelSpec | undefined {
  return models.find((m) => m.provider === provider && (m.id === id || m.aliases.includes(id)));
}

/** Ollama reads a name without a tag as `:latest`. */
export function installed(models: LocalModels["models"], id: string): LocalModels["models"][number] | undefined {
  const full = id.includes(":") ? id : `${id}:latest`;
  return models.find((m) => m.id === full);
}

/** Providers that are called wherever the harness says, with an example of what to write. */
export const ADDRESSES: Partial<Record<Binding["provider"], { example: string; hint: string }>> = {
  azure: { example: "https://your-resource.openai.azure.com", hint: "Your resource's endpoint, from the Azure portal." },
  openai_compatible: { example: "https://api.example.com/v1", hint: "Its base URL, which usually ends in /v1." },
  self_hosted: { example: "http://192.168.1.20:8000/v1", hint: "Its base URL, which usually ends in /v1. Whoever runs Cortex Studio has to allow a private address, with TYR_MODEL_PRIVATE_HOSTS." },
};

/** The part of an address a key belongs to, or null while it is not one. */
export function originOf(address: string | null | undefined): string | null {
  try {
    const { origin } = new URL(address ?? "");
    return origin === "null" ? null : origin;
  } catch {
    return null;
  }
}

/** What to offer: everything that is accepted, plus anything already set, so it can be cleared. */
export function shownParameters(parameters: Parameters, accepted: { parameters: readonly string[] } | undefined): Set<keyof Parameters> {
  const names = Object.keys(parameters) as (keyof Parameters)[];
  return new Set(
    names.filter((name) => {
      const value = parameters[name];
      const isSet = Array.isArray(value) ? value.length > 0 : value !== null;
      return !accepted || isSet || accepted.parameters.includes(name);
    }),
  );
}

export function compactTokens(count: number): string {
  if (count >= 1_000_000) return `${+(count / 1_000_000).toFixed(2)}M`;
  return count >= 1_000 ? `${+(count / 1_000).toFixed(1)}K` : String(count);
}

export function usd(amount: number): string {
  // Small calls cost fractions of a cent, and rounding those to $0.00 would mislead.
  if (amount > 0 && amount < 0.0001) return "$0.0001";
  return `$${amount.toFixed(amount < 0.1 ? 4 : 2)}`;
}

/** An estimated cost. Null means a price or a token count is missing, and zero that it ran locally. */
export function costLabel(cost: number | null): string {
  if (cost === null) return "Not known";
  return cost === 0 ? "Free, on your machine" : `About ${usd(cost)}`;
}

type Price = ModelSpec["prices"][number];

/** One row for each price that applies on `today`, then those that will. Dates are `YYYY-MM-DD`. */
export function priceRows(prices: readonly Price[], today: string): { label: string; price: Price }[] {
  const dates = [...new Set(prices.map((p) => p.from_date ?? null))];
  const current = dates.filter((d) => d === null || d <= today).at(-1) ?? null;
  return prices
    .filter((p) => (p.from_date ?? null) === current || (p.from_date ?? "") > today)
    .map((price) => {
      const later = price.from_date && price.from_date > today ? [`from ${price.from_date}`] : [];
      const long = price.above_input_tokens ? [`from ${price.above_input_tokens.toLocaleString("en")} input tokens`] : [];
      const label = [...later, ...long].join(", ") || "now";
      return { label: label.charAt(0).toUpperCase() + label.slice(1), price };
    });
}

export function rate(amount: number): string {
  return `$${amount.toLocaleString("en", { minimumFractionDigits: 2, maximumFractionDigits: 4 })}`;
}
