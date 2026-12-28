import { Eye } from "lucide-react";
import { useMemo, useState } from "react";
import type { HarnessConfig } from "@/api/client";
import { CodeEditor } from "@/components/CodeEditor";
import { useDraft, useIssuesAt } from "../draft";
import { newCondition } from "../../lib/condition";
import { ConditionFields } from "../ConditionFields";
import { CheckField, JsonField, PathIssues, SelectField, TextField } from "../fields";
import { PreviewDialog } from "../PreviewDialog";
import { SharedFragments } from "./SharedFragments";
import { AddButton, freshName, ListItem, moveItem, replaceAt, useModule } from "./list";

type Conditional = HarnessConfig["instructions"]["conditional"][number];
type Variable = HarnessConfig["instructions"]["variables"][number];

const BUILTIN = ["user_message", "conversation_history", "retrieved_context"];

const PROMPTS = [
  { key: "system", label: "System instructions", hint: "Who the model is and the rules it always follows.", lines: 10 },
  { key: "developer", label: "Developer instructions", hint: "Rules from your application, below the system instructions in authority.", lines: 5 },
  { key: "task", label: "Task template", hint: "How each request is phrased. Leave empty to send the user message as it is.", lines: 5 },
] as const;

export function InstructionsEditor() {
  const { value, patch } = useModule("instructions");
  const names = value.variables.map((v) => v.name).join(" ");
  const fragments = value.fragments.map((f) => `> ${f.name}`).join("\n");
  const known = useMemo(() => new Set([...BUILTIN, ...names.split(" "), ...fragments.split("\n")]), [names, fragments]);

  const [previewing, setPreviewing] = useState(false);
  // Kept here so test values survive closing the preview. They are never saved.
  const [testValues, setTestValues] = useState<Record<string, string>>({});

  return (
    <>
      <button type="button" className="button preview-button" onClick={() => setPreviewing(true)}>
        <Eye size={16} aria-hidden /> Preview prompt
      </button>
      {previewing && <PreviewDialog inputs={testValues} onInputs={setTestValues} onClose={() => setPreviewing(false)} />}
      {PROMPTS.map(({ key, ...prompt }) => (
        <PromptField
          key={key}
          {...prompt}
          path={`instructions.${key}`}
          value={value[key]}
          known={known}
          onChange={(text) => patch({ [key]: text })}
        />
      ))}
      <ConditionalInstructions known={known} />
      <SharedFragments />
      <section className="block">
        <h3>Variables</h3>
        <p className="hint">
          Write <code>{"{{name}}"}</code> in a prompt to use one. <code>{"{{user_message}}"}</code>,{" "}
          <code>{"{{conversation_history}}"}</code> and <code>{"{{retrieved_context}}"}</code> are built in.
        </p>
        <ul className="items">
          {value.variables.map((variable, index) => (
            <VariableItem
              key={index}
              variable={variable}
              index={index}
              count={value.variables.length}
              onChange={(changes) => patch({ variables: replaceAt(value.variables, index, changes) })}
              onRemove={() => patch({ variables: value.variables.filter((_, i) => i !== index) })}
            />
          ))}
        </ul>
        <AddButton
          onClick={() =>
            patch({
              variables: [
                ...value.variables,
                {
                  name: freshName("variable", value.variables.map((v) => v.name)),
                  type: "string",
                  description: "",
                  source: "request",
                  required: true,
                  default: null,
                  sensitive: false,
                },
              ],
            })
          }
        >
          Add variable
        </AddButton>
      </section>
    </>
  );
}

