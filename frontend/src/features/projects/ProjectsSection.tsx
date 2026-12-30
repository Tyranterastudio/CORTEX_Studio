import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Lock, Plus } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import { call, errorMessage, http, type Project } from "@/api/client";
import { projectsQuery, refreshAccess } from "@/api/queries";
import { Dialog } from "@/components/Dialog";
import { ErrorState, Loading } from "@/components/feedback";
import { useToast } from "@/components/Toast";
import { plural } from "@/features/harness/lib/modules";
import { useWorkspace } from "@/features/shell/workspace";
import { ProjectMembers } from "./ProjectMembers";

export function ProjectsSection() {
  const { workspace, can } = useWorkspace();
  const manage = can("projects:manage");
  const projects = useQuery(projectsQuery(workspace.id));
  // Kept by id, so the dialog shows what the server says after each change.
  const [open, setOpen] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const managed = projects.data?.find((p) => p.id === open);
  return (
    <section id="projects">
      <h2>Projects</h2>
      <p className="hint">
        A project holds some of the workspace’s harnesses. People can have another role there, and a private project is hidden from everyone who is not a member. Owners and admins see all of them.
      </p>
      {projects.isPending ? (
        <Loading rows={2} />
      ) : projects.isError ? (
        <ErrorState error={projects.error} onRetry={() => void projects.refetch()} />
      ) : projects.data.length === 0 ? (
        <p className="hint">{manage ? "No projects yet. Every harness is open to the whole workspace." : "There are no projects that you can see."}</p>
      ) : (
        <ul className="members">
          {projects.data.map((p) => (
            <li key={p.id}>
              <span>
                <strong><Link to={`/w/${workspace.id}/harnesses?project=${p.id}`}>{p.name}</Link>{p.private && <PrivateMark />}</strong>
                <span className="hint">
                  {plural(p.harness_count, "harness", "harnesses")}{p.description && `. ${p.description}`}
                </span>
              </span>
              {manage ? (
                <button type="button" className="button" aria-label={`Manage ${p.name}`} onClick={() => setOpen(p.id)}>Manage</button>
              ) : (
                <span>You are {p.role === "evaluator" || p.role === "operator" ? "an" : "a"} {p.role} here</span>
              )}
            </li>
          ))}
        </ul>
      )}
      {manage && (
        <button type="button" className="button" onClick={() => setCreating(true)}><Plus size={15} aria-hidden /> New project</button>
      )}
      {creating && (
        <Dialog title="New project" onClose={() => setCreating(false)}>
          <ProjectForm onCancel={() => setCreating(false)} onSaved={(id) => { setCreating(false); setOpen(id); }} />
        </Dialog>
      )}
      {managed && (
        <Dialog title={managed.name} onClose={() => setOpen(null)}>
          <ProjectForm key={managed.id} project={managed} onCancel={() => setOpen(null)} onSaved={() => undefined} />
          <ProjectMembers project={managed} />
          <DeleteProject project={managed} onDeleted={() => setOpen(null)} />
        </Dialog>
      )}
    </section>
  );
}

export function PrivateMark() {
  return <span className="private-mark"><Lock size={12} aria-hidden /> Private</span>;
}

function ProjectForm({ project, onCancel, onSaved }: { project?: Project; onCancel: () => void; onSaved: (id: string) => void }) {
  const { workspace } = useWorkspace();
  const client = useQueryClient();
  const toast = useToast();
  const [name, setName] = useState(project?.name ?? "");
  const [description, setDescription] = useState(project?.description ?? "");
  const [isPrivate, setPrivate] = useState(project?.private ?? false);
  const body = { name, description, private: isPrivate };
  const changed = !project || name.trim() !== project.name || description.trim() !== project.description || isPrivate !== project.private;
  const save = useMutation({
    mutationFn: () =>
      call(
        project
          ? http.PATCH("/v1/workspaces/{workspace_id}/projects/{project_id}", { params: { path: { workspace_id: workspace.id, project_id: project.id } }, body })
          : http.POST("/v1/workspaces/{workspace_id}/projects", { params: { path: { workspace_id: workspace.id } }, body }),
      ),
    onSuccess: async (saved) => {
      await refreshAccess(client, workspace.id);
      toast(project ? "Project saved" : `Created ${saved.name}`);
      onSaved(saved.id);
    },
  });
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate();
      }}
    >
      <div className="field">
        <label htmlFor="project-name">Name</label>
        <input id="project-name" required maxLength={80} value={name} onChange={(e) => setName(e.target.value)} />
      </div>
      <div className="field">
        <label htmlFor="project-description">Description (optional)</label>
        <input id="project-description" maxLength={300} value={description} onChange={(e) => setDescription(e.target.value)} />
      </div>
      <label className="inline-check">
        <input type="checkbox" checked={isPrivate} onChange={(e) => setPrivate(e.target.checked)} /> Private: only members see it and its harnesses
      </label>
      {project?.private && !isPrivate && (
        <p className="notice-text">Everyone in the workspace will see this project and its {plural(project.harness_count, "harness", "harnesses")}.</p>
      )}
      {save.error && <p className="form-error" role="alert">{errorMessage(save.error)}</p>}
      <div className="dialog-actions">
        {!project && <button type="button" className="button" onClick={onCancel}>Cancel</button>}
        <button type="submit" className="button primary" disabled={save.isPending || !name.trim() || !changed}>{project ? "Save changes" : "Create project"}</button>
      </div>
    </form>
  );
}

function DeleteProject({ project, onDeleted }: { project: Project; onDeleted: () => void }) {
  const { workspace } = useWorkspace();
  const client = useQueryClient();
  const toast = useToast();
  const [asking, setAsking] = useState(false);
  const remove = useMutation({
    mutationFn: () => call(http.DELETE("/v1/workspaces/{workspace_id}/projects/{project_id}", { params: { path: { workspace_id: workspace.id, project_id: project.id } } })),
    onSuccess: async () => {
      onDeleted();
      toast(`Deleted ${project.name}`);
      await refreshAccess(client, workspace.id);
    },
  });
  return (
    <section className="dialog-section">
      <h3>Delete</h3>
      <p className="hint">Only a project without harnesses can be deleted. Move them first, archived ones too.</p>
      {remove.error && <p className="form-error" role="alert">{errorMessage(remove.error)}</p>}
      {asking ? (
        <div className="inline-form">
          <button type="button" className="button danger" autoFocus disabled={remove.isPending} onClick={() => remove.mutate()}>Delete {project.name} for good</button>
          <button type="button" className="button" onClick={() => { remove.reset(); setAsking(false); }}>Keep it</button>
        </div>
      ) : (
        <button type="button" className="button" onClick={() => setAsking(true)}>Delete project</button>
      )}
    </section>
  );
}
