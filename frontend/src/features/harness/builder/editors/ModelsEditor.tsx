import { useQuery } from "@tanstack/react-query";
import type { HarnessConfig, LocalModels, ModelSpec } from "@/api/client";
import { credentialsQuery, localModelsQuery, modelsQuery } from "@/api/queries";
import { useWorkspace } from "@/features/shell/workspace";
import { plural } from "../../lib/modules";
import { newCondition } from "../../lib/condition";
import { ADDRESSES, compactTokens, EFFORTS, findModel, installed, originOf, priceRows, rate, shownParameters } from "../../lib/registry";
import { useDraft } from "../draft";
import { ConditionFields } from "../ConditionFields";
import { KeyField } from "../KeyField";
import { CheckField, LinesField, NumberField, PathIssues, SelectField, TextField } from "../fields";
import { Categories } from "./Categories";
import { AddButton, freshName, ListItem, moveItem, replaceAt, useModule } from "./list";

type Models = HarnessConfig["models"];
type Binding = Models["bindings"][number];
type Rule = Models["rules"][number];

const NO_PARAMETERS: Binding["parameters"] = {
  max_output_tokens: null,
  temperature: null,
  top_p: null,
  stop: [],
  seed: null,
  frequency_penalty: null,
  presence_penalty: null,
  reasoning_effort: null,
};

export function ModelsEditor() {
  const { value, patch } = useModule("models");
  const { bindings, rules } = value;
  const [variable] = useDraft().config.instructions.variables;
  return (
    <>
      <SelectField
        path="models.strategy"
        label="How a model is chosen"
        value={value.strategy}
        options={[["fixed", "Always the first model"], ["ordered_fallback", "The first model, then the next if it fails"], ["rules", "By rules on variables"], ["cheapest", "The cheapest that fits, then the next cheapest if it fails"], ["fastest", "The fastest so far that fits, then the next fastest if it fails"], ["classified", "By category, which a model picks"]]}
        onChange={(strategy) => patch({ strategy })}
      />
      {value.strategy === "cheapest" && (
        <div className="hint strategy-notes">
          <p>For each request, the server estimates what every model below would cost at list prices, with all the output it may write. A model that the request is too long for is left out. If two cost the same, the one listed first is chosen.</p>
          <ul>
            <li>Ollama runs on your own machine, so it counts as $0 and comes first. What the machine costs is not counted.</li>
            <li>A model whose price is not known comes after all others, in the order listed. That goes for Azure, servers of your own and models that are not in the registry.</li>
            <li>A model that you add only to judge can also answer.</li>
          </ul>
          <p>The trace shows the order, the estimates and what was left out.</p>
        </div>
      )}
      {value.strategy === "fastest" && (
        <div className="hint strategy-notes">
          <p>The server measures how long each model below takes until its answer is accepted, and picks the one with the lowest median for this configuration. A model that the request is too long for is left out.</p>
          <ul>
            <li>A model with fewer than 3 measurements goes first, in the order listed, until it has them. So at first, a slow model answers too.</li>
            <li>The last 20 measurements of the past 24 hours count. After that a slower model is measured again.</li>
            <li>A model that failed in the last 10 minutes comes last.</li>
            <li>A model that you add only to judge can also answer.</li>
            <li>Saving a change here or in any other module, or restarting the server, starts from nothing. Each server process measures for itself.</li>
          </ul>
          <p>Longer answers take longer, so this favours models that write less. The trace shows each time, how many measurements it rests on and what was left out.</p>
        </div>
      )}
      {value.strategy === "classified" && (
        <div className="hint strategy-notes">
          <p>Before each answer, one model reads the request and picks a category, whose model then answers. That is one more call, which takes time and counts towards the run’s cost and limits. It comes after the policies on the request, so it never sees one that they block.</p>
          <p>The request can be worded to get another category. Use this to spend well, not to decide what someone may do.</p>
        </div>
      )}
      <section className="block">
        <h3>Models</h3>
        <PathIssues path="models.bindings" />
        <ol className="items">
          {bindings.map((binding, index) => (
            <BindingItem
              key={index}
              binding={binding}
              index={index}
              count={bindings.length}
              onChange={(changes) => patch({ bindings: replaceAt(bindings, index, changes) })}
              onMove={(to) => patch({ bindings: moveItem(bindings, index, to) })}
              onRemove={() => patch({ bindings: bindings.filter((_, i) => i !== index) })}
            />
          ))}
        </ol>
        <AddButton
          onClick={() =>
            patch({
              bindings: [
                ...bindings,
                { id: bindings.length ? freshName("model", bindings.map((b) => b.id)) : "primary", provider: bindings.at(-1)?.provider ?? "ollama", model: "", parameters: NO_PARAMETERS, credential: null, base_url: null, prompt_cache: false },
              ],
            })
          }
        >
          Add model
        </AddButton>
      </section>
      {(value.strategy === "classified" || value.categories.length > 0) && <Categories />}
      {(value.strategy === "rules" || rules.length > 0) && (
        <section className="block">
          <h3>Rules</h3>
          <p className="hint">Checked in order. The first match wins. If none match, the first model answers.</p>
          <PathIssues path="models.rules" />
          <ol className="items">
            {rules.map((rule, index) => (
              <RuleItem
                key={index}
                rule={rule}
                index={index}
                count={rules.length}
                bindings={bindings}
                onChange={(changes) => patch({ rules: replaceAt(rules, index, changes) })}
                onMove={(to) => patch({ rules: moveItem(rules, index, to) })}
                onRemove={() => patch({ rules: rules.filter((_, i) => i !== index) })}
              />
            ))}
          </ol>
          {variable ? (
            <AddButton onClick={() => patch({ rules: [...rules, { ...newCondition(variable), use: bindings[0]?.id ?? "primary" }] })}>
              Add rule
            </AddButton>
          ) : (
            <p className="hint">Rules test a variable. Add one under Instructions first.</p>
          )}
        </section>
      )}
    </>
  );
}

