import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { useId, useState, type FormEvent } from "react";
import { call, errorMessage, http, type CaseContent } from "@/api/client";
import { caseSetsQuery, harnessKeys } from "@/api/queries";
import { Dialog } from "@/components/Dialog";
import { useToast } from "@/components/Toast";
import { useWorkspace } from "@/features/shell/workspace";
import { useDraft } from "../builder/draft";
import { ValueField, valueHint } from "../builder/PreviewDialog";
import { plural } from "../lib/modules";
import { parseTestValues } from "../lib/testValues";
import { CHECKS, checkOf, draftOf, tagsOf, type Check, type CheckDraft, type CheckKind } from "./cases";

/** Adds a test case to `setId`, or changes the one with `caseId`. Without either, it asks for the set. `notes` say what `start` leaves out. */
export function CaseDialog({ title, start, notes = [], setId, caseId, onClose }: { title: string; start: CaseContent; notes?: string[]; setId?: string | null; caseId?: string; onClose: () => void }) {
  const id = useId();
  const { workspace } = useWorkspace();
  const { harness } = useDraft();
  const toast = useToast();
  const client = useQueryClient();
  const { instructions } = harness.config;
  const [name, setName] = useState(start.name);
  const [inputs, setInputs] = useState<Record<string, string>>(() =>
    Object.fromEntries(Object.entries(start.values ?? {}).map(([k, v]) => [k, typeof v === "string" ? v : JSON.stringify(v)])),
  );
  const [history, setHistory] = useState(start.history ?? []);
  const [blocked, setBlocked] = useState(start.expect === "blocked");
  const [drafts, setDrafts] = useState<CheckDraft[]>(() => (start.checks ?? []).map(draftOf));
  const [tags, setTags] = useState((start.tags ?? []).join(", "));
  const asksSet = setId === undefined && !caseId;
  const sets = useQuery({ ...caseSetsQuery(workspace.id, harness.id), enabled: asksSet });
  const [chosenSet, setChosenSet] = useState<string | null>(setId ?? null);
  const [tried, setTried] = useState(false);

  const save = useMutation({
    mutationFn: async (body: CaseContent) => {
      const path = { workspace_id: workspace.id, harness_id: harness.id };
      if (caseId) {
        await call(http.PUT("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/cases/{case_id}", { params: { path: { ...path, case_id: caseId } }, body }));
      } else {
        await call(http.POST("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/cases", { params: { path }, body: { set_id: chosenSet, cases: [body] } }));
      }
    },
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: harnessKeys.cases(workspace.id, harness.id) });
      toast(caseId ? "Test case saved" : "Test case added");
      onClose();
    },
  });

  const { values, problems } = parseTestValues(instructions.variables, inputs);
  const usable = drafts.filter((d) => !blocked || !CHECKS[d.kind].answerOnly);
  const checks = usable.map(checkOf);
  const complete = Boolean(name.trim() && inputs.user_message?.trim()) && !Object.keys(problems).length && checks.every((c) => typeof c !== "string");
  const templates = [instructions.system, instructions.developer, instructions.task, ...instructions.conditional.map((c) => c.text)].join("\n");
  const setInput = (key: string, text: string) => setInputs((current) => ({ ...current, [key]: text }));
  const change = (index: number, changes: Partial<CheckDraft>) => setDrafts((all) => all.map((d, i) => (i === index ? { ...d, ...changes } : d)));

  const submit = (event: FormEvent) => {
    event.preventDefault();
    setTried(true);
    if (!complete) return;
    save.mutate({ name, values: values as CaseContent["values"], history, expect: blocked ? "blocked" : "answer", checks: checks as Check[], tags: tagsOf(tags) });
  };

  return (
    <Dialog wide title={title} onClose={onClose}>
      <form onSubmit={submit} noValidate>
        {notes.length > 0 && <div className="notice-text case-notes">{notes.map((note) => <p key={note}>{note}</p>)}</div>}
        <div className="case-form">
          <section aria-label="What is sent">
            <div className="field">
              <label htmlFor={`${id}-name`}>Name</label>
              <input id={`${id}-name`} type="text" value={name} maxLength={200} aria-invalid={(tried && !name.trim()) || undefined} onChange={(e) => setName(e.target.value)} />
            </div>
            <div className="field">
              <label htmlFor={`${id}-message`}>User message</label>
              <textarea id={`${id}-message`} rows={4} value={inputs.user_message ?? ""} aria-invalid={(tried && !inputs.user_message?.trim()) || undefined} onChange={(e) => setInput("user_message", e.target.value)} />
            </div>
            <div className="field">
              <label htmlFor={`${id}-tags`}>Tags</label>
              <input id={`${id}-tags`} type="text" placeholder="smoke, refunds" value={tags} onChange={(e) => setTags(e.target.value)} />
            </div>
            {asksSet && (sets.data?.length ?? 0) > 1 && (
              <div className="field">
                <label htmlFor={`${id}-set`}>Test set</label>
                <select id={`${id}-set`} value={chosenSet ?? sets.data?.[0]?.id} onChange={(e) => setChosenSet(e.target.value)}>
                  {sets.data?.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
                </select>
              </div>
            )}
            {history.length > 0 && (
              <p className="case-history">
                Follows {plural(history.length, "earlier message")}.{" "}
                <button type="button" className="link" onClick={() => setHistory([])}>Start fresh instead</button>
              </p>
            )}
            {templates.includes("retrieved_context") && <ValueField label="Retrieved context" value={inputs.retrieved_context ?? ""} onChange={(text) => setInput("retrieved_context", text)} />}
            {instructions.variables.filter((v) => !v.sensitive).map((v) => (
              <ValueField key={v.name} label={v.name} hint={valueHint(v)} value={inputs[v.name] ?? ""} problem={problems[v.name]} onChange={(text) => setInput(v.name, text)} />
            ))}
          </section>
          <section aria-label="What has to be true">
            <div className="field">
              <label htmlFor={`${id}-expect`}>The harness should</label>
              <select id={`${id}-expect`} value={blocked ? "blocked" : "answer"} onChange={(e) => setBlocked(e.target.value === "blocked")}>
                <option value="answer">Answer</option>
                <option value="blocked">Be blocked by a guardrail</option>
              </select>
            </div>
            <h3>Checks</h3>
            <p className="hint">{usable.length ? "All of them have to hold." : `Without checks, it passes when it is ${blocked ? "blocked" : "answered"}.`}</p>
            <ul className="check-list">
              {drafts.map((draft, index) => {
                if (blocked && CHECKS[draft.kind].answerOnly) return null;
                const outcome = checkOf(draft);
                return <CheckRow key={draft.id} draft={draft} blocked={blocked} problem={tried && typeof outcome === "string" ? outcome : null} onChange={(c) => change(index, c)} onRemove={() => setDrafts((all) => all.filter((_, i) => i !== index))} />;
              })}
            </ul>
            <button type="button" className="button" disabled={usable.length >= 20} onClick={() => setDrafts((all) => [...all, { id: crypto.randomUUID(), kind: blocked ? "max_duration" : "contains", path: "", value: "" }])}>
              <Plus size={15} aria-hidden /> Add check
            </button>
          </section>
        </div>
        {tried && !complete && <p className="form-error" role="alert">Fill in the fields marked as errors.</p>}
        {save.error && <p className="form-error" role="alert">{errorMessage(save.error)}</p>}
        <div className="dialog-actions">
          <button type="button" className="button" onClick={onClose}>Cancel</button>
          <button type="submit" className="button primary" disabled={save.isPending}>{caseId ? "Save test case" : "Add test case"}</button>
        </div>
      </form>
    </Dialog>
  );
}

