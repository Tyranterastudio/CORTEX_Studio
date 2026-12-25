import { useQuery } from "@tanstack/react-query";
import type { HarnessConfig } from "@/api/client";
import { credentialsQuery } from "@/api/queries";
import { useWorkspace } from "@/features/shell/workspace";
import { CheckField, NumberField, SelectField, TextField } from "../fields";
import { SchemaField } from "../SchemaField";
import { AddButton, freshName, ListItem, replaceAt, useModule } from "./list";

type Tool = HarnessConfig["tools"]["items"][number];

const NO_ADDRESS: NonNullable<Tool["handler"]> = { kind: "http", method: "GET", url: "", credential: null };

export function ToolsEditor() {
  const { value, patch } = useModule("tools");
  const { items } = value;
  return (
    <section className="block">
      <h3>Registered tools</h3>
      {items.length === 0 && <p className="hint">No tools. The model can only reply with text.</p>}
      <ul className="items">
        {items.map((tool, index) => (
          <ToolItem
            key={index}
            tool={tool}
            index={index}
            count={items.length}
            onChange={(changes) => patch({ items: replaceAt(items, index, changes) })}
            onRemove={() => patch({ items: items.filter((_, i) => i !== index) })}
          />
        ))}
      </ul>
      <AddButton
        onClick={() =>
          patch({
            items: [
              ...items,
              {
                name: freshName("tool", items.map((t) => t.name)),
                description: "",
                handler: NO_ADDRESS,
                input_schema: { type: "object", properties: {} },
                output_schema: null,
                effect: "read",
                approval: "never",
                timeout_seconds: 15,
                max_attempts: 1,
                idempotent: false,
                enabled: true,
              },
            ],
          })
        }
      >
        Add tool
      </AddButton>
    </section>
  );
}

function ToolItem(props: { tool: Tool; index: number; count: number; onChange: (changes: Partial<Tool>) => void; onRemove: () => void }) {
  const { tool, onChange } = props;
  const path = `tools.items[${props.index}]`;
  const handler = tool.handler ?? NO_ADDRESS;
  return (
    <ListItem title={tool.name || "Unnamed tool"} path={path} index={props.index} count={props.count} onRemove={props.onRemove}>
      <TextField path={`${path}.name`} label="Name" code value={tool.name} onChange={(name) => onChange({ name })} />
      <TextField path={`${path}.description`} label="Description" hint="The model reads this to decide when to call the tool." lines={2} value={tool.description} onChange={(description) => onChange({ description })} />
      <div className="tool-address">
        <SelectField path={`${path}.handler.method`} label="Method" value={handler.method} options={(["GET", "POST", "PUT", "PATCH", "DELETE"] as const).map((m) => [m, m] as const)} onChange={(method) => onChange({ handler: { ...handler, method } })} />
        <TextField path={`${path}.handler.url`} label="Address" code hint={`${handler.method === "GET" || handler.method === "DELETE" ? "Inputs go in the query." : "Inputs are sent as JSON."} Write {name} in the path to put one there.`} placeholder="https://api.example.com/orders/{order_id}" value={handler.url} onChange={(url) => onChange({ handler: { ...handler, url } })} />
      </div>
      <KeyField path={`${path}.handler.credential`} handler={handler} onChange={(credential) => onChange({ handler: { ...handler, credential } })} />
      <SchemaField path={`${path}.input_schema`} label="Input schema" value={tool.input_schema} onChange={(schema) => onChange({ input_schema: schema as Tool["input_schema"] })} />
      <div className="grid">
        <SelectField
          path={`${path}.effect`}
          label="What it does"
          value={tool.effect}
          options={[["read", "Reads data"], ["write", "Changes data"], ["consequential", "Cannot be undone"]]}
          onChange={(effect) => onChange(effect === "consequential" ? { effect, approval: "always" } : { effect })}
        />
        <SelectField
          path={`${path}.approval`}
          label="A person approves"
          value={tool.approval}
          options={[["never", "Never"], ["always", "Every call"]]}
          onChange={(approval) => onChange({ approval })}
        />
        <NumberField path={`${path}.timeout_seconds`} label="Timeout" unit="seconds" min={0} max={600} step="any" value={tool.timeout_seconds} onChange={(timeout_seconds) => onChange({ timeout_seconds })} />
        <NumberField path={`${path}.max_attempts`} label="Attempts" min={1} max={10} value={tool.max_attempts} onChange={(max_attempts) => onChange({ max_attempts })} />
      </div>
      <div className="grid">
        <CheckField path={`${path}.idempotent`} label="Safe to repeat" hint="Calling it twice has the same effect as once." value={tool.idempotent} onChange={(idempotent) => onChange({ idempotent })} />
        <CheckField path={`${path}.enabled`} label="Available to the model" value={tool.enabled} onChange={(enabled) => onChange({ enabled })} />
      </div>
    </ListItem>
  );
}

function originOf(address: string): string | null {
  return URL.canParse(address) ? new URL(address).origin : null;
}

function KeyField({ path, handler, onChange }: { path: string; handler: NonNullable<Tool["handler"]>; onChange: (name: string | null) => void }) {
  const { workspace } = useWorkspace();
  const { data } = useQuery(credentialsQuery(workspace.id));
  const name = handler.credential ?? "";
  const stored = data?.items ?? [];
  const chosen = stored.find((c) => c.name === name);
  const missing = Boolean(name && data && !chosen);
  let hint = "Sent with each call. The model never sees it. Owners and admins store keys in Settings.";
  if (missing) hint = `This workspace has no key called “${name}”, so the tool cannot be called. Store it in Settings.`;
  else if (chosen && !chosen.readable) hint = "The server can no longer read this key. Replace it in Settings.";
  else if (chosen && originOf(handler.url) !== chosen.origin) hint = `This key is only sent to ${chosen.origin}, which is not where this tool goes.`;
  return (
    <SelectField
      path={path}
      label="API key"
      hint={hint}
      value={name}
      options={[
        ["", "None"],
        ...stored.map((c) => [c.name, `${c.name}, for ${c.origin}`] as const),
        ...(name && !chosen ? [[name, missing ? `${name}, not stored` : name] as const] : []),
      ]}
      onChange={(value) => onChange(value || null)}
    />
  );
}
