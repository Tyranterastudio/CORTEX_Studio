import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useId, useState, type FormEvent } from "react";
import { call, errorMessage, http, type CaseSet } from "@/api/client";
import { harnessKeys } from "@/api/queries";
import { Dialog } from "@/components/Dialog";
import { useWorkspace } from "@/features/shell/workspace";
import { useDraft } from "../builder/draft";

export type SetTask = { kind: "new" } | { kind: "copy" | "rename"; of: CaseSet };

const WORDS = {
  new: { title: "New test set", button: "Add test set" },
  copy: { title: "Copy test set", button: "Copy test set" },
  rename: { title: "Rename test set", button: "Rename" },
};

/** Names a new test set, a copy of one, or one that exists. */
export function SetDialog({ task, onDone, onClose }: { task: SetTask; onDone: (set: CaseSet) => void; onClose: () => void }) {
  const id = useId();
  const { workspace } = useWorkspace();
  const { harness } = useDraft();
  const client = useQueryClient();
  const [name, setName] = useState(task.kind === "new" ? "" : task.kind === "copy" ? `${task.of.name} copy`.slice(0, 100) : task.of.name);
  const words = WORDS[task.kind];
  const save = useMutation({
    mutationFn: () => {
      const path = { workspace_id: workspace.id, harness_id: harness.id };
      return task.kind === "rename"
        ? call(http.PATCH("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/test-sets/{set_id}", { params: { path: { ...path, set_id: task.of.id } }, body: { name } }))
        : call(http.POST("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/test-sets", { params: { path }, body: { name, copy_of: task.kind === "copy" ? task.of.id : null } }));
    },
    onSuccess: async (set) => {
      await client.invalidateQueries({ queryKey: harnessKeys.cases(workspace.id, harness.id) });
      onDone(set);
    },
  });
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (name.trim()) save.mutate();
  };
  return (
    <Dialog title={words.title} onClose={onClose}>
      <form onSubmit={submit}>
        <div className="field">
          <label htmlFor={id}>Name</label>
          <input id={id} type="text" required maxLength={100} value={name} onChange={(e) => setName(e.target.value)} />
        </div>
        {save.error && <p className="form-error" role="alert">{errorMessage(save.error)}</p>}
        <div className="dialog-actions">
          <button type="button" className="button" onClick={onClose}>Cancel</button>
          <button type="submit" className="button primary" disabled={!name.trim() || save.isPending}>{words.button}</button>
        </div>
      </form>
    </Dialog>
  );
}
