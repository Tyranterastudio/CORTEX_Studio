import type { Budget } from "@/api/client";
import { plural } from "../lib/modules";
import { BUDGET_LABELS } from "../lib/registry";

/** Estimated input tokens by part, against the limit they have to fit in. */
export function BudgetPanel({ budget }: { budget: Budget }) {
  const over = budget.remaining < 0;
  const largest = Math.max(1, ...budget.parts.map((p) => p.estimated_tokens));
  return (
    <section className="budget" aria-labelledby="budget-title">
      <h3 id="budget-title">Token budget</h3>
      <p>
        {over
          ? `About ${plural(-budget.remaining, "token")} over the ${budget.input_limit.toLocaleString("en")} available for input.`
          : `About ${budget.estimated_tokens.toLocaleString("en")} of ${plural(budget.input_limit, "input token")} used before any history, documents or tool results.`}
      </p>
      <div className={over ? "meter over" : "meter"} aria-hidden>
        <span style={{ inlineSize: `${Math.min(100, (budget.estimated_tokens / Math.max(1, budget.input_limit)) * 100)}%` }} />
      </div>
      <table>
        <thead className="visually-hidden">
          <tr>
            <th scope="col">Part</th>
            <th scope="col">Share</th>
            <th scope="col">Estimated tokens</th>
          </tr>
        </thead>
        <tbody>
          {budget.parts.map((part) => (
            <tr key={part.key}>
              <th scope="row">{BUDGET_LABELS[part.key]}</th>
              <td>
                <span className="part-bar" aria-hidden style={{ inlineSize: `${(part.estimated_tokens / largest) * 100}%` }} />
              </td>
              <td>{part.estimated_tokens.toLocaleString("en")}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="hint">
        Estimated from text length for the first model, or the one with the most room when the cheapest is chosen, and least reliable for code and non-English text. Every conditional instruction is counted. Variables without a value are not.{" "}
        {budget.context_window === null
          ? "The model is not in the registry, so its context window is unknown."
          : `A further ${plural(budget.output_reserved, "token")} are kept for output.`}
      </p>
    </section>
  );
}
