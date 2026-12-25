import { LinesField, SelectField, TextField } from "../fields";
import { useModule } from "./list";

export function BehaviourEditor() {
  const { value, patch } = useModule("behaviour");
  return (
    <>
      <div className="grid">
        <SelectField
          path="behaviour.tone"
          label="Tone"
          value={value.tone}
          options={[["neutral", "Neutral"], ["warm", "Warm"], ["direct", "Direct"], ["formal", "Formal"], ["playful", "Playful"]]}
          onChange={(tone) => patch({ tone })}
        />
        <SelectField
          path="behaviour.verbosity"
          label="Length"
          value={value.verbosity}
          options={[["brief", "Brief"], ["balanced", "Balanced"], ["detailed", "Detailed"]]}
          onChange={(verbosity) => patch({ verbosity })}
        />
        <SelectField
          path="behaviour.uncertainty"
          label="When unsure"
          value={value.uncertainty}
          options={[["state_uncertainty", "Say so"], ["ask_clarifying_question", "Ask a question"], ["decline", "Decline to answer"]]}
          onChange={(uncertainty) => patch({ uncertainty })}
        />
        <SelectField
          path="behaviour.refusal"
          label="When refusing"
          value={value.refusal}
          options={[["explain", "Explain why"], ["brief", "Keep it short"], ["redirect", "Suggest an alternative"]]}
          onChange={(refusal) => patch({ refusal })}
        />
        <SelectField
          path="behaviour.citations"
          label="Citations"
          value={value.citations}
          options={[["off", "Not needed"], ["when_available", "When sources are available"], ["required", "Always"]]}
          onChange={(citations) => patch({ citations })}
        />
      </div>
      <LinesField
        path="behaviour.languages"
        label="Languages"
        hint="Language codes, one per line, such as en or pt-BR. Empty means reply in the user's language."
        value={value.languages}
        onChange={(languages) => patch({ languages })}
      />
      <LinesField
        path="behaviour.domain_constraints"
        label="Stay within"
        hint="One subject or rule per line. This guides the model. Use a guardrail for anything that must be enforced."
        value={value.domain_constraints}
        onChange={(domain_constraints) => patch({ domain_constraints })}
      />
      <TextField path="behaviour.custom" label="Anything else" lines={4} value={value.custom} onChange={(custom) => patch({ custom })} />
    </>
  );
}
