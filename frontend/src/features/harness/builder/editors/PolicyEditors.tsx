import type { HarnessConfig } from "@/api/client";
import { useDraft } from "../draft";
import { CheckField, NumberField, SelectField, TextField } from "../fields";
import { useModule } from "./list";

type Retryable = HarnessConfig["reliability"]["retry_on"][number];

const RETRYABLE: [Retryable, string][] = [
  ["rate_limited", "Rate limits"],
  ["provider_timeout", "Timeouts"],
  ["provider_unavailable", "Provider outages"],
  ["network", "Network errors"],
];

export function ReliabilityEditor() {
  const { value, patch } = useModule("reliability");
  const { canEdit } = useDraft();
  return (
    <>
      <div className="grid">
        <NumberField path="reliability.max_attempts" label="Attempts per model" hint="1 means no retries." min={1} max={10} value={value.max_attempts} onChange={(max_attempts) => patch({ max_attempts })} />
        <NumberField path="reliability.attempt_timeout_seconds" label="Timeout per attempt" unit="seconds" min={0} step="any" value={value.attempt_timeout_seconds} onChange={(attempt_timeout_seconds) => patch({ attempt_timeout_seconds })} />
        <NumberField path="reliability.initial_backoff_ms" label="First wait" unit="ms" min={0} value={value.initial_backoff_ms} onChange={(initial_backoff_ms) => patch({ initial_backoff_ms })} />
        <NumberField path="reliability.max_backoff_ms" label="Longest wait" unit="ms" min={0} value={value.max_backoff_ms} onChange={(max_backoff_ms) => patch({ max_backoff_ms })} />
      </div>
      <CheckField path="reliability.jitter" label="Randomise waits" hint="Stops many runs from retrying at the same moment." value={value.jitter} onChange={(jitter) => patch({ jitter })} />
      <fieldset className="field" disabled={!canEdit}>
        <legend>Retry after</legend>
        {RETRYABLE.map(([kind, label]) => (
          <label key={kind} className="inline-check">
            <input
              type="checkbox"
              checked={value.retry_on.includes(kind)}
              onChange={(e) =>
                patch({ retry_on: RETRYABLE.map(([k]) => k).filter((k) => (k === kind ? e.target.checked : value.retry_on.includes(k))) })
              }
            />
            {label}
          </label>
        ))}
        <p className="hint">Sign-in failures, refused requests and policy blocks are never retried.</p>
      </fieldset>
      <CheckField
        path="reliability.circuit_breaker"
        label="Leave a failing model alone for a while"
        hint="After several failures in a row (5, unless the server is set up differently), runs stop calling that model for 30 seconds and go on to the next one at once, if there is one. Then one call tries it again. Only timeouts, outages and network errors count, from all runs in this workspace that use the same key, address and timeout. Turn it off to always use every attempt."
        value={value.circuit_breaker}
        onChange={(circuit_breaker) => patch({ circuit_breaker })}
      />
      <TextField path="reliability.failure_message" label="Message when everything fails" hint="Returned to the caller instead of a response." lines={2} value={value.failure_message} onChange={(failure_message) => patch({ failure_message })} />
    </>
  );
}

export function LimitsEditor() {
  const { value, patch } = useModule("limits");
  return (
    <>
      <div className="grid">
        <NumberField path="limits.max_input_tokens" label="Input" unit="tokens" min={1} value={value.max_input_tokens} onChange={(max_input_tokens) => patch({ max_input_tokens })} />
        <NumberField path="limits.max_output_tokens" label="Output" unit="tokens" min={1} value={value.max_output_tokens} onChange={(max_output_tokens) => patch({ max_output_tokens })} />
        <NumberField path="limits.max_steps" label="Model steps" hint="Each reply or round of tool calls is a step." min={1} max={200} value={value.max_steps} onChange={(max_steps) => patch({ max_steps })} />
        <NumberField path="limits.max_tool_calls" label="Tool calls" min={0} max={500} value={value.max_tool_calls} onChange={(max_tool_calls) => patch({ max_tool_calls })} />
        <NumberField path="limits.max_wall_clock_seconds" label="Run time" unit="seconds" min={0} step="any" value={value.max_wall_clock_seconds} onChange={(max_wall_clock_seconds) => patch({ max_wall_clock_seconds })} />
        <NumberField path="limits.max_cost_usd" label="Cost" hint="Estimated from list prices. A run stops before a call that could pass this." unit="USD" optional placeholder="No cap" min={0} step="any" value={value.max_cost_usd} onChange={(max_cost_usd) => patch({ max_cost_usd })} />
      </div>
      <NumberField path="limits.warn_at_percent" label="Warn at" hint="A run that gets this far says so and goes on. Its trace keeps the warning." unit="% of a limit" min={1} max={100} value={value.warn_at_percent} onChange={(warn_at_percent) => patch({ warn_at_percent })} />
    </>
  );
}

export function EvaluationEditor() {
  const { value, patch } = useModule("evaluation");
  const { bindings } = useDraft().config.models;
  const { judge } = value;
  return (
    <>
      <SelectField
        path="evaluation.judge"
        label="Model that scores answers"
        hint="Asked once for each “A model judges that” check in your test cases, never in a normal run. Its opinion can be wrong. A different model from the one that answers is less likely to agree with itself."
        value={judge ?? ""}
        options={[
          ["", bindings.length ? "None" : "Add one under Models and routing"],
          ...bindings.map((b) => [b.id, b.model ? `${b.id} (${b.model})` : b.id] as const),
          ...(judge !== null && !bindings.some((b) => b.id === judge) ? [[judge, `${judge} (missing)`] as const] : []),
        ]}
        onChange={(id) => patch({ judge: id || null })}
      />
      <div className="grid">
        <NumberField path="evaluation.min_pass_rate" label="Lowest pass rate" hint="From 0 to 1, so 0.95 means 95%." optional placeholder="No bar" min={0} max={1} step="any" value={value.min_pass_rate} onChange={(min_pass_rate) => patch({ min_pass_rate })} />
        <NumberField path="evaluation.max_regressions" label="Regressions allowed" optional placeholder="No bar" min={0} value={value.max_regressions} onChange={(max_regressions) => patch({ max_regressions })} />
        <NumberField path="evaluation.max_p95_latency_ms" label="Slowest P95 latency" unit="ms" optional placeholder="No bar" min={1} value={value.max_p95_latency_ms} onChange={(max_p95_latency_ms) => patch({ max_p95_latency_ms })} />
      </div>
    </>
  );
}

export function ObservabilityEditor() {
  const { value, patch } = useModule("observability");
  return (
    <>
      <NumberField path="observability.retention_days" label="Keep traces for" unit="days" min={1} max={365} value={value.retention_days} onChange={(retention_days) => patch({ retention_days })} />
      <CheckField path="observability.capture_content" label="Store prompts and responses" hint="Also keeps the values and earlier messages of each run, so it can be run again. Off keeps timings, token counts and decisions only. Sensitive values and text that a guardrail blocks are never stored. Evaluations always keep their responses for this long." value={value.capture_content} onChange={(capture_content) => patch({ capture_content })} />
    </>
  );
}