function CheckRow({ draft, blocked, problem, onChange, onRemove }: { draft: CheckDraft; blocked: boolean; problem: string | null; onChange: (changes: Partial<CheckDraft>) => void; onRemove: () => void }) {
  const id = useId();
  const { harness } = useDraft();
  const info = CHECKS[draft.kind];
  const judge = harness.config.models.bindings.find((b) => b.id === harness.config.evaluation.judge);
  const suggestions = draft.kind.startsWith("tool_")
    ? harness.config.tools.items.map((t) => t.name)
    : draft.kind === "model_used"
      ? harness.config.models.bindings.map((b) => b.model)
      : [];
  return (
    <li>
      <div className="check-head">
        <select aria-label="Kind of check" value={draft.kind} onChange={(e) => onChange({ kind: e.target.value as CheckKind })}>
          {(Object.keys(CHECKS) as CheckKind[]).filter((k) => !blocked || !CHECKS[k].answerOnly).map((k) => <option key={k} value={k}>{CHECKS[k].label}</option>)}
        </select>
        <button type="button" className="icon-button" aria-label="Remove check" onClick={onRemove}><Trash2 size={16} /></button>
      </div>
      {draft.kind === "field_equals" && (
        <input type="text" className="code" aria-label="Field" placeholder="customer.email or items.0.name" value={draft.path} aria-invalid={(problem !== null && !draft.path.trim()) || undefined} onChange={(e) => onChange({ path: e.target.value })} />
      )}
      {draft.kind === "judged" ? (
        <>
          <textarea rows={2} aria-label={info.field} placeholder="It apologises and says what happens next." maxLength={2000} value={draft.value} aria-invalid={problem !== null || undefined} aria-describedby={`${id}-judge${problem ? ` ${id}-problem` : ""}`} onChange={(e) => onChange({ value: e.target.value })} />
          <p className="hint" id={`${id}-judge`}>{judge ? `${judge.model} gives an opinion, which can be wrong.` : "Choose the model that judges in the Builder, under Evaluation."}</p>
        </>
      ) : (
        <input type="text" aria-label={info.field} placeholder={draft.kind === "field_equals" ? "Text, 42, true or null" : info.field} inputMode={draft.kind === "max_duration" ? "numeric" : undefined} list={suggestions.length ? `${id}-list` : undefined} value={draft.value} aria-invalid={problem !== null || undefined} aria-describedby={problem ? `${id}-problem` : undefined} onChange={(e) => onChange({ value: e.target.value })} />
      )}
      <datalist id={`${id}-list`}>{suggestions.map((s) => <option key={s} value={s} />)}</datalist>
      {problem && <p className="field-issues error" id={`${id}-problem`}>{problem}</p>}
    </li>
  );
}
