import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { CodeEditor } from "@/components/CodeEditor";
import { useDraft, useIssuesAt } from "./draft";

interface Base {
  /** Configuration path, which is how the server's findings reach the right field. */
  path: string;
  label: string;
  hint?: string | undefined;
}

function Frame({ path, label, hint, id, children }: Base & { id: string; children: ReactNode }) {
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      {children}
      {hint && <p className="hint" id={`${id}-hint`}>{hint}</p>}
      <PathIssues path={path} id={`${id}-issues`} deep />
    </div>
  );
}

export function PathIssues({ path, id, deep }: { path: string; id?: string; deep?: boolean }) {
  const issues = useIssuesAt(path, deep);
  if (!issues.length) return null;
  return (
    <ul className="field-issues" id={id}>
      {issues.map((issue) => (
        <li key={issue.path + issue.code + issue.message} className={issue.severity}>
          {issue.message}
        </li>
      ))}
    </ul>
  );
}

function useFieldProps(path: string, hint?: string) {
  const id = useId();
  const issues = useIssuesAt(path, true);
  const { canEdit } = useDraft();
  const described = [hint && `${id}-hint`, issues.length && `${id}-issues`].filter(Boolean).join(" ");
  return {
    id,
    disabled: !canEdit,
    "aria-invalid": issues.some((i) => i.severity === "error") || undefined,
    "aria-describedby": described || undefined,
  };
}

export function TextField(props: Base & { value: string; onChange: (value: string) => void; placeholder?: string; lines?: number; code?: boolean; suggestions?: readonly (readonly [string, string])[] }) {
  const field = useFieldProps(props.path, props.hint);
  const shared = {
    ...field,
    value: props.value,
    placeholder: props.placeholder,
    className: props.code ? "code" : undefined,
    spellCheck: props.code ? false : undefined,
  };
  return (
    <Frame {...props} id={field.id}>
      {props.lines ? (
        <textarea {...shared} rows={props.lines} onChange={(e) => props.onChange(e.target.value)} />
      ) : (
        <input {...shared} type="text" list={props.suggestions && `${field.id}-list`} onChange={(e) => props.onChange(e.target.value)} />
      )}
      {props.suggestions && (
        <datalist id={`${field.id}-list`}>
          {props.suggestions.map(([value, label]) => (
            <option key={value} value={value}>{label}</option>
          ))}
        </datalist>
      )}
    </Frame>
  );
}

type NumberProps = Base & { min?: number; max?: number; step?: number | "any"; unit?: string; placeholder?: string } & (
    | { optional: true; value: number | null; onChange: (value: number | null) => void }
    | { optional?: false; value: number; onChange: (value: number) => void }
  );

export function NumberField(props: NumberProps) {
  const field = useFieldProps(props.path, props.hint);
  const { value } = props;
  const [text, setText] = useState(value === null ? "" : String(value));
  const [lastValue, setLastValue] = useState(value);
  if (value !== lastValue) {
    // The value changed from outside: discard, restore, or a removed list row.
    setLastValue(value);
    if (Number(text) !== value || text.trim() === "") setText(value === null ? "" : String(value));
  }
  return (
    <Frame {...props} id={field.id}>
      <span className="number-input">
        <input
          {...field}
          type="number"
          inputMode="decimal"
          min={props.min}
          max={props.max}
          step={props.step ?? 1}
          placeholder={props.placeholder}
          value={text}
          onChange={(e) => {
            setText(e.target.value);
            const next = e.target.value === "" ? null : e.target.valueAsNumber;
            if (next === null ? !props.optional : Number.isNaN(next)) return;
            setLastValue(next);
            if (props.optional) props.onChange(next);
            else if (next !== null) props.onChange(next);
          }}
          onBlur={() => {
            // An emptied required number goes back to the value that is still in effect.
            if (text === "" && value !== null) setText(String(value));
          }}
        />
        {props.unit && <span className="unit">{props.unit}</span>}
      </span>
    </Frame>
  );
}

