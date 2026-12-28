import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useId, useMemo } from "react";
import { call, errorMessage, http, type HarnessConfig, type Preview } from "@/api/client";
import { Dialog } from "@/components/Dialog";
import { plural } from "../lib/modules";
import { parseTestValues } from "../lib/testValues";
import { useDebounced } from "../lib/useDebounced";
import { useDraft } from "./draft";

type Section = Preview["sections"][number];
type State = NonNullable<Section["segments"][number]["state"]>;

const SECTION_LABELS: Record<Section["key"], string> = {
  system: "System instructions",
  behaviour: "From behaviour settings",
  developer: "Developer instructions",
  conditional: "Conditional instructions",
  task: "User message",
};

const STATE_LABELS: Record<State, string> = {
  given: "Your test value",
  default: "Default value",
  missing: "No value yet",
  redacted: "Sensitive, never sent",
  undeclared: "Not declared",
};

const BUILTIN = [
  ["user_message", "User message"],
  ["conversation_history", "Conversation history"],
  ["retrieved_context", "Retrieved context"],
] as const;

interface Props {
  inputs: Record<string, string>;
  onInputs: (inputs: Record<string, string>) => void;
  onClose: () => void;
}

/** Shows what the server would send, using test values that are not stored anywhere. */
export function PreviewDialog({ inputs, onInputs, onClose }: Props) {
  const { config } = useDraft();
  const { variables, system, developer, task, conditional, fragments } = config.instructions;
  const { values, problems } = useMemo(() => parseTestValues(variables, inputs), [variables, inputs]);
  const request = useDebounced(useMemo(() => ({ config, values }), [config, values]), 250);
  const preview = useQuery({
    queryKey: ["preview", request],
    queryFn: () => call(http.POST("/v1/harness-config/preview", { body: request })),
    placeholderData: keepPreviousData,
    // Test values may be personal data, so results are not kept once the dialog closes.
    gcTime: 0,
  });

  const templates = [system, developer, task, ...conditional.map((c) => c.text), ...fragments.map((f) => f.text)].join("\n");
  const builtin = BUILTIN.filter(([name]) => name === "user_message" || templates.includes(name));
  const problemFor = (name: string) => {
    if (problems[name]) return problems[name];
    return name in inputs || name in values ? preview.data?.problems[name] : undefined;
  };
  const states = [...new Set(preview.data?.sections.flatMap((s) => s.segments.flatMap((seg) => (seg.state ? [seg.state] : []))))];
  const shared = preview.data?.sections.some((s) => s.segments.some((seg) => seg.fragment));
  const field = (name: string, label: string, hint?: string) => (
    <ValueField key={name} label={label} hint={hint} value={inputs[name] ?? ""} problem={problemFor(name)} onChange={(text) => onInputs({ ...inputs, [name]: text })} />
  );

  return (
    <Dialog wide title="Prompt preview" onClose={onClose}>
      <div className="preview">
        <section aria-label="Test values">
          <h3>Test values</h3>
          <p className="hint">Used for this preview only. They are not saved.</p>
          {builtin.map(([name, label]) => field(name, label))}
          {variables.filter((v) => !v.sensitive).map((v) => field(v.name, v.name, valueHint(v)))}
        </section>
        <section aria-label="Rendered prompt" aria-busy={preview.isFetching}>
          {preview.error ? (
            <p className="form-error" role="alert">{errorMessage(preview.error)}</p>
          ) : (
            preview.data && (
              <>
                {preview.data.sections.map((section) => (
                  <div key={section.key} className="rendered">
                    <h3>{SECTION_LABELS[section.key]}</h3>
                    <pre tabIndex={0} aria-label={SECTION_LABELS[section.key]}>
                      {section.segments.map((segment, index) =>
                        segment.fragment && !segment.state ? (
                          <span key={index} className="from-fragment" title={`From the fragment ${segment.fragment}`}>{segment.text}</span>
                        ) : segment.state ? (
                          <mark key={index} className={`is-${segment.state}`} title={`${segment.variable}: ${STATE_LABELS[segment.state]}`}>
                            {segment.text}
                          </mark>
                        ) : (
                          segment.text
                        ),
                      )}
                    </pre>
                  </div>
                ))}
                {(states.length > 0 || shared) && (
                  <ul className="preview-key" aria-label="Highlight colours">
                    {shared && <li><span className="from-fragment">From a fragment</span></li>}
                    {states.map((state) => (
                      <li key={state}><mark className={`is-${state}`}>{STATE_LABELS[state]}</mark></li>
                    ))}
                  </ul>
                )}
                {preview.data.conditions_met.length > 0 && (
                  <ul className="conditions" aria-label="Conditional instructions">
                    {preview.data.conditions_met.map((met, index) => {
                      const id = request.config.instructions.conditional[index]?.id;
                      return id !== undefined && <li key={index}><code>{id}</code> {met ? "applies with these values" : "does not apply"}</li>;
                    })}
                  </ul>
                )}
                <p className="hint">
                  About {plural(preview.data.budget.estimated_tokens, "token")} with tool definitions and output schema, estimated from text length. No model was called.
                </p>
              </>
            )
          )}
        </section>
      </div>
    </Dialog>
  );
}

export function valueHint(variable: HarnessConfig["instructions"]["variables"][number]): string | undefined {
  if (variable.type === "number") return "A number.";
  if (variable.type === "boolean") return "true or false.";
  if (variable.type === "object" || variable.type === "array") return "As JSON.";
  return variable.description || undefined;
}

export function ValueField(props: { label: string; hint?: string | undefined; value: string; problem?: string | undefined; onChange: (text: string) => void }) {
  const id = useId();
  const described = [props.hint && `${id}-hint`, props.problem && `${id}-problem`].filter(Boolean).join(" ");
  return (
    <div className="field">
      <label htmlFor={id}>{props.label}</label>
      <textarea id={id} rows={2} value={props.value} aria-invalid={props.problem ? true : undefined} aria-describedby={described || undefined} onChange={(e) => props.onChange(e.target.value)} />
      {props.hint && <p className="hint" id={`${id}-hint`}>{props.hint}</p>}
      {props.problem && <p className="field-issues error" id={`${id}-problem`}>{props.problem}</p>}
    </div>
  );
}
