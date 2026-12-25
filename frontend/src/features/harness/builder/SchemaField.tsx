import { Trash2 } from "lucide-react";
import { useId, useState } from "react";
import { editableType, isSchema, newSchema, otherKeywords, propertiesOf, TYPES, withKeyword, withProperties, type Property, type Schema, type SchemaType } from "../lib/schema";
import { useDraft } from "./draft";
import { freshName } from "./editors/list";
import { JsonField, PathIssues } from "./fields";

interface Props {
  path: string;
  label: string;
  hint?: string;
  value: unknown;
  onChange: (schema: Schema) => void;
}

/** An object schema, edited as a list of fields or as JSON. Both views edit the same value. */
export function SchemaField({ path, label, hint, value, onChange }: Props) {
  const { canEdit } = useDraft();
  const shown = isSchema(value) && editableType(value) === "object" ? value : null;
  const [asJson, setAsJson] = useState(shown === null);
  // Switching away would drop text that does not parse yet.
  const [unparsed, setUnparsed] = useState(false);
  return (
    <div className="schema-field" role="group" aria-label={label}>
      <div className="schema-head">
        <span className="field-label">{label}</span>
        <div className="view-switch">
          <button type="button" aria-pressed={!asJson} disabled={asJson && unparsed} onClick={() => setAsJson(false)}>Fields</button>
          <button type="button" aria-pressed={asJson} onClick={() => setAsJson(true)}>JSON</button>
        </div>
      </div>
      {asJson ? (
        <JsonField path={path} label={label} hint={hint} minLines={10} schemaObject value={value} onChange={(next) => onChange(next as Schema)} onParseError={setUnparsed} />
      ) : (
        <>
          {shown ? (
            <fieldset disabled={!canEdit}>
              <legend className="visually-hidden">Fields</legend>
              <Properties path={path} schema={shown} onChange={onChange} />
            </fieldset>
          ) : (
            <p className="hint">This schema is not a plain object, so it can only be edited as JSON.</p>
          )}
          <PathIssues path={path} deep />
        </>
      )}
    </div>
  );
}

interface NodeProps {
  path: string;
  schema: Schema;
  onChange: (schema: Schema) => void;
}

function Properties({ path, schema, onChange }: NodeProps) {
  const { canEdit } = useDraft();
  const properties = propertiesOf(schema);
  const names = properties.map((p) => p.name);
  const set = (next: Property[]) => onChange(withProperties(schema, next));
  return (
    <>
      {properties.length === 0 && <p className="hint">No fields yet.</p>}
      <ul className="schema-fields">
        {properties.map((property, index) => (
          <PropertyRow
            key={index}
            path={`${path}.properties[${index}]`}
            property={property}
            taken={names.filter((_, i) => i !== index)}
            onChange={(changes) => set(properties.map((p, i) => (i === index ? { ...p, ...changes } : p)))}
            onRemove={() => set(properties.filter((_, i) => i !== index))}
          />
        ))}
      </ul>
      {canEdit && (
        <button type="button" className="button add" onClick={() => set([...properties, { name: freshName("field", names), schema: { type: "string" }, required: true }])}>
          Add field
        </button>
      )}
      <label className="inline-check">
        <input type="checkbox" checked={schema.additionalProperties !== false} disabled={isSchema(schema.additionalProperties)} onChange={(e) => onChange(withKeyword(schema, "additionalProperties", e.target.checked ? undefined : false))} />
        Accept fields that are not listed
      </label>
    </>
  );
}

function PropertyRow(props: { path: string; property: Property; taken: string[]; onChange: (changes: Partial<Property>) => void; onRemove: () => void }) {
  const { path, property, onChange } = props;
  const { canEdit } = useDraft();
  return (
    <li>
      <div className="schema-row">
        <NameInput path={`${path}.name`} name={property.name} taken={props.taken} onChange={(name) => onChange({ name })} />
        <TypeSelect label={`Type of ${property.name}`} schema={property.schema} onChange={(schema) => onChange({ schema })} />
        <label className="inline-check">
          <input type="checkbox" checked={property.required} onChange={(e) => onChange({ required: e.target.checked })} />
          Required
        </label>
        {canEdit && (
          <button type="button" className="icon-button" aria-label={`Remove field ${property.name}`} onClick={props.onRemove}>
            <Trash2 size={16} />
          </button>
        )}
      </div>
      <Details name={property.name} path={path} schema={property.schema} onChange={(schema) => onChange({ schema })} />
    </li>
  );
}

