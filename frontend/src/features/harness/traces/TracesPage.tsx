import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { NavLink, useParams } from "react-router";
import { errorMessage } from "@/api/client";
import { runPagesQuery, usageQuery, type RunFilter } from "@/api/queries";
import { TimeAgo } from "@/components/feedback";
import { useWorkspace } from "@/features/shell/workspace";
import { useDraft } from "../builder/draft";
import { plural } from "../lib/modules";
import { duration, statusLabel } from "../playground/RunTimeline";
import { TraceView } from "./TraceView";
import { UsageView } from "./UsageView";

/** What past runs did, one at a time or added up. */
export function TracesPage() {
  const { runId } = useParams();
  const { workspace } = useWorkspace();
  const { harness } = useDraft();
  const [filter, setFilter] = useState<RunFilter>({});
  const base = `/w/${workspace.id}/h/${harness.id}/traces`;
  const runs = useInfiniteQuery(runPagesQuery(workspace.id, harness.id, filter));
  const models = useQuery(usageQuery(workspace.id, harness.id, 90)).data?.models ?? [];
  const items = runs.data?.pages.flatMap((p) => p.items) ?? [];
  const unfinished = runs.data?.pages[0]?.unfinished ?? 0;
  const filtered = Boolean(filter.outcome ?? filter.model);

  return (
    <main className="revisions" id="main">
      <section className="revision-list" aria-label="Runs">
        <NavLink end to={base} className="side-link">
          <strong>Usage</strong>
          <span className="hint">All runs added up</span>
        </NavLink>
        <h2>Runs</h2>
        <div className="run-filters">
          <select aria-label="Result" value={filter.outcome ?? ""} onChange={(e) => setFilter(({ model }) => pruned({ model, outcome: e.target.value }))}>
            <option value="">Any result</option>
            <option value="completed">Completed</option>
            <option value="unsuccessful">Not completed</option>
          </select>
          {models.length > 1 && (
            <select aria-label="Model" value={filter.model ?? ""} onChange={(e) => setFilter(({ outcome }) => pruned({ outcome, model: e.target.value }))}>
              <option value="">Any model</option>
              {models.map((m) => <option key={m.model}>{m.model}</option>)}
            </select>
          )}
        </div>
        {runs.error && <p className="error" role="alert">{errorMessage(runs.error)}</p>}
        {unfinished > 0 && <p className="hint">{unfinished === 1 ? "1 background run is waiting or running. It is" : `${plural(unfinished, "background run")} are waiting or running. They are`} listed here once ended.</p>}
        {runs.data && items.length === 0 && (filtered || unfinished === 0) && <p className="hint">{filtered ? "No run matches." : "None yet. Run the harness in the Playground."}</p>}
        <ol reversed>
          {items.map((run) => (
            <li key={run.id}>
              <NavLink to={`${base}/${run.id}`} className="side-link">
                <span className="run-line"><strong className={run.status === "completed" ? "" : "bad"}>{statusLabel(run.status)}</strong> <span>{duration(run.duration_ms)}</span></span>
                <span className="hint">{run.model ?? (run.model_calls === null ? "Model not known" : "No model")}, revision {run.revision}</span>
                <span className="hint"><TimeAgo iso={run.started_at} /></span>
              </NavLink>
            </li>
          ))}
        </ol>
        {runs.hasNextPage && <button type="button" className="button" disabled={runs.isFetchingNextPage} onClick={() => void runs.fetchNextPage()}>Show older</button>}
      </section>
      <section className="comparison" aria-label={runId ? "Trace" : "Usage"}>
        {runId ? <TraceView key={runId} runId={runId} /> : <UsageView />}
      </section>
    </main>
  );
}

function pruned({ outcome, model }: { outcome?: string | undefined; model?: string | undefined }): RunFilter {
  return {
    ...(outcome ? { outcome: outcome as NonNullable<RunFilter["outcome"]> } : {}),
    ...(model ? { model } : {}),
  };
}
