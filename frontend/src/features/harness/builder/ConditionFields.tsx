import { fitValue, operatorsFor, type Condition } from "../lib/condition";
import { useDraft } from "./draft";
import { JsonField, LinesField, NumberField, SelectField, TextField } from "./fields";

interface Props {
  path: string;
  condition: Condition;
  onChange: (changes: Partial<Condition>) => void;
}

/** A test on one variable, with a value field that suits the variable's type. */
export function ConditionFields({ path, condition, onChange }: Props) {
  const { variables } = useDraft().config.instructions;
  const { variable: name, operator, value } = condition;
  const type = variables.find((v) => v.name === name)?.type;
  const names = [...new Set([...variables.map((v) => v.name), name])];
  const change = (next: Partial<Condition>) => {
    const merged = { ...condition, ...next };
    const nextType = variables.find((v) => v.name === merged.variable)?.type;
    onChange(nextType ? { ...next, value: fitValue(value, merged.operator, nextType) } : next);
  };
  return (
    <div className="grid">
      <SelectField
        path={`${path}.variable`}
        label="If variable"
        value={name}
        options={names.map((n) => [n, variables.some((v) => v.name === n) ? n : `${n} (not declared)`] as const)}
        onChange={(variable) => change({ variable })}
      />
      <SelectField path={`${path}.operator`} label="Is" value={operator} options={operatorsFor(type, operator)} onChange={(next) => change({ operator: next })} />
      <ConditionValue path={`${path}.value`} condition={condition} type={type} onChange={(next) => onChange({ value: next })} />
    </div>
  );
}

function ConditionValue({ path, condition: { operator, value }, type, onChange }: { path: string; condition: Condition; type: string | undefined; onChange: (value: unknown) => void }) {
  if (operator === "in") {
    if (type === "string" && Array.isArray(value) && value.every((v) => typeof v === "string")) {
      return <LinesField path={path} label="Values" hint="One per line." value={value} onChange={onChange} />;
    }
  } else if (type === "string" && typeof value === "string") {
    return <TextField path={path} label="Value" value={value} onChange={onChange} />;
  } else if (type === "number" && typeof value === "number") {
    return <NumberField path={path} label="Value" step="any" value={value} onChange={onChange} />;
  } else if (type === "boolean" && typeof value === "boolean") {
    return <SelectField path={path} label="Value" value={value ? "true" : "false"} options={[["true", "True"], ["false", "False"]]} onChange={(next) => onChange(next === "true")} />;
  }
  return <JsonField path={path} label="Value" hint={'As JSON: "simple", 10, or ["a", "b"] for “one of”.'} minLines={1} value={value} onChange={onChange} />;
}