/** Holds a name that cannot be used yet, since two fields with one name would merge. */
function NameInput({ path, name, taken, onChange }: { path: string; name: string; taken: string[]; onChange: (name: string) => void }) {
  const { setTextError } = useDraft();
  const id = useId();
  const [text, setText] = useState(name);
  const [lastName, setLastName] = useState(name);
  if (name !== lastName) {
    setLastName(name);
    setText(name);
  }
  const problemWith = (next: string) => (next === "" ? "Name this field." : taken.includes(next) ? "Another field has this name." : null);
  const problem = problemWith(text);
  return (
    <div>
      <input
        className="code"
        type="text"
        spellCheck={false}
        aria-label="Field name"
        aria-invalid={problem ? true : undefined}
        aria-describedby={problem ? id : undefined}
        value={text}
        onChange={(e) => {
          const next = e.target.value;
          setText(next);
          const nextProblem = problemWith(next);
          setTextError(path, nextProblem);
          if (!nextProblem) {
            setLastName(next);
            onChange(next);
          }
        }}
        onBlur={() => {
          if (!problem) return;
          setText(name);
          setTextError(path, null);
        }}
      />
      {problem && <p className="field-issues error" id={id}>{problem}</p>}
    </div>
  );
}

function TypeSelect({ label, schema, onChange }: { label: string; schema: Schema; onChange: (schema: Schema) => void }) {
  const type = editableType(schema);
  return (
    <select aria-label={label} value={type ?? "other"} onChange={(e) => onChange(newSchema(e.target.value as SchemaType, schema.description))}>
      {type === null && <option value="other" disabled>Set in JSON</option>}
      {TYPES.map(([key, text]) => <option key={key} value={key}>{text}</option>)}
    </select>
  );
}

/** What a field holds beyond its name and type. Lists and objects nest. */
function Details({ name, path, schema, onChange }: NodeProps & { name: string }) {
  const type = editableType(schema);
  if (type === null) return <p className="hint">This field uses JSON Schema that only the JSON view can edit. It is kept as it is.</p>;
  const others = otherKeywords(schema, type);
  const set = (key: string, value: unknown) => onChange(withKeyword(schema, key, value));
  return (
    <>
      <input type="text" aria-label={`Description of ${name}`} placeholder="Describe it for the model" value={(schema.description as string | undefined) ?? ""} onChange={(e) => set("description", e.target.value || undefined)} />
      {type === "string" && <AllowedValues name={name} value={(schema.enum as string[] | undefined) ?? []} onChange={(values) => set("enum", values.length ? values : undefined)} />}
      {(type === "number" || type === "integer") && (
        <div className="schema-range">
          <Bound label={`Least ${name}`} text="At least" value={schema.minimum as number | undefined} onChange={(value) => set("minimum", value)} />
          <Bound label={`Most ${name}`} text="At most" value={schema.maximum as number | undefined} onChange={(value) => set("maximum", value)} />
        </div>
      )}
      {type === "object" && <div className="schema-nested"><Properties path={path} schema={schema} onChange={onChange} /></div>}
      {type === "array" && (
        <div className="schema-nested">
          <div className="schema-row item-type">
            <span>Each item is</span>
            <TypeSelect label={`Type of each item in ${name}`} schema={schema.items as Schema} onChange={(items) => set("items", items)} />
          </div>
          <Details name={`each item in ${name}`} path={`${path}.items`} schema={schema.items as Schema} onChange={(items) => set("items", items)} />
        </div>
      )}
      {others.length > 0 && <p className="hint">Also set in JSON: {others.join(", ")}.</p>}
    </>
  );
}

function AllowedValues({ name, value, onChange }: { name: string; value: string[]; onChange: (values: string[]) => void }) {
  const parse = (text: string) => [...new Set(text.split(",").map((v) => v.trim()).filter(Boolean))];
  const [text, setText] = useState(value.join(", "));
  // Keeps a comma or space being typed, unless the values changed from outside.
  const shown = parse(text).join() === value.join() ? text : value.join(", ");
  return (
    <input
      type="text"
      aria-label={`Allowed values of ${name}`}
      placeholder="Any text, or list the allowed values: low, medium, high"
      value={shown}
      onChange={(e) => {
        setText(e.target.value);
        onChange(parse(e.target.value));
      }}
    />
  );
}

function Bound({ label, text, value, onChange }: { label: string; text: string; value: number | undefined; onChange: (value: number | undefined) => void }) {
  const parse = (typed: string) => (typed === "" ? undefined : Number(typed));
  const [typed, setTyped] = useState(String(value ?? ""));
  return (
    <label>
      {text}
      <input
        type="number"
        step="any"
        aria-label={label}
        value={parse(typed) === value ? typed : String(value ?? "")}
        onChange={(e) => {
          setTyped(e.target.value);
          onChange(parse(e.target.value));
        }}
      />
    </label>
  );
}