function ConditionalInstructions({ known }: { known: ReadonlySet<string> }) {
  const { value, patch } = useModule("instructions");
  const { conditional: items, variables } = value;
  const [variable] = variables;
  return (
    <section className="block">
      <h3>Conditional instructions</h3>
      <p className="hint">
        Added after the developer instructions, in this order, only when a variable matches. A variable without a value never matches.
        {!variable && " Add a variable below to use one."}
      </p>
      <ol className="items">
        {items.map((item, index) => {
          const path = `instructions.conditional[${index}]`;
          const change = (changes: Partial<Conditional>) => patch({ conditional: replaceAt(items, index, changes) });
          return (
            <ListItem
              key={index}
              title={item.id || "Unnamed instruction"}
              path={path}
              index={index}
              count={items.length}
              onMove={(to) => patch({ conditional: moveItem(items, index, to) })}
              onRemove={() => patch({ conditional: items.filter((_, i) => i !== index) })}
            >
              <TextField path={`${path}.id`} label="Instruction name" code value={item.id} onChange={(id) => change({ id })} />
              <ConditionFields path={`${path}.when`} condition={item.when} onChange={(changes) => change({ when: { ...item.when, ...changes } })} />
              <PromptField path={`${path}.text`} label="Then add" lines={3} value={item.text} known={known} onChange={(text) => change({ text })} />
            </ListItem>
          );
        })}
      </ol>
      {variable && (
        <AddButton onClick={() => patch({ conditional: [...items, { id: freshName("instruction", items.map((i) => i.id)), when: newCondition(variable), text: "" }] })}>
          Add conditional instruction
        </AddButton>
      )}
    </section>
  );
}

function PromptField(props: { path: string; label: string; hint?: string; lines: number; value: string; known: ReadonlySet<string>; onChange: (text: string) => void }) {
  const { path } = props;
  const { canEdit } = useDraft();
  const invalid = useIssuesAt(path).some((i) => i.severity === "error");
  return (
    <div className="field prompt">
      <span className="field-label">{props.label}</span>
      {props.hint && <p className="hint">{props.hint}</p>}
      <CodeEditor
        label={props.label}
        value={props.value}
        onChange={props.onChange}
        variables={props.known}
        readOnly={!canEdit}
        invalid={invalid}
        describedBy={`${path}-issues`}
        minLines={props.lines}
      />
      <PathIssues path={path} id={`${path}-issues`} />
    </div>
  );
}

function VariableItem(props: { variable: Variable; index: number; count: number; onChange: (changes: Partial<Variable>) => void; onRemove: () => void }) {
  const { variable, onChange } = props;
  const path = `instructions.variables[${props.index}]`;
  return (
    <ListItem title={variable.name || "Unnamed variable"} path={path} index={props.index} count={props.count} onRemove={props.onRemove}>
      <div className="grid">
        <TextField path={`${path}.name`} label="Name" code value={variable.name} onChange={(name) => onChange({ name })} />
        <SelectField
          path={`${path}.type`}
          label="Type"
          value={variable.type}
          options={[["string", "Text"], ["number", "Number"], ["boolean", "True or false"], ["object", "Object"], ["array", "List"]]}
          onChange={(type) => onChange({ type })}
        />
        <SelectField
          path={`${path}.source`}
          label="Comes from"
          value={variable.source}
          options={[["request", "Each request"], ["application", "Your application"], ["session", "The session"]]}
          onChange={(source) => onChange({ source })}
        />
      </div>
      <TextField path={`${path}.description`} label="Description" value={variable.description} onChange={(description) => onChange({ description })} />
      <div className="grid">
        <CheckField path={`${path}.required`} label="Required" hint="A run without it is refused." value={variable.required} onChange={(required) => onChange({ required, default: required ? null : variable.default })} />
        <CheckField path={`${path}.sensitive`} label="Sensitive" hint="Never sent to a model or shown in traces." value={variable.sensitive} onChange={(sensitive) => onChange({ sensitive })} />
      </div>
      {!variable.required && (
        <JsonField path={`${path}.default`} label="Default value" hint={'As JSON: "text", 12, true, or null for none.'} minLines={1} value={variable.default} onChange={(value) => onChange({ default: value })} />
      )}
    </ListItem>
  );
}
