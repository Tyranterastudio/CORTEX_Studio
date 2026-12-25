import type { HarnessConfig } from "@/api/client";
import { CheckField, LinesField, NumberField, PathIssues, SelectField, TextField } from "../fields";
import { useDraft } from "../draft";
import { AddButton, freshName, ListItem, replaceAt, useModule } from "./list";

type Policy = HarnessConfig["guardrails"]["policies"][number];

const NO_SETTINGS: Policy["settings"] = { personal_data: [], terms: [], topics: [], min_citations: 1 };

const PERSONAL_DATA: [Policy["settings"]["personal_data"][number], string][] = [
  ["email", "Email addresses"],
  ["phone", "Phone numbers"],
  ["payment_card", "Payment card numbers"],
  ["ip_address", "IP addresses"],
];

const ENFORCEMENTS: [Policy["enforcement"], string][] = [
  ["block", "Block the run"],
  ["redact", "Redact it"],
  ["warn", "Warn and continue"],
  ["require_approval", "Ask a person"],
  ["escalate", "Escalate"],
  ["log", "Only log it"],
];

const CAN_REDACT: Policy["kind"][] = ["personal_information", "secret_leakage", "prohibited_content"];
const OUTPUT_ONLY: Policy["kind"][] = ["required_citations", "unsupported_claims"];

/** Drops what the new kind cannot use, so no hidden setting is left behind. */
function withKind(policy: Policy, kind: Policy["kind"]): Partial<Policy> {
  return {
    kind,
    settings: NO_SETTINGS,
    stage: OUTPUT_ONLY.includes(kind) ? "output" : policy.stage,
    enforcement: policy.enforcement === "redact" && !CAN_REDACT.includes(kind) ? "block" : policy.enforcement,
  };
}

const KINDS: [Policy["kind"], string][] = [
  ["prompt_injection", "Prompt injection"],
  ["personal_information", "Personal information"],
  ["secret_leakage", "Leaked secrets"],
  ["prohibited_content", "Prohibited content"],
  ["domain_restriction", "Off-topic requests"],
  ["unsupported_claims", "Unsupported claims"],
  ["required_citations", "Missing citations"],
];

/** What the server does for each kind, so nobody relies on more than that. */
const REACH: Record<Policy["kind"], string> = {
  prompt_injection: "Needs a model to judge the text, so a harness with this turned on cannot run yet.",
  domain_restriction: "Needs a model to judge the text, so a harness with this turned on cannot run yet.",
  unsupported_claims: "Needs a model to judge the text, so a harness with this turned on cannot run yet.",
  personal_information: "Found by its shape. Details spelled out in words are missed, and some long numbers are taken for phone numbers.",
  secret_leakage: "Finds private keys, common API key formats, and values labelled as a password or key.",
  prohibited_content: "Finds these as whole words, in upper or lower case. Other spellings are missed.",
  required_citations: "Counts different sources cited as [1] or as a link. It does not check that they are right.",
};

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
                  onChange={(kind) => change(withKind(policy, kind))}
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
                  options={ENFORCEMENTS.filter(([key]) => key !== "redact" || key === policy.enforcement || CAN_REDACT.includes(policy.kind))}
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
              <p className="hint policy-reach">{REACH[policy.kind]}</p>
              <PolicySettings path={`${path}.settings`} policy={policy} onChange={(settings) => change({ settings: { ...policy.settings, ...settings } })} />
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
              { id: freshName("policy", policies.map((p) => p.id)), kind: "prompt_injection", stage: "input", severity: "medium", enforcement: "block", description: "", settings: NO_SETTINGS, enabled: true },
            ],
          })
        }
      >
        Add policy
      </AddButton>
    </section>
  );
}

function PolicySettings({ path, policy, onChange }: { path: string; policy: Policy; onChange: (settings: Partial<Policy["settings"]>) => void }) {
  const { canEdit } = useDraft();
  const { settings } = policy;
  switch (policy.kind) {
    case "personal_information":
      return (
        <fieldset className="field" disabled={!canEdit}>
          <legend>Which personal information</legend>
          <div>
            {PERSONAL_DATA.map(([key, label]) => (
              <label key={key} className="inline-check">
                <input
                  type="checkbox"
                  checked={settings.personal_data.includes(key)}
                  onChange={(e) => onChange({ personal_data: PERSONAL_DATA.map(([k]) => k).filter((k) => (k === key ? e.target.checked : settings.personal_data.includes(k))) })}
                />
                {label}
              </label>
            ))}
          </div>
          <p className="hint">None ticked means all of them.</p>
          <PathIssues path={`${path}.personal_data`} deep />
        </fieldset>
      );
    case "prohibited_content":
      return <LinesField path={`${path}.terms`} label="Words or phrases" hint="One per line." value={settings.terms} onChange={(terms) => onChange({ terms })} />;
    case "domain_restriction":
      return <LinesField path={`${path}.topics`} label="Allowed subjects" hint="One per line. Requests about anything else are off-topic." value={settings.topics} onChange={(topics) => onChange({ topics })} />;
    case "required_citations":
      return <NumberField path={`${path}.min_citations`} label="Citations needed" min={1} max={100} value={settings.min_citations} onChange={(min_citations) => onChange({ min_citations })} />;
    default:
      return null;
  }
}
