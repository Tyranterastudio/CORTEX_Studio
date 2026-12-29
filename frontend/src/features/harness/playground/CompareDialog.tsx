import { useInfiniteQuery, useQueries } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { errorMessage, type HarnessConfig } from "@/api/client";
import { revisionQuery, revisionsQuery } from "@/api/queries";
import { Dialog } from "@/components/Dialog";
import { useWorkspace } from "@/features/shell/workspace";
import { useDraft } from "../builder/draft";
import { plural } from "../lib/modules";
import { changingTools, MOST, type Comparison, type Subject } from "./compare";

interface Choice {
  id: string;
  name: string;
  detail: string;
  /** Why it cannot be chosen. */
  refused?: string | undefined;
}

/** Chooses what to compare. Everything else about the runs is the same. */
export function CompareDialog({ earlier, onStart, onClose }: { earlier: number; onStart: (kind: Comparison["kind"], subjects: Subject[]) => void; onClose: () => void }) {
  const { workspace } = useWorkspace();
  const { harness, dirtyModules } = useDraft();
  const { bindings } = harness.config.models;
  const [kind, setKind] = useState<Comparison["kind"]>(bindings.length > 1 ? "models" : "revisions");
  const [models, setModels] = useState<string[]>(bindings.slice(0, 2).map((b) => b.id));
  const [picked, setPicked] = useState<string[] | null>(null);

  const history = useInfiniteQuery({ ...revisionsQuery(workspace.id, harness.id), enabled: kind === "revisions" });
  const revisions: Choice[] = (history.data?.pages.flatMap((p) => p.items) ?? []).map((r) => ({
    id: String(r.number),
    name: `Revision ${r.number}`,
    detail: r.message || "No description",
    refused: r.error_count ? `Cannot run, it has ${plural(r.error_count, "error")}.` : undefined,
  }));
  const choices: Choice[] = kind === "models" ? bindings.map((b) => ({ id: b.id, name: b.model, detail: b.id })) : revisions;
  const chosen = kind === "models" ? models : (picked ?? revisions.filter((r) => !r.refused).slice(0, 2).map((r) => r.id));
  const choose = kind === "models" ? setModels : setPicked;

  const loaded = useQueries({ queries: (kind === "revisions" ? chosen : []).map((id) => revisionQuery(workspace.id, harness.id, Number(id))) });
  const configs = kind === "models" ? [harness.config] : loaded.flatMap((q) => (q.data ? [q.data.config] : []));
  const problem = history.error ?? loaded.find((q) => q.error)?.error;
  const ready = chosen.length >= 2 && chosen.length <= MOST && (kind === "models" || configs.length === chosen.length);
  const tools = changingTools(configs);
  const local = kind === "models" && bindings.filter((b) => chosen.includes(b.id) && b.provider === "ollama").length > 1;

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!ready) return;
    const subject = ({ id, name, detail }: Choice): Subject =>
      kind === "models"
        ? { revision: harness.head_revision, model: id, name, detail, json: isJson(harness.config) }
        : { revision: Number(id), model: null, name, detail, json: configs.some((c, i) => chosen[i] === id && isJson(c)) };
    onStart(kind, choices.filter((c) => chosen.includes(c.id)).map(subject));
  };

  return (
    <Dialog title="Compare" onClose={onClose}>
      <form className="compare-form" onSubmit={submit}>
        <p>
          Sends your message once to each, with the same values{earlier > 0 && ` and ${plural(earlier, "earlier message")}`}. {plural(Math.max(chosen.length, 2), "run")} in all.
        </p>
        <div className="view-switch" role="group" aria-label="What to compare">
          <button type="button" aria-pressed={kind === "models"} onClick={() => setKind("models")}>Models</button>
          <button type="button" aria-pressed={kind === "revisions"} onClick={() => setKind("revisions")}>Revisions</button>
        </div>
        <p className="hint">
          {kind === "models"
            ? `Each model of revision ${harness.head_revision} answers alone, without routing or fallback. Everything else is the same.`
            : "Each revision runs as it was saved, and chooses its model by its own rules."}
          {dirtyModules.length > 0 && " Your unsaved changes are not in it."}
        </p>
        {choices.length < 2 && !history.isFetching ? (
          <p>{kind === "models" ? "This harness has one model. Add another under Models and routing, then save." : "There is only one revision so far."}</p>
        ) : (
          <fieldset>
            <legend className="field-label">Choose 2 to {MOST}</legend>
            <ul className="compare-choices">
              {choices.map((c) => (
                <li key={c.id}>
                  <label>
                    <input
                      type="checkbox"
                      checked={chosen.includes(c.id)}
                      disabled={!chosen.includes(c.id) && (c.refused !== undefined || chosen.length >= MOST)}
                      onChange={(e) => choose(e.target.checked ? [...chosen, c.id] : chosen.filter((id) => id !== c.id))}
                    />
                    <span>
                      <strong>{c.name}</strong>
                      <span className="hint">{c.refused ?? c.detail}</span>
                    </span>
                  </label>
                </li>
              ))}
            </ul>
            {kind === "revisions" && history.hasNextPage && (
              <button type="button" className="link" disabled={history.isFetchingNextPage} onClick={() => void history.fetchNextPage()}>Show older</button>
            )}
          </fieldset>
        )}
        {kind === "revisions" && history.isPending && <p className="hint" role="status">Loading revisions…</p>}
        {problem && <p className="form-error" role="alert">{errorMessage(problem)}</p>}
        <div role="status">
          {ready && tools.length > 0 && (
            <p className="notice-text">
              <strong>{tools.join(", ")}</strong> {tools.length === 1 ? "changes" : "change"} data. Every run makes its own calls, so the same change could happen {chosen.length} times.
            </p>
          )}
        </div>
        {local && <p className="hint">Models on this machine share it, so running together makes each of them slower.</p>}
        <div className="dialog-actions">
          <button type="button" className="button" onClick={onClose}>Cancel</button>
          <button type="submit" className="button primary" disabled={!ready}>{ready ? `Compare ${plural(chosen.length, kind === "models" ? "model" : "revision")}` : "Compare"}</button>
        </div>
      </form>
    </Dialog>
  );
}

const isJson = (config: HarnessConfig) => config.output.format === "json";
