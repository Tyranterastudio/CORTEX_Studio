import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useId, useState, type FormEvent } from "react";
import { ApiError, call, errorMessage, http, type Releases } from "@/api/client";
import { harnessKeys, readinessQuery } from "@/api/queries";
import { Dialog } from "@/components/Dialog";
import { useToast } from "@/components/Toast";
import { useWorkspace } from "@/features/shell/workspace";
import { useDraft } from "../builder/draft";
import { changesText } from "../evaluations/bars";

export type ReleaseTask =
  | { kind: "stage" }
  | { kind: "promote"; revision: number }
  | { kind: "rollback"; earlier: number[] }
  | { kind: "withdraw"; stage: "staging" | "production"; revision: number };

/** Confirms one change to a stage, with a note for the history. The server checks it again. */
export function ReleaseDialog({ task, now, onClose }: { task: ReleaseTask; now: Releases; onClose: () => void }) {
  const id = useId();
  const { workspace } = useWorkspace();
  const { harness, dirtyModules } = useDraft();
  const client = useQueryClient();
  const toast = useToast();
  const [note, setNote] = useState("");
  const options =
    task.kind === "stage"
      ? Array.from({ length: Math.min(harness.head_revision, 100) }, (_, i) => harness.head_revision - i).filter((n) => n !== now.staging)
      : task.kind === "rollback"
        ? task.earlier
        : [];
  const [chosen, setChosen] = useState(options[0]);
  const revision = task.kind === "stage" || task.kind === "rollback" ? chosen : task.revision;
  const stage = task.kind === "stage" ? "staging" : task.kind === "withdraw" ? task.stage : "production";
  // Kept from when the dialog opened, so a change by someone else meanwhile is not overwritten.
  const [replaces] = useState(now[stage]);
  const check = useQuery({ ...readinessQuery(workspace.id, harness.id, "staging", chosen ?? 0), enabled: task.kind === "stage" && chosen !== undefined });
  const evidence = useQuery({ ...readinessQuery(workspace.id, harness.id, "production", revision ?? 0), enabled: task.kind === "promote" }).data?.evidence ?? [];
  const outdated = evidence.flatMap((e) => (e.set_since && changesText(e.set_since) ? [{ id: e.evaluation_id, name: e.set_name, changes: changesText(e.set_since) }] : []));

  const save = useMutation({
    mutationFn: () => {
      const params = { path: { workspace_id: workspace.id, harness_id: harness.id } };
      if (task.kind === "withdraw") return call(http.POST("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/releases/withdraw", { params, body: { stage, replaces, note } }));
      if (revision === undefined) throw new Error("Choose a revision.");
      if (task.kind === "rollback") return call(http.POST("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/releases/rollback", { params, body: { revision, replaces, note } }));
      return call(http.POST("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/releases", { params, body: { stage, revision, replaces, note } }));
    },
    onSettled: () => client.invalidateQueries({ queryKey: harnessKeys.releases(workspace.id, harness.id) }),
    onSuccess: (done) => {
      toast(done.revision === null ? `Took revision ${done.replaced} out of ${done.stage}` : `Revision ${done.revision} is in ${done.stage}`);
      onClose();
    },
  });

  const words = {
    stage: { title: "Put a revision in staging", button: "Put in staging", text: now.staging === null ? "Requests for staging will run it." : `It takes the place of revision ${now.staging}. Requests for staging will run it.` },
    promote: { title: `Promote revision ${revision} to production?`, button: "Promote", text: now.production === null ? "It starts serving every request for production." : `It takes the place of revision ${now.production}, for every request that starts from now on.` },
    rollback: { title: "Roll back production", button: "Roll back", text: `The revision you choose has been in production before, so it is not checked against the release bars again.${now.production === null ? "" : ` It takes the place of revision ${now.production}.`}` },
    withdraw: { title: `Take revision ${revision} out of ${stage}?`, button: "Take out", text: `Requests for ${stage} are refused until another revision takes its place.` },
  }[task.kind];
  const problem = task.kind === "stage" ? check.data?.problems[0] : undefined;
  const submit = (event: FormEvent) => {
    event.preventDefault();
    save.mutate();
  };

  return (
    <Dialog title={words.title} onClose={onClose}>
      <form onSubmit={submit}>
        <p className="dialog-text">{words.text}</p>
        {outdated.length > 0 && (
          <div className="notice-text release-outdated">
            <p>Test cases have changed since revision {revision} was evaluated. The evaluation still counts.</p>
            <ul>{outdated.map((o) => <li key={o.id}>{o.name}: {o.changes}</li>)}</ul>
          </div>
        )}
        {options.length > 0 && (
          <div className="field">
            <label htmlFor={`${id}-revision`}>Revision</label>
            <select id={`${id}-revision`} value={chosen} onChange={(e) => setChosen(Number(e.target.value))}>
              {options.map((n) => <option key={n} value={n}>Revision {n}{n === harness.head_revision ? ", the latest" : ""}</option>)}
            </select>
          </div>
        )}
        {task.kind === "stage" && dirtyModules.length > 0 && <p className="hint">Your unsaved changes are not in any revision.</p>}
        <div className="field">
          <label htmlFor={`${id}-note`}>Note</label>
          <input id={`${id}-note`} type="text" maxLength={500} placeholder="Why, for the history" value={note} onChange={(e) => setNote(e.target.value)} />
        </div>
        {problem && <p className="form-error">It cannot run yet. {problem}</p>}
        {save.error && <p className="form-error" role="alert">{save.error instanceof ApiError && Array.isArray(save.error.details) ? save.error.details.join(" ") : errorMessage(save.error)}</p>}
        <div className="dialog-actions">
          <button type="button" className="button" onClick={onClose}>Cancel</button>
          <button type="submit" className={task.kind === "withdraw" ? "button danger" : "button primary"} disabled={save.isPending || revision === undefined || problem !== undefined}>{words.button}</button>
        </div>
      </form>
    </Dialog>
  );
}