interface RowProps {
  index: number;
  count: number;
  onMove: (to: number) => void;
  onRemove: () => void;
}

const MODEL_HINTS: Partial<Record<Binding["provider"], string>> = {
  ollama: "As “ollama list” shows it.",
  azure: "The name of your deployment.",
};

function keyHint(provider: Binding["provider"]): string {
  const store = "Owners and admins store keys in Settings.";
  if (provider === "openai_compatible" || provider === "self_hosted") return `Leave it out if the server does not ask for one. ${store}`;
  return `Needed to run. ${store}`;
}

function BindingItem({ binding, onChange, ...row }: RowProps & { binding: Binding; onChange: (changes: Partial<Binding>) => void }) {
  const path = `models.bindings[${row.index}]`;
  const p = binding.parameters;
  const parameter = (changes: Partial<Binding["parameters"]>) => onChange({ parameters: { ...p, ...changes } });
  const set = Object.values(p).filter((v) => v !== null && !(Array.isArray(v) && v.length === 0)).length;
  const registry = useQuery(modelsQuery);
  const models = registry.data?.models ?? [];
  const isOllama = binding.provider === "ollama";
  const local = useQuery({ ...localModelsQuery, enabled: isOllama });
  const { workspace } = useWorkspace();
  const keys = useQuery(credentialsQuery(workspace.id));
  const spec = findModel(models, binding.provider, binding.model);
  const api = registry.data?.apis[binding.provider];
  const shown = shownParameters(p, spec ?? api);
  const accepts = (level: (typeof EFFORTS)[number][0]) => (spec ?? api)?.efforts.includes(level) ?? true;
  const address = ADDRESSES[binding.provider];
  const efforts = EFFORTS.filter(([level]) => accepts(level) || level === p.reasoning_effort);
  const suggestions = isOllama
    ? (local.data?.models ?? []).map((m) => [m.id, m.parameter_size] as const)
    : models.filter((m) => m.provider === binding.provider && m.lifecycle !== "retired").map((m) => [m.id, m.name] as const);
  return (
    <ListItem title={binding.id || "Unnamed model"} path={path} {...row}>
      <div className="grid">
        <SelectField
          path={`${path}.provider`}
          label="Provider"
          value={binding.provider}
          options={[["ollama", "Ollama, on this machine"], ["anthropic", "Anthropic"], ["openai", "OpenAI"], ["google_gemini", "Google Gemini"], ["azure", "Azure"], ["openai_compatible", "OpenAI-compatible"], ["self_hosted", "Self-hosted"]]}
          onChange={(provider) => onChange({ provider, credential: null, base_url: null, prompt_cache: false })}
        />
        <TextField path={`${path}.model`} label="Model ID" hint={MODEL_HINTS[binding.provider] ?? "Exactly as the provider writes it."} code suggestions={suggestions} value={binding.model} onChange={(model) => onChange({ model })} />
        <TextField path={`${path}.id`} label="Name in this harness" hint="Rules and categories refer to this name." code value={binding.id} onChange={(id) => onChange({ id })} />
      </div>
      {address && (
        <TextField path={`${path}.base_url`} label="Address" hint={address.hint} placeholder={address.example} code value={binding.base_url ?? ""} onChange={(base_url) => onChange({ base_url: base_url || null })} />
      )}
      {!isOllama && (
        <KeyField
          path={`${path}.credential`}
          value={binding.credential}
          origin={address ? originOf(binding.base_url) : (keys.data?.model_origins[binding.provider] ?? null)}
          hint={keyHint(binding.provider)}
          onChange={(credential) => onChange({ credential })}
        />
      )}
      {isOllama && local.data && <LocalFacts local={local.data} model={binding.model} onPick={(model) => onChange({ model })} />}
      {!isOllama && binding.model && registry.data && <ModelFacts spec={spec} source={registry.data.sources[binding.provider]} />}
      {(binding.provider === "anthropic" || binding.prompt_cache) && (
        <CheckField
          path={`${path}.prompt_cache`}
          label="Cache the start of the prompt"
          hint="Claude keeps the instructions, tools and earlier turns for 5 minutes. Keeping them costs a quarter more, and reading them back costs far less. Worth it when runs follow each other closely or call tools."
          value={binding.prompt_cache}
          onChange={(prompt_cache) => onChange({ prompt_cache })}
        />
      )}
      <details className="more">
        <summary>Parameters ({set ? `${plural(set, "value")} set` : "none set"})</summary>
        <p className="hint">
          Empty means the parameter is not sent.{" "}
          {spec ? `Only what ${spec.name} accepts is offered.` : isOllama ? "Ollama ignores some of these for some models." : "Only what this provider accepts is offered. The model may take less, and is not in the registry to check."}
        </p>
        <div className="grid">
          {shown.has("max_output_tokens") && <NumberField optional path={`${path}.parameters.max_output_tokens`} label="Max output tokens" min={1} value={p.max_output_tokens} onChange={(max_output_tokens) => parameter({ max_output_tokens })} />}
          {shown.has("temperature") && <NumberField optional path={`${path}.parameters.temperature`} label="Temperature" min={0} max={2} step="any" value={p.temperature} onChange={(temperature) => parameter({ temperature })} />}
          {shown.has("top_p") && <NumberField optional path={`${path}.parameters.top_p`} label="Top-p" min={0} max={1} step="any" value={p.top_p} onChange={(top_p) => parameter({ top_p })} />}
          {shown.has("seed") && <NumberField optional path={`${path}.parameters.seed`} label="Seed" value={p.seed} onChange={(seed) => parameter({ seed })} />}
          {shown.has("frequency_penalty") && <NumberField optional path={`${path}.parameters.frequency_penalty`} label="Frequency penalty" min={-2} max={2} step="any" value={p.frequency_penalty} onChange={(frequency_penalty) => parameter({ frequency_penalty })} />}
          {shown.has("presence_penalty") && <NumberField optional path={`${path}.parameters.presence_penalty`} label="Presence penalty" min={-2} max={2} step="any" value={p.presence_penalty} onChange={(presence_penalty) => parameter({ presence_penalty })} />}
          {shown.has("reasoning_effort") && (
            <SelectField
              path={`${path}.parameters.reasoning_effort`}
              label="Reasoning effort"
              hint={spec?.default_effort ? `Not sent means ${spec.default_effort}.` : undefined}
              value={p.reasoning_effort ?? "unset"}
              options={[["unset", "Not sent"], ...efforts]}
              onChange={(effort) => parameter({ reasoning_effort: effort === "unset" ? null : effort })}
            />
          )}
        </div>
        <LinesField path={`${path}.parameters.stop`} label="Stop sequences" hint="One per line." value={p.stop} onChange={(stop) => parameter({ stop })} />
      </details>
    </ListItem>
  );
}

