import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { call, errorMessage, http, type Project, type ProjectMember, type ProjectRole } from "@/api/client";
import { projectMembersQuery, refreshAccess } from "@/api/queries";
import { ErrorState, Loading } from "@/components/feedback";
import { useToast } from "@/components/Toast";
import { useWorkspace } from "@/features/shell/workspace";

const ROLES: { value: ProjectRole; label: string }[] = [
  { value: "developer", label: "Developer" },
  { value: "evaluator", label: "Evaluator" },
  { value: "operator", label: "Operator" },
  { value: "viewer", label: "Viewer" },
];
const over = (role: string) => role === "owner" || role === "admin";

/** Who has a role of their own in a project. For those who may change that. */
export function ProjectMembers({ project }: { project: Project }) {
  const { workspace } = useWorkspace();
  const client = useQueryClient();
  const toast = useToast();
  const [person, setPerson] = useState("");
  const [role, setRole] = useState<ProjectRole>("developer");
  const members = useQuery(projectMembersQuery(workspace.id, project.id));
  const everyone = useQuery({
    queryKey: ["members", workspace.id],
    queryFn: () => call(http.GET("/v1/workspaces/{workspace_id}/members", { params: { path: { workspace_id: workspace.id } } })),
  });
  const path = (userId: string) => ({ params: { path: { workspace_id: workspace.id, project_id: project.id, user_id: userId } } });
  const set = useMutation({
    mutationFn: (next: { userId: string; role: ProjectRole }) =>
      call(http.PUT("/v1/workspaces/{workspace_id}/projects/{project_id}/members/{user_id}", { ...path(next.userId), body: { role: next.role } })),
    onSuccess: async () => {
      setPerson("");
      await refreshAccess(client, workspace.id);
      toast("Access changed");
    },
  });
  const remove = useMutation({
    mutationFn: (member: ProjectMember) => call(http.DELETE("/v1/workspaces/{workspace_id}/projects/{project_id}/members/{user_id}", path(member.user_id))),
    onSuccess: async (_, member) => {
      await refreshAccess(client, workspace.id);
      toast(`${member.name} has no role of their own here now`);
    },
  });
  const busy = set.isPending || remove.isPending;
  const inIt = new Set(members.data?.map((m) => m.user_id));
  const toAdd = everyone.data?.filter((m) => !over(m.role) && !inIt.has(m.user_id)) ?? [];
  const error = set.error ?? remove.error;
  return (
    <section className="dialog-section">
      <h3>Members</h3>
      <p className="hint">
        {project.private
          ? "Only these people, and owners and admins of the workspace, see this project."
          : "These people have this role here instead of their role in the workspace. Everyone else keeps theirs."}
      </p>
      {members.isPending || everyone.isPending ? (
        <Loading rows={2} />
      ) : members.isError || everyone.isError ? (
        <ErrorState error={members.error ?? everyone.error} onRetry={() => { void members.refetch(); void everyone.refetch(); }} />
      ) : (
        <>
          {members.data.length > 0 && (
            <ul className="members">
              {members.data.map((m) => (
                <li key={m.user_id}>
                  <span>
                    <strong>{m.name}</strong>
                    <span className="hint">{m.email}{over(m.workspace_role) && `. As ${m.workspace_role} of the workspace they can do everything here.`}</span>
                  </span>
                  {!over(m.workspace_role) && (
                    <select aria-label={`Role of ${m.name} in ${project.name}`} value={m.role} disabled={busy} onChange={(e) => set.mutate({ userId: m.user_id, role: e.target.value as ProjectRole })}>
                      {ROLES.map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
                    </select>
                  )}
                  <button type="button" className="button quiet" aria-label={`Remove ${m.name} from ${project.name}`} disabled={busy} onClick={() => remove.mutate(m)}>Remove</button>
                </li>
              ))}
            </ul>
          )}
          {toAdd.length > 0 ? (
            <form
              className="inline-form"
              onSubmit={(event) => {
                event.preventDefault();
                set.mutate({ userId: person, role });
              }}
            >
              <select aria-label="Person to add" required value={person} onChange={(e) => setPerson(e.target.value)}>
                <option value="">Choose a person</option>
                {toAdd.map((m) => <option key={m.user_id} value={m.user_id}>{m.name} ({m.email})</option>)}
              </select>
              <select aria-label="Role in the project" value={role} onChange={(e) => setRole(e.target.value as ProjectRole)}>
                {ROLES.map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
              </select>
              <button type="submit" className="button" disabled={busy || !person}>Add</button>
            </form>
          ) : (
            <p className="hint">Everyone else in the workspace is an owner or admin. Add people to the workspace first.</p>
          )}
        </>
      )}
      {error && <p className="form-error" role="alert">{errorMessage(error)}</p>}
    </section>
  );
}
