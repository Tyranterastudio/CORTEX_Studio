import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Play, Plus } from "lucide-react";
import { useState } from "react";
import { Link, NavLink, useNavigate, useParams, useSearchParams } from "react-router";
import { call, errorMessage, http, type CaseSet } from "@/api/client";
import { caseSetsQuery, evaluationsQuery, harnessKeys } from "@/api/queries";
import { ConfirmDialog } from "@/components/Dialog";
import { ErrorState, Loading, TimeAgo } from "@/components/feedback";
import { useWorkspace } from "@/features/shell/workspace";
import { useDraft } from "../builder/draft";
import { plural } from "../lib/modules";
import { SetDialog } from "./SetDialog";
import { Report, statusText } from "./Report";
import { TestCases } from "./TestCases";

/** Runs a saved revision against its test cases and shows how it did. */
export function EvaluationsPage() {
  const { evaluationId } = useParams();
  const { workspace } = useWorkspace();
  const { harness } = useDraft();
  const base = `/w/${workspace.id}/h/${harness.id}/evaluations`;
  const { can } = useWorkspace();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const [adding, setAdding] = useState(false);
  const sets = useQuery(caseSetsQuery(workspace.id, harness.id));
  const evaluations = useQuery(evaluationsQuery(workspace.id, harness.id));

  // On a report, that is the set it ran, so running it again needs no choice.
  const wanted = evaluationId ? evaluations.data?.find((e) => e.id === evaluationId)?.set_id : params.get("set");
  const set = sets.data?.find((s) => s.id === wanted) ?? sets.data?.[0] ?? null;
  const number = Number(params.get("revision"));
  const asked = !evaluationId && Number.isInteger(number) && number > 0 && number < harness.head_revision ? number : harness.head_revision;
  const several = (sets.data?.length ?? 0) > 1;

  return (
    <main className="revisions" id="main">
      <section className="revision-list" aria-label="Evaluations">
        <Start set={set} named={several} base={base} revision={asked} />
        <div className="side-head">
          <h2>Test sets</h2>
          {can("evaluation:write") && harness.archived_at === null && set && (
            <button type="button" className="icon-button" aria-label="New test set" onClick={() => setAdding(true)}><Plus size={16} /></button>
          )}
        </div>
        {sets.data?.length === 0 && <p className="hint">None yet. Your first test case makes one.</p>}
        <ul>
          {sets.data?.map((s) => {
            const open = !evaluationId && s.id === set?.id;
            return (
              <li key={s.id}>
                <Link to={`${base}?set=${s.id}${asked === harness.head_revision ? "" : `&revision=${asked}`}`} className={open ? "side-link active" : "side-link"} aria-current={open ? "page" : undefined}>
                  <strong>{s.name}</strong>
                  <span className="hint">{plural(s.cases, "case")}</span>
                </Link>
              </li>
            );
          })}
        </ul>
        <h2>Evaluations</h2>
        {evaluations.error && <p className="error" role="alert">{errorMessage(evaluations.error)}</p>}
        {evaluations.data?.length === 0 && <p className="hint">None yet.</p>}
        <ol reversed>
          {evaluations.data?.map((e) => (
            <li key={e.id}>
              <NavLink to={`${base}/${e.id}`} className="side-link">
                <strong>Revision {e.revision}</strong>
                <span>{e.status === "running" ? `${e.passed + e.failed} of ${e.total} done` : `${e.passed} of ${e.passed + e.failed} passed`}</span>
                <span className="hint">{several && `${e.set_name}, `}{e.status !== "completed" && `${statusText(e)}, `}<TimeAgo iso={e.started_at} /></span>
              </NavLink>
            </li>
          ))}
        </ol>
      </section>
      <section className="comparison" aria-label={evaluationId ? "Evaluation" : "Test cases"}>
        {evaluationId ? <Report key={evaluationId} id={evaluationId} all={evaluations.data ?? []} /> : sets.data ? <TestCases key={set?.id} set={set} base={base} /> : sets.error ? <ErrorState error={sets.error} onRetry={() => void sets.refetch()} /> : <Loading />}
      </section>
      {adding && (
        <SetDialog
          task={{ kind: "new" }}
          onClose={() => setAdding(false)}
          onDone={(added) => {
            setAdding(false);
            void navigate(`${base}?set=${added.id}`);
          }}
        />
      )}
    </main>
  );
}

function Start({ set, named, base, revision }: { set: CaseSet | null; named: boolean; base: string; revision: number }) {
  const cases = set?.cases ?? 0;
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
          body: { revision, set_id: set?.id ?? null },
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
  // The report at hand is about the latest revision. The server checks any other.
  const latest = revision === harness.head_revision;
  const finding = [...harness.report.issues.filter((i) => i.severity === "error"), ...harness.report.run_blockers][0];
  const reason = harness.archived_at
    ? "This harness is archived."
    : !can("harness:run")
      ? "Your role can read this harness but not run it."
      : ((latest && finding?.message) || (cases === 0 ? "Add a test case first." : null));

  return (
    <div className="evaluate">
      <button type="button" className="button primary wide" disabled={reason !== null || start.isPending} onClick={() => (changing.length ? setConfirming(true) : start.mutate())}>
        <Play size={14} aria-hidden /> Evaluate revision {revision}
      </button>
      {reason ? <p className="hint">{reason}</p> : dirtyModules.length > 0 && <p className="hint">Your unsaved changes are not in it.</p>}
      {!reason && named && set && <p className="hint">Runs {set.name}, {plural(cases, "case")}.</p>}
      {!latest && <p className="hint">Not the latest. <Link to={set ? `${base}?set=${set.id}` : base}>Use revision {harness.head_revision} instead</Link></p>}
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