function ModelFacts({ spec, source }: { spec: ModelSpec | undefined; source: { checked_on: string; url: string } | undefined }) {
  if (!spec) return <p className="model-facts">Not in the model registry, so its limits, parameters and price are unknown here.</p>;
  const rows = priceRows(spec.prices, new Date().toISOString().slice(0, 10));
  const cached = rows.some(({ price }) => price.cached_input != null);
  const written = rows.some(({ price }) => price.cache_write != null);
  return (
    <div className="model-facts">
      <p>
        <strong>{spec.name}</strong> holds {compactTokens(spec.context_window)} tokens and returns up to {compactTokens(spec.max_output_tokens)}.
        {spec.lifecycle === "active" && spec.retires_on && ` Its provider may retire it from ${spec.retires_on}.`}
      </p>
      <table>
        <caption>List price in US dollars per million tokens</caption>
        <thead>
          <tr>
            <td />
            <th scope="col">Input</th>
            {cached && <th scope="col">Read from cache</th>}
            {written && <th scope="col">Kept in cache</th>}
            <th scope="col">Output</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(({ label, price }) => (
            <tr key={label}>
              <th scope="row">{label}</th>
              <td>{rate(price.input)}</td>
              {cached && <td>{rate(price.cached_input ?? price.input)}</td>}
              {written && <td>{rate(price.cache_write ?? price.input)}</td>}
              <td>{rate(price.output)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {source && (
        <p>
          <a href={source.url} target="_blank" rel="noreferrer">Provider’s documentation</a>, checked {source.checked_on}.
        </p>
      )}
    </div>
  );
}

function LocalFacts({ local, model, onPick }: { local: LocalModels; model: string; onPick: (model: string) => void }) {
  const { canEdit } = useDraft();
  if (local.problem) return <p className="model-facts" role="status">{local.problem}</p>;
  const found = installed(local.models, model);
  if (found) {
    return (
      <p className="model-facts">
        <strong>{found.id}</strong> is installed: {[found.parameter_size && `${found.parameter_size} parameters`, found.quantization, `${(found.size_bytes / 1e9).toFixed(1)} GB`].filter(Boolean).join(", ")}. It runs on your machine, so there is no price per token.
      </p>
    );
  }
  if (!local.models.length) {
    return <p className="model-facts">Ollama is running but has no models. Install one with <code>ollama pull llama3.2</code>.</p>;
  }
  return (
    <div className="model-facts">
      <p>{model ? <>“{model}” is not installed. Run <code>ollama pull {model}</code>, or use one you have:</> : "Installed on this machine:"}</p>
      <div className="chips">
        {local.models.map((m) => (
          <button key={m.id} type="button" className="button" disabled={!canEdit} onClick={() => onPick(m.id)}>
            <code>{m.id}</code>
          </button>
        ))}
      </div>
    </div>
  );
}

function RuleItem({ rule, bindings, onChange, ...row }: RowProps & { rule: Rule; bindings: Binding[]; onChange: (changes: Partial<Rule>) => void }) {
  const path = `models.rules[${row.index}]`;
  const ids = [...new Set([...bindings.map((b) => b.id), rule.use])];
  return (
    <ListItem title={`Rule ${row.index + 1}`} path={path} {...row}>
      <ConditionFields path={path} condition={rule} onChange={onChange} />
      <SelectField path={`${path}.use`} label="Use model" value={rule.use} options={ids.map((id) => [id, id] as const)} onChange={(use) => onChange({ use })} />
    </ListItem>
  );
}
