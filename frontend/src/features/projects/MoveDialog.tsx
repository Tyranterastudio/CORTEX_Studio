import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { call, errorMessage, http, type Harness } from "@/api/client";
import { projectsQuery, refreshAccess } from "@/api/queries";
import { Dialog } from "@/components/Dialog";
import { useToast } from "@/components/Toast";
import { ProjectSelect } from "./ProjectSelect";

export function MoveDialog({ harness, onClose }: { harness: Harness; onClose: () => void }) {
  const client = useQueryClient();
  const toast = useToast();
  const query = useQuery(projectsQuery(harness.workspace_id));
  const projects = query.data ?? [];
  const [target, setTarget] = useState(harness.project_id ?? "");
  const project = projects.find((p) => p.id === target);
  const move = useMutation({
    mutationFn: () =>
      call(
        http.PUT("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/project", {
          params: { path: { workspace_id: harness.workspace_id, harness_id: harness.id } },
          body: { project_id: target || null },
        }),
      ),
    onSuccess: () => {
      toast(project ? `Moved to ${project.name}` : "Taken out of its project");
      void refreshAccess(client, harness.workspace_id);
      onClose();
    },
  });
  return (
    <Dialog title={`Move ${harness.name}`} onClose={onClose}>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          move.mutate();
        }}
      >
        <div className="field">
          <label htmlFor="move-to">Project</label>
          <ProjectSelect id="move-to" projects={projects} value={target} none="No project" onChange={setTarget} />
          <p className="hint" role="status">
            {project?.private
              ? "Only members of this project, and owners and admins of the workspace, will see it."
              : project
                ? "Everyone in the workspace sees it. Members of the project have their role there."
                : "Everyone in the workspace sees it, with their role in the workspace."}
          </p>
        </div>
        {query.data?.length === 0 && <p className="hint">There are no projects yet. Create one in the workspace settings.</p>}
        {(query.error ?? move.error) && <p className="form-error" role="alert">{errorMessage(query.error ?? move.error)}</p>}
        <div className="dialog-actions">
          <button type="button" className="button" onClick={onClose}>Cancel</button>
          <button type="submit" className="button primary" disabled={move.isPending || target === (harness.project_id ?? "")}>Move</button>
        </div>
      </form>
    </Dialog>
  );
}
