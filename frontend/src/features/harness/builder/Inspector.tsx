import { CircleAlert, CircleSlash, TriangleAlert } from "lucide-react";
import { Link } from "react-router";
import { useWorkspace } from "@/features/shell/workspace";
import { CHOSEN, moduleInfo, plural } from "../lib/modules";
import { compactTokens, usd } from "../lib/registry";
import { useDraft } from "./draft";

const sentence = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

export function Inspector() {
  const { harness, config, issues, unchecked, budget, runBlockers } = useDraft();
  const { workspace } = useWorkspace();
  const base = `/w/${workspace.id}/h/${harness.id}/build`;
  const errors = issues.filter((i) => i.severity === "error");
  const ordered = [...errors, ...issues.filter((i) => i.severity === "warning")];
  const primary = config.models.bindings[0];
  const chosen = config.models.bindings.length > 1 ? CHOSEN[config.models.strategy] : undefined;
  const tools = config.tools.items.filter((t) => t.enabled);
  const { limits } = config;

  return (
    <aside className="inspector" aria-label="Inspector">
      <section>
        <h2>
          {unchecked
            ? "Changes not checked"
            : errors.length
            ? `${plural(errors.length, "error")} to fix`
            : issues.length
              ? `${plural(issues.length, "warning")}`
              : "Configuration is complete"}
        </h2>
        {unchecked && <p className="hint">The server could not check your latest edits. It checks again when you save.</p>}
        {ordered.length > 0 ? (
          <ul className="finding-list">
            {ordered.map((issue) => (
              <li key={`${issue.path}${issue.code}${issue.message}`} className={issue.severity}>
                {issue.severity === "error" ? <CircleAlert size={15} aria-label="Error" /> : <TriangleAlert size={15} aria-label="Warning" />}
                <Link to={`${base}/${issue.module}`}>
                  <strong>{moduleInfo(issue.module).label}</strong>
                  <span>{issue.message}</span>
                </Link>
              </li>
            ))}
          </ul>
        ) : (
          !unchecked && <p className="hint">The server found nothing to fix.</p>
        )}
      </section>
      <section>
        <h2>In effect</h2>
        <dl className="facts">
          <dt>Model</dt>
          <dd>{chosen ? sentence(chosen) : primary ? primary.model : "None"}</dd>
          <dt>Active tools</dt>
          <dd>{tools.length ? tools.map((t) => t.name).join(", ") : "None"}</dd>
          <dt>Output</dt>
          <dd>{config.output.format === "json" ? "JSON schema" : "Free text"}</dd>
          <dt>Context window</dt>
          <dd>{budget.context_window === null ? "Unknown" : `${compactTokens(budget.context_window)} tokens`}</dd>
          <dt>Prompt, estimated</dt>
          <dd>{plural(budget.estimated_tokens, "token")}</dd>
          <dt>Input limit</dt>
          <dd>{plural(limits.max_input_tokens, "token")}</dd>
          <dt>Output limit</dt>
          <dd>{plural(limits.max_output_tokens, "token")}</dd>
          <dt>One full call</dt>
          <dd>{budget.max_call_cost_usd === 0 || (budget.max_call_cost_usd === null && primary?.provider === "ollama" && !chosen) ? "Runs locally" : budget.max_call_cost_usd === null ? "Price unknown" : `Up to ${usd(budget.max_call_cost_usd)}`}</dd>
          <dt>Run time</dt>
          <dd>{limits.max_wall_clock_seconds} s</dd>
          <dt>Cost cap</dt>
          <dd>{limits.max_cost_usd === null ? "None" : `$${limits.max_cost_usd}`}</dd>
        </dl>
      </section>
      <section>
        <h2>Running it</h2>
        {runBlockers.length > 0 ? (
          <ul className="finding-list">
            {runBlockers.map((issue) => (
              <li key={issue.path}>
                <CircleSlash size={15} aria-hidden />
                <Link to={`${base}/${issue.module}`}>
                  <span>{issue.message}</span>
                </Link>
              </li>
            ))}
          </ul>
        ) : (
          <p className="hint">
            {errors.length ? "Fix the errors above first." : <>Try it in the <Link to={`/w/${workspace.id}/h/${harness.id}/playground`}>Playground</Link>.</>}
          </p>
        )}
      </section>
    </aside>
  );
}
