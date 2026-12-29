import type { ReactNode } from "react";
import type { Run } from "@/api/client";
import { plural } from "../lib/modules";
import { costLabel } from "../lib/registry";
import type { Step } from "./session";

const STAGES: Record<Run["status"], string> = {
  queued: "Waiting to start",
  judging: "Policy judged",
  assembling_context: "Context assembled",
  classifying: "Classifier asked",
  routing: "Model chosen",
  running: "Model called",
  tool_pending: "Tool asked for",
  waiting_for_approval: "Waiting for a person",
  validating_output: "Response checked",
  completed: "Completed",
  failed: "Failed",
  cancelled: "Stopped",
  timed_out: "Out of time",
};

const DECISIONS = {
  passed: "passed",
  blocked: "blocked the run",
  redacted: "removed text",
  warned: "gave a warning",
  logged: "made a note",
  held: "needs a person",
  escalated: "needs a reviewer",
  approved: "was let through",
  declined: "was not let through",
};

const TOOL = {
  done: "answered",
  failed: "failed",
  refused: "was refused",
  declined: "was declined",
};

/** What a step is called, and how it is marked. */
export function describe(step: Step): { title: ReactNode; kind: string } {
  switch (step.type) {
    case "failure":
      return { title: step.kind === "circuit_open" ? "Model not called" : "Not usable", kind: "failure" };
    case "warning":
      return { title: "Near a limit", kind: "warned" };
    case "category":
      return { title: <>Sorted as <code>{step.category}</code></>, kind: "category" };
    case "policy":
      return { title: <><code>{step.policy}</code> {DECISIONS[step.decision]}</>, kind: step.decision };
    case "tool":
      return { title: <>{step.tool ? <code>{step.tool}</code> : "Unknown tool"} {TOOL[step.status]}</>, kind: `tool-${step.status}` };
    default:
      return { title: STAGES[step.state], kind: step.state };
  }
}

export const THEN = {
  retry: "Trying again.",
  repair: "Asking the model to correct it.",
  fallback: "Moving to the next model.",
  default: "Using the default category.",
  stop: "",
};

export const statusLabel = (status: Run["status"]) => STAGES[status];

export function duration(ms: number): string {
  return ms < 1_000 ? `${ms} ms` : `${(ms / 1_000).toFixed(1)} s`;
}

export function RunTimeline({ steps, running }: { steps: readonly Step[]; running: boolean }) {
  return (
    <ol className="timeline" aria-label="What happened">
      {steps.map((step, index) => {
        const next = steps[index + 1];
        const ended = step.type === "stage" && ["completed", "failed", "cancelled", "timed_out"].includes(step.state);
        const { title, kind } = describe(step);
        return (
          <li key={index} className={`is-${kind}${running && !next ? " is-current" : ""}`}>
            <strong>{title}</strong>
            <span className="timeline-time">{step.type === "tool" ? duration(step.duration_ms) : next && !ended && step.type === "stage" ? duration(next.at_ms - step.at_ms) : ""}</span>
            <p>
              {step.detail} {step.type === "failure" && THEN[step.then]}
            </p>
          </li>
        );
      })}
    </ol>
  );
}

export function RunFacts({ run }: { run: Run }) {
  // The server stopped during it, and what it had counted is gone.
  const lost = run.model_calls === null;
  return (
    <dl className="facts">
      <dt>Model</dt>
      <dd>{run.model ?? (lost ? "Not known" : "None called")}</dd>
      <dt>Revision</dt>
      <dd>{run.revision}</dd>
      <dt>Total time</dt>
      <dd>{duration(run.duration_ms)}</dd>
      <dt>First words after</dt>
      <dd>{run.first_token_ms === null ? (lost ? "Not known" : "None") : duration(run.first_token_ms)}</dd>
      <dt>Model calls</dt>
      <dd>{run.model_calls ?? "Not known"}</dd>
      <dt>Tool calls</dt>
      <dd>{lost ? "Not known" : run.steps.filter((s) => s.type === "tool").length}</dd>
      <dt>Input</dt>
      <dd>{run.input_tokens === null ? "Not reported" : plural(run.input_tokens, "token")}</dd>
      {run.cached_tokens !== null && run.cached_tokens > 0 && (
        <>
          <dt>From cache</dt>
          <dd>{plural(run.cached_tokens, "token")}</dd>
        </>
      )}
      <dt>Output</dt>
      <dd>{run.output_tokens === null ? "Not reported" : plural(run.output_tokens, "token")}</dd>
      <dt>Estimated cost</dt>
      <dd>{run.model_calls === 0 ? "None" : costLabel(run.cost_usd)}</dd>
    </dl>
  );
}