export function SelectField<T extends string>(
  props: Base & { value: T; options: readonly (readonly [T, string])[]; onChange: (value: T) => void },
) {
  const field = useFieldProps(props.path, props.hint);
  return (
    <Frame {...props} id={field.id}>
      <select {...field} value={props.value} onChange={(e) => props.onChange(e.target.value as T)}>
        {props.options.map(([value, label]) => (
          <option key={value} value={value}>
            {label}
          </option>
        ))}
      </select>
    </Frame>
  );
}

export function CheckField(props: Base & { value: boolean; onChange: (value: boolean) => void }) {
  const field = useFieldProps(props.path, props.hint);
  return (
    <div className="field check">
      <input {...field} type="checkbox" checked={props.value} onChange={(e) => props.onChange(e.target.checked)} />
      <div>
        <label htmlFor={field.id}>{props.label}</label>
        {props.hint && <p className="hint" id={`${field.id}-hint`}>{props.hint}</p>}
        <PathIssues path={props.path} id={`${field.id}-issues`} deep />
      </div>
    </div>
  );
}

/** One entry per line. Blank lines are kept while typing and dropped from the saved value. */
export function LinesField(props: Base & { value: string[]; onChange: (value: string[]) => void; placeholder?: string }) {
  const parse = (text: string) => text.split("\n").map((line) => line.trim()).filter(Boolean);
  const [text, setText] = useState(props.value.join("\n"));
  const shown = parse(text).join("\n") === props.value.join("\n") ? text : props.value.join("\n");
  return (
    <TextField
      {...props}
      lines={3}
      value={shown}
      onChange={(next) => {
        setText(next);
        props.onChange(parse(next));
      }}
    />
  );
}

export function JsonField(props: Base & { value: unknown; onChange: (value: unknown) => void; minLines?: number; schemaObject?: boolean; onParseError?: (failed: boolean) => void }) {
  const { path, value, onChange, schemaObject, onParseError } = props;
  const { canEdit, setTextError } = useDraft();
  const id = useId();
  const issues = useIssuesAt(path, true);
  const [text, setText] = useState(() => JSON.stringify(value, null, 2));
  const emitted = useRef(JSON.stringify(value));
  const [parseError, setParseError] = useState<string | null>(null);

  useEffect(() => {
    const incoming = JSON.stringify(value);
    if (incoming === emitted.current) return;
    emitted.current = incoming;
    // Synchronising editor text with a value replaced from outside (discard, restore, row removal).
    setText(JSON.stringify(value, null, 2));
    setParseError(null);
    setTextError(path, null);
    onParseError?.(false);
  }, [value, path, setTextError, onParseError]);

  useEffect(() => () => setTextError(path, null), [path, setTextError]);

  const change = (next: string) => {
    setText(next);
    let message: string | null = null;
    try {
      const parsed: unknown = JSON.parse(next);
      if (schemaObject && (typeof parsed !== "object" || parsed === null || Array.isArray(parsed))) {
        message = "This has to be a JSON object.";
      } else if (JSON.stringify(parsed) !== emitted.current) {
        emitted.current = JSON.stringify(parsed);
        onChange(parsed);
      }
    } catch (error) {
      message = `Not valid JSON yet: ${error instanceof Error ? error.message : "check the syntax"}`;
    }
    setParseError(message);
    setTextError(path, message);
    onParseError?.(message !== null);
  };

  return (
    <div className="field">
      <span className="field-label">{props.label}</span>
      <CodeEditor
        label={props.label}
        language="json"
        value={text}
        onChange={change}
        readOnly={!canEdit}
        invalid={parseError !== null || issues.some((i) => i.severity === "error")}
        describedBy={`${id}-issues`}
        minLines={props.minLines ?? 6}
      />
      {props.hint && <p className="hint">{props.hint}</p>}
      {parseError ? (
        <ul className="field-issues" id={`${id}-issues`}>
          <li className="error">{parseError}</li>
        </ul>
      ) : (
        <PathIssues path={path} id={`${id}-issues`} deep />
      )}
    </div>
  );
}
