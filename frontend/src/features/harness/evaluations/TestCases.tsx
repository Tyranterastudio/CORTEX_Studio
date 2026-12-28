import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Copy, Download, Pencil, Plus, Trash2, Upload } from "lucide-react";
import { useRef, useState } from "react";
import { useNavigate } from "react-router";
import { ApiError, call, errorMessage, http, type CaseContent, type CaseSet, type TestCase } from "@/api/client";
import { casesQuery, harnessKeys } from "@/api/queries";
import { ConfirmDialog } from "@/components/Dialog";
import { EmptyState, ErrorState, Loading } from "@/components/feedback";
import { useToast } from "@/components/Toast";
import { useWorkspace } from "@/features/shell/workspace";
import { useDraft } from "../builder/draft";
import { plural } from "../lib/modules";
import { CaseDialog } from "./CaseDialog";
import { fromJsonl, importProblem, toJsonl } from "./cases";
import { fromCsv } from "./csv";
import { TagFilter, Tags } from "./Tags";
import { SetDialog, type SetTask } from "./SetDialog";

const BLANK: CaseContent = { name: "", values: {}, history: [], expect: "answer", checks: [], tags: [] };

/** The cases of one set. Without a set there are none yet, and the first case makes one. */
export function TestCases({ set, base }: { set: CaseSet | null; base: string }) {
  const { workspace, can } = useWorkspace();
  const { harness } = useDraft();
  const client = useQueryClient();
  const toast = useToast();
  const file = useRef<HTMLInputElement>(null);
  const [editing, setEditing] = useState<TestCase | "new" | null>(null);
  const [removing, setRemoving] = useState<TestCase | null>(null);
  const [task, setTask] = useState<SetTask | null>(null);
  const [removingSet, setRemovingSet] = useState(false);
  const [tag, setTag] = useState("");
  const navigate = useNavigate();
  const cases = useQuery(casesQuery(workspace.id, harness.id, set?.id ?? null));
  const canEdit = can("evaluation:write") && harness.archived_at === null;
  const path = { workspace_id: workspace.id, harness_id: harness.id };
  const refresh = () => client.invalidateQueries({ queryKey: harnessKeys.cases(workspace.id, harness.id) });

  const load = useMutation({
    mutationFn: async (chosen: File) => {
      const text = await chosen.text();
      const read = /\.(csv|tsv)$/i.test(chosen.name) ? fromCsv(text, harness.config.instructions.variables) : fromJsonl(text);
      return call(http.POST("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/cases", { params: { path }, body: { set_id: set?.id ?? null, cases: read } }));
    },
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

  const removeSet = useMutation({
    mutationFn: (setId: string) =>
      call(http.DELETE("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/test-sets/{set_id}", { params: { path: { ...path, set_id: setId } } })),
    onSuccess: async () => {
      setRemovingSet(false);
      await navigate(base);
      void refresh();
      toast("Test set removed");
    },
  });

  if (cases.isPending) return <Loading />;
  if (!cases.data) return <ErrorState error={cases.error} onRetry={() => void cases.refetch()} />;

  const download = () => {
    const url = URL.createObjectURL(new Blob([toJsonl(cases.data)], { type: "application/jsonl" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = `${(set?.name ?? "test-cases").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "-")}.jsonl`;
    link.click();
    URL.revokeObjectURL(url);
  };
  const actions = canEdit && (
    <>
      <input
        ref={file}
        type="file"
        accept=".jsonl,.ndjson,.csv,.tsv,application/jsonl,text/csv"
        hidden
        aria-label="JSONL or CSV file"
        onChange={(e) => {
          const chosen = e.target.files?.[0];
          // Cleared, so choosing the same file again after fixing it works.
          if (chosen) load.mutate(chosen);
          e.target.value = "";
        }}
      />
      <button type="button" className="button" disabled={load.isPending} onClick={() => file.current?.click()}><Upload size={15} aria-hidden /> Import</button>
      <button type="button" className="button primary" onClick={() => setEditing("new")}><Plus size={15} aria-hidden /> Add test case</button>
    </>
  );
  const loadProblem = load.error && ((load.error instanceof ApiError && importProblem(load.error.details)) || errorMessage(load.error));

  const tags = [...new Set(cases.data.flatMap((c) => c.tags ?? []))].sort();
  const shown = cases.data.filter((c) => !tags.includes(tag) || c.tags?.includes(tag));
  const setButtons = canEdit && set && (
    <span className="case-buttons">
      <button type="button" className="icon-button" aria-label="Rename test set" onClick={() => setTask({ kind: "rename", of: set })}><Pencil size={16} /></button>
      <button type="button" className="icon-button" aria-label="Copy test set" onClick={() => setTask({ kind: "copy", of: set })}><Copy size={16} /></button>
      <button type="button" className="icon-button" aria-label="Remove test set" onClick={() => setRemovingSet(true)}><Trash2 size={16} /></button>
    </span>
  );

  return (
    <>
      {loadProblem && <p className="form-error" role="alert">Nothing was imported. {loadProblem}</p>}
      {cases.data.length === 0 ? (
        <>
          {set && <header><h2>{set.name}</h2>{setButtons}</header>}
          <EmptyState title="Say what this harness should do" action={actions && <div className="case-actions centred">{actions}</div>}>
            A test case is a message and what has to be true of the result. An evaluation runs every case of one set. You can
            also import a JSONL file, or a CSV file with a user_message column.
          </EmptyState>
        </>
      ) : (
        <>
          <header>
            <h2>{set?.name ?? "Test cases"}</h2>
            {setButtons}
            {tags.length > 0 && <TagFilter tags={tags} value={tag} onChange={setTag} />}
            <div className="case-actions">
              <button type="button" className="button quiet" onClick={download}><Download size={15} aria-hidden /> Export</button>
              {actions}
            </div>
          </header>
          <ul className="case-list">
            {shown.map((c) => (
              <li key={c.id}>
                <div>
                  <h3>{c.name}</h3>
                  <p className="case-message">{String(c.values?.user_message ?? "")}</p>
                  <Tags tags={c.tags ?? []} />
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
      {editing === "new" && <CaseDialog title="New test case" start={BLANK} setId={set?.id ?? null} onClose={() => setEditing(null)} />}
      {editing && editing !== "new" && <CaseDialog title="Edit test case" start={editing} caseId={editing.id} onClose={() => setEditing(null)} />}
      {task && (
        <SetDialog
          task={task}
          onClose={() => setTask(null)}
          onDone={(done) => {
            setTask(null);
            void navigate(`${base}?set=${done.id}`);
          }}
        />
      )}
      {removingSet && set && (
        <ConfirmDialog
          title={`Remove ${set.name}?`}
          body={`This removes the set and its ${plural(cases.data.length, "case")}. Earlier evaluations keep their copy.`}
          confirm="Remove"
          danger
          busy={removeSet.isPending}
          error={removeSet.error ? errorMessage(removeSet.error) : undefined}
          onConfirm={() => removeSet.mutate(set.id)}
          onClose={() => setRemovingSet(false)}
        />
      )}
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
