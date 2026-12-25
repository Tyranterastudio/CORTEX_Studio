import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, Pencil, Plus, Trash2, Upload } from "lucide-react";
import { useRef, useState } from "react";
import { ApiError, call, errorMessage, http, type CaseContent, type TestCase } from "@/api/client";
import { casesQuery, harnessKeys } from "@/api/queries";
import { ConfirmDialog } from "@/components/Dialog";
import { EmptyState, ErrorState, Loading } from "@/components/feedback";
import { useToast } from "@/components/Toast";
import { useWorkspace } from "@/features/shell/workspace";
import { useDraft } from "../builder/draft";
import { plural } from "../lib/modules";
import { CaseDialog } from "./CaseDialog";
import { fromJsonl, importProblem, toJsonl } from "./cases";

const BLANK: CaseContent = { name: "", values: {}, history: [], expect: "answer", checks: [] };

export function TestCases() {
  const { workspace, can } = useWorkspace();
  const { harness } = useDraft();
  const client = useQueryClient();
  const toast = useToast();
  const file = useRef<HTMLInputElement>(null);
  const [editing, setEditing] = useState<TestCase | "new" | null>(null);
  const [removing, setRemoving] = useState<TestCase | null>(null);
  const cases = useQuery(casesQuery(workspace.id, harness.id));
  const canEdit = can("evaluation:write") && harness.archived_at === null;
  const path = { workspace_id: workspace.id, harness_id: harness.id };
  const refresh = () => client.invalidateQueries({ queryKey: harnessKeys.cases(workspace.id, harness.id) });

  const load = useMutation({
    mutationFn: async (chosen: File) =>
      call(http.POST("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/cases", { params: { path }, body: { cases: fromJsonl(await chosen.text()) } })),
    onSuccess: (added) => {
      void refresh();
      toast(`Added ${plural(added.length, "test case")}`);
    },
  });
  const remove = useMutation({
    mutationFn: (caseId: string) =>
      call(http.DELETE("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/cases/{case_id}", { params: { path: { ...path, case_id: caseId } } })),
    onSuccess: () => {
      void refresh();
      setRemoving(null);
      toast("Test case removed");
    },
  });

  if (cases.isPending) return <Loading />;
  if (!cases.data) return <ErrorState error={cases.error} onRetry={() => void cases.refetch()} />;

  const download = () => {
    const url = URL.createObjectURL(new Blob([toJsonl(cases.data)], { type: "application/jsonl" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = "test-cases.jsonl";
    link.click();
    URL.revokeObjectURL(url);
  };
  const actions = canEdit && (
    <>
      <input
        ref={file}
        type="file"
        accept=".jsonl,.ndjson,application/jsonl"
        hidden
        aria-label="JSONL file"
        onChange={(e) => {
          const chosen = e.target.files?.[0];
          // Cleared, so choosing the same file again after fixing it works.
          if (chosen) load.mutate(chosen);
          e.target.value = "";
        }}
      />
      <button type="button" className="button" disabled={load.isPending} onClick={() => file.current?.click()}><Upload size={15} aria-hidden /> Import JSONL</button>
      <button type="button" className="button primary" onClick={() => setEditing("new")}><Plus size={15} aria-hidden /> Add test case</button>
    </>
  );
  const loadProblem = load.error && ((load.error instanceof ApiError && importProblem(load.error.details)) || errorMessage(load.error));

  return (
    <>
      {loadProblem && <p className="form-error" role="alert">Nothing was imported. {loadProblem}</p>}
      {cases.data.length === 0 ? (
        <EmptyState title="Say what this harness should do" action={actions && <div className="case-actions centred">{actions}</div>}>
          A test case is a message and what has to be true of the result. Every evaluation runs all of them.
        </EmptyState>
      ) : (
        <>
          <header>
            <h2>Test cases</h2>
            <div className="case-actions">
              <button type="button" className="button quiet" onClick={download}><Download size={15} aria-hidden /> Export</button>
              {actions}
            </div>
          </header>
          <ul className="case-list">
            {cases.data.map((c) => (
              <li key={c.id}>
                <div>
                  <h3>{c.name}</h3>
                  <p className="case-message">{String(c.values?.user_message ?? "")}</p>
                </div>
                <span className="hint">{c.expect === "blocked" ? "Should be blocked" : "Should answer"}{c.checks?.length ? `, ${plural(c.checks.length, "check")}` : ""}</span>
                {canEdit && (
                  <span className="case-buttons">
                    <button type="button" className="icon-button" aria-label={`Edit ${c.name}`} onClick={() => setEditing(c)}><Pencil size={16} /></button>
                    <button type="button" className="icon-button" aria-label={`Remove ${c.name}`} onClick={() => setRemoving(c)}><Trash2 size={16} /></button>
                  </span>
                )}
              </li>
            ))}
          </ul>
        </>
      )}
      {editing === "new" && <CaseDialog title="New test case" start={BLANK} onClose={() => setEditing(null)} />}
      {editing && editing !== "new" && <CaseDialog title="Edit test case" start={editing} caseId={editing.id} onClose={() => setEditing(null)} />}
      {removing && (
        <ConfirmDialog
          title={`Remove ${removing.name}?`}
          body="Later evaluations will not run it. Earlier ones keep their copy."
          confirm="Remove"
          danger
          busy={remove.isPending}
          error={remove.error ? errorMessage(remove.error) : undefined}
          onConfirm={() => remove.mutate(removing.id)}
          onClose={() => setRemoving(null)}
        />
      )}
    </>
  );
}
