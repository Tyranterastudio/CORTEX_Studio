import type { HarnessConfig } from "@/api/client";
import { CheckField, SelectField, TextField } from "../fields";
import { AddButton, freshName, ListItem, replaceAt, useModule } from "./list";

type Policy = HarnessConfig["guardrails"]["policies"][number];

const KINDS: [Policy["kind"], string][] = [
  ["prompt_injection", "Prompt injection"],
  ["personal_information", "Personal information"],
  ["secret_leakage", "Leaked secrets"],
  ["prohibited_content", "Prohibited content"],
  ["domain_restriction", "Off-topic requests"],
  ["unsupported_claims", "Unsupported claims"],
  ["required_citations", "Missing citations"],
];

export function GuardrailsEditor() {
  const { value, patch } = useModule("guardrails");
  const { policies } = value;
  return (
    <section className="block">
      <h3>Policies</h3>
      {policies.length === 0 && <p className="hint">No policies. Nothing checks requests or responses yet.</p>}
      <ul className="items">
        {policies.map((policy, index) => {
          const path = `guardrails.policies[${index}]`;
          const change = (changes: Partial<Policy>) => patch({ policies: replaceAt(policies, index, changes) });
          return (
            <ListItem key={index} title={policy.id || "Unnamed policy"} path={path} index={index} count={policies.length} onRemove={() => patch({ policies: policies.filter((_, i) => i !== index) })}>
              <div className="grid">
                <TextField path={`${path}.id`} label="Name" code value={policy.id} onChange={(id) => change({ id })} />
                <SelectField
                  path={`${path}.kind`}
                  label="Looks for"
                  value={policy.kind}
                  options={KINDS}
                  onChange={(kind) => change(kind === "required_citations" ? { kind, stage: "output" } : { kind })}
                />
                <SelectField
                  path={`${path}.stage`}
                  label="In"
                  value={policy.stage}
                  options={[["input", "The request"], ["context", "Added context"], ["tool", "Tool calls"], ["output", "The response"]]}
                  onChange={(stage) => change({ stage })}
                />
                <SelectField
                  path={`${path}.enforcement`}
                  label="Then"
                  value={policy.enforcement}
                  options={[["block", "Block the run"], ["redact", "Redact it"], ["warn", "Warn and continue"], ["require_approval", "Ask a person"], ["escalate", "Escalate"], ["log", "Only log it"]]}
                  onChange={(enforcement) => change({ enforcement })}
                />
                <SelectField
                  path={`${path}.severity`}
                  label="Severity"
                  value={policy.severity}
                  options={[["low", "Low"], ["medium", "Medium"], ["high", "High"], ["critical", "Critical"]]}
                  onChange={(severity) => change({ severity })}
                />
              </div>
              <CheckField path={`${path}.enabled`} label="Turned on" value={policy.enabled} onChange={(enabled) => change({ enabled })} />
            </ListItem>
          );
        })}
      </ul>
      <AddButton
        onClick={() =>
          patch({
            policies: [
              ...policies,
              { id: freshName("policy", policies.map((p) => p.id)), kind: "prompt_injection", stage: "input", severity: "medium", enforcement: "block", description: "", settings: {}, enabled: true },
            ],
          })
        }
      >
        Add policy
      </AddButton>
    </section>
  );
}
