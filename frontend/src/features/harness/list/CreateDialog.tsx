import { useState } from "react";
import { useNavigate } from "react-router";
import { call, errorMessage, http, type HarnessConfig, type Project } from "@/api/client";
import { useHarnessMutation } from "@/api/queries";
import { Dialog } from "@/components/Dialog";
import { ProjectSelect } from "@/features/projects/ProjectSelect";
import { useWorkspace } from "@/features/shell/workspace";
import { structuralIssues } from "../lib/issues";

export function CreateDialog({ projects, preset, onClose }: { /** Those it can go into. */ projects: Project[]; preset: string; onClose: () => void }) {
  const { workspace, can } = useWorkspace();
  const anywhere = can("harness:write");
  const [project, setProject] = useState(preset || (anywhere ? "" : (projects[0]?.id ?? "")));
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const create = useHarnessMutation(workspace.id, async () => {
    let config: HarnessConfig | undefined;
    if (file) {
      try {
        config = JSON.parse(await file.text()) as HarnessConfig;
      } catch (error) {
        throw new Error(`${file.name} is not valid JSON.`, { cause: error });
      }
    }
    return call(
      http.POST("/v1/workspaces/{workspace_id}/harnesses", {
        params: { path: { workspace_id: workspace.id } },
        body: { name, description, project_id: project || null, ...(config && { config }) },
      }),
    );
  });
  const findings = structuralIssues(create.error);

  return (
    <Dialog title="New harness" onClose={onClose}>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          create.mutate(undefined, {
            onSuccess: (harness) => void navigate(`/w/${workspace.id}/h/${harness.id}/build`),
          });
        }}
      >
        <div className="field">
          <label htmlFor="new-name">Name</label>
          <input id="new-name" autoFocus required maxLength={80} placeholder="Customer support" value={name} onChange={(e) => setName(e.target.value)} />
        </div>
        <div className="field">
          <label htmlFor="new-description">Description (optional)</label>
          <textarea id="new-description" rows={2} maxLength={2000} value={description} onChange={(e) => setDescription(e.target.value)} />
        </div>
        {projects.length > 0 && (
          <div className="field">
            <label htmlFor="new-project">Project</label>
            <ProjectSelect id="new-project" projects={projects} value={project} none={anywhere ? "No project" : null} onChange={setProject} />
          </div>
        )}
        <div className="field">
          <label htmlFor="new-file">Start from a file (optional)</label>
          <input id="new-file" type="file" accept="application/json,.json" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          <p className="hint">A harness you downloaded as JSON.</p>
        </div>
        {create.error && (
          <div className="form-error" role="alert">
            {errorMessage(create.error)}
            {findings.length > 0 && (
              <ul>
                {findings.slice(0, 8).map((f) => (
                  <li key={f.path + f.message}>
                    <code>{f.path}</code> {f.message}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
        <div className="dialog-actions">
          <button type="button" className="button" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="button primary" disabled={create.isPending || !name.trim()}>
            Create harness
          </button>
        </div>
      </form>
    </Dialog>
  );
}
