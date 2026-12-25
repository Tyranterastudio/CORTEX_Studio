import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Play } from "lucide-react";
import { useState } from "react";
import { NavLink, useNavigate, useParams } from "react-router";
import { call, errorMessage, http } from "@/api/client";
import { casesQuery, evaluationsQuery, harnessKeys } from "@/api/queries";
import { ConfirmDialog } from "@/components/Dialog";
import { TimeAgo } from "@/components/feedback";
import { useWorkspace } from "@/features/shell/workspace";
import { useDraft } from "../builder/draft";
import { plural } from "../lib/modules";
import { Report, STATUS } from "./Report";
import { TestCases } from "./TestCases";

/** Runs a saved revision against its test cases and shows how it did. */
export function EvaluationsPage() {
  const { evaluationId } = useParams();
  const { workspace } = useWorkspace();
  const { harness } = useDraft();
  const base = `/w/${workspace.id}/h/${harness.id}/evaluations`;
  const cases = useQuery(casesQuery(workspace.id, harness.id));
  const evaluations = useQuery(evaluationsQuery(workspace.id, harness.id));

  return (
    <main className="revisions" id="main">
      <section className="revision-list" aria-label="Evaluations">
        <Start cases={cases.data?.length ?? 0} base={base} />
        <NavLink end to={base} className="side-link">
          <strong>Test cases</strong>
          <span className="hint">{cases.data ? plural(cases.data.length, "case") : ""}</span>
        </NavLink>
        <h2>Evaluations</h2>
        {evaluations.error && <p className="error" role="alert">{errorMessage(evaluations.error)}</p>}
        {evaluations.data?.length === 0 && <p className="hint">None yet.</p>}
        <ol reversed>
          {evaluations.data?.map((e) => (
            <li key={e.id}>
              <NavLink to={`${base}/${e.id}`} className="side-link">
                <strong>Revision {e.revision}</strong>
                <span>{e.status === "running" ? `${e.passed + e.failed} of ${e.total} done` : `${e.passed} of ${e.passed + e.failed} passed`}</span>
                <span className="hint">{e.status !== "completed" && `${STATUS[e.status]}, `}<TimeAgo iso={e.started_at} /></span>
              </NavLink>
            </li>
          ))}
        </ol>
      </section>
      <section className="comparison" aria-label={evaluationId ? "Evaluation" : "Test cases"}>
        {evaluationId ? <Report key={evaluationId} id={evaluationId} all={evaluations.data ?? []} /> : <TestCases />}
      </section>
    </main>
  );
}

function Start({ cases, base }: { cases: number; base: string }) {
  const { workspace, can } = useWorkspace();
  const { harness, dirtyModules } = useDraft();
  const client = useQueryClient();
  const navigate = useNavigate();
  const [confirming, setConfirming] = useState(false);
  const start = useMutation({
    mutationFn: () =>
      call(
        http.POST("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/evaluations", {
          params: { path: { workspace_id: workspace.id, harness_id: harness.id } },
          body: { revision: harness.head_revision },
        }),
      ),
    onSuccess: (started) => {
      void client.invalidateQueries({ queryKey: harnessKeys.evaluations(workspace.id, harness.id) });
      setConfirming(false);
      void navigate(`${base}/${started.id}`);
    },
    onError: () => setConfirming(false),
  });
  // These run for real, once for every time the model asks.
  const changing = harness.config.tools.items.filter((t) => t.enabled && t.effect === "write" && t.approval !== "always");
  const finding = [...harness.report.issues.filter((i) => i.severity === "error"), ...harness.report.run_blockers][0];
  const reason = harness.archived_at
    ? "This harness is archived."
    : !can("harness:run")
      ? "Your role can read this harness but not run it."
      : (finding?.message ?? (cases === 0 ? "Add a test case first." : null));

  return (
    <div className="evaluate">
      <button type="button" className="button primary wide" disabled={reason !== null || start.isPending} onClick={() => (changing.length ? setConfirming(true) : start.mutate())}>
        <Play size={14} aria-hidden /> Evaluate revision {harness.head_revision}
      </button>
      {reason ? <p className="hint">{reason}</p> : dirtyModules.length > 0 && <p className="hint">Your unsaved changes are not in it.</p>}
      {start.error && <p className="error" role="alert">{errorMessage(start.error)}</p>}
      {confirming && (
        <ConfirmDialog
          title="Let the tools make real changes?"
          body={`The model can call ${changing.map((t) => t.name).join(", ")} in every one of ${plural(cases, "case")}. These calls change data and do not ask you first. Calls that need approval are declined.`}
          confirm="Evaluate"
          busy={start.isPending}
          onConfirm={() => start.mutate()}
          onClose={() => setConfirming(false)}
        />
      )}
    </div>
  );
}
