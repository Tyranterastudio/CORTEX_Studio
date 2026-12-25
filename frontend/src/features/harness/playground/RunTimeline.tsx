import type { Run } from "@/api/client";
import { plural } from "../lib/modules";
import type { Step } from "./session";

const STAGES: Record<Run["status"], string> = {
  assembling_context: "Context assembled",
  routing: "Model chosen",
  running: "Model called",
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
};

const THEN = {
  retry: "Trying again.",
  repair: "Asking the model to correct it.",
  fallback: "Moving to the next model.",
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
        const kind = step.type === "failure" ? "failure" : step.type === "policy" ? step.decision : step.state;
        return (
          <li key={index} className={`is-${kind}${running && !next ? " is-current" : ""}`}>
            <strong>{step.type === "failure" ? "Not usable" : step.type === "policy" ? <><code>{step.policy}</code> {DECISIONS[step.decision]}</> : STAGES[step.state]}</strong>
            <span className="timeline-time">{next && !ended && step.type === "stage" ? duration(next.at_ms - step.at_ms) : ""}</span>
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
  return (
    <dl className="facts">
      <dt>Model</dt>
      <dd>{run.model ?? "None called"}</dd>
      <dt>Revision</dt>
      <dd>{run.revision}</dd>
      <dt>Total time</dt>
      <dd>{duration(run.duration_ms)}</dd>
      <dt>First words after</dt>
      <dd>{run.first_token_ms === null ? "None" : duration(run.first_token_ms)}</dd>
      <dt>Model calls</dt>
      <dd>{run.model_calls}</dd>
      <dt>Input</dt>
      <dd>{run.input_tokens === null ? "Not reported" : plural(run.input_tokens, "token")}</dd>
      <dt>Output</dt>
      <dd>{run.output_tokens === null ? "Not reported" : plural(run.output_tokens, "token")}</dd>
    </dl>
  );
}
