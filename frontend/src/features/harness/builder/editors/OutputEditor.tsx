import type { HarnessConfig } from "@/api/client";
import { ExampleResponse } from "../ExampleResponse";
import { useDraft } from "../draft";
import { NumberField, SelectField } from "../fields";
import { SchemaField } from "../SchemaField";
import { useModule } from "./list";

const STARTER = {
  type: "object",
  properties: { answer: { type: "string", description: "The reply to show the user" } },
  required: ["answer"],
  additionalProperties: false,
};

type Schema = HarnessConfig["output"]["json_schema"];

export function OutputEditor() {
  const { value, patch } = useModule("output");
  const sorted = useDraft().config.models.strategy === "classified";
  return (
    <>
      <SelectField
        path="output.format"
        label="Response format"
        value={value.format}
        options={[["text", "Free text"], ["json", "JSON that matches a schema"]]}
        onChange={(format) =>
          patch(format === "json" ? { format, json_schema: value.json_schema ?? STARTER } : { format, json_schema: null })
        }
      />
      {value.format === "json" && (
        <>
          <SchemaField
            path="output.json_schema"
            label="Response schema"
            hint="Draft 2020-12. Remote references are refused."
            value={value.json_schema}
            onChange={(schema) => patch({ json_schema: schema as Schema })}
          />
          <ExampleResponse />
          <div className="grid">
            <SelectField
              path="output.on_invalid"
              label="If the response does not match"
              hint={value.on_invalid === "fallback_model" && sorted ? "When a model sorts the requests, the next one is that of the default category." : undefined}
              value={value.on_invalid}
              options={[["fail", "Fail the run"], ["retry_with_feedback", "Ask the model to repair it"], ["fallback_model", "Try the next model"]]}
              onChange={(on_invalid) =>
                patch({ on_invalid, max_repair_attempts: on_invalid === "retry_with_feedback" ? Math.max(1, value.max_repair_attempts) : 0 })
              }
            />
            {value.on_invalid === "retry_with_feedback" && (
              <NumberField path="output.max_repair_attempts" label="Repair attempts" min={1} max={5} value={value.max_repair_attempts} onChange={(max_repair_attempts) => patch({ max_repair_attempts })} />
            )}
          </div>
        </>
      )}
    </>
  );
}
