import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { useState } from "react";
import { NavLink, useNavigate, useParams } from "react-router";
import { call, errorMessage, http, type Fragment } from "@/api/client";
import { fragmentsQuery } from "@/api/queries";
import { CodeEditor } from "@/components/CodeEditor";
import { Dialog } from "@/components/Dialog";
import { EmptyState, ErrorState, Loading } from "@/components/feedback";
import { useToast } from "@/components/Toast";
import { plural } from "@/features/harness/lib/modules";
import { useWorkspace } from "@/features/shell/workspace";
import { FragmentView } from "./FragmentView";
import { useVariablesIn } from "./variables";

export function FragmentsPage() {
  const { workspace, can } = useWorkspace();
  const { name } = useParams();
  const [creating, setCreating] = useState(false);
  const query = useQuery(fragmentsQuery(workspace.id));
  if (query.isPending) return <Loading />;
  if (query.isError) return <ErrorState error={query.error} onRetry={() => void query.refetch()} />;

  const fragments = [...query.data.filter((f) => !f.archived_at), ...query.data.filter((f) => f.archived_at)];
  const selected = name ? fragments.find((f) => f.name === name) : fragments[0];
  const newButton = can("harness:write") && (
    <button type="button" className={fragments.length ? "button" : "button primary"} aria-label="New fragment" onClick={() => setCreating(true)}>
      <Plus size={16} aria-hidden /> {fragments.length ? "New" : "New fragment"}
    </button>
  );
  const dialog = creating && <CreateDialog onClose={() => setCreating(false)} />;
  if (!fragments.length) {
    return (
      <main className="page" id="main">
        <title>Fragments · Cortex Studio</title>
        <h1>Fragments</h1>
        <EmptyState title="Write it once, use it in every harness" action={newButton}>
          A fragment is prompt text that harnesses share, such as a refund policy or a house style. Each harness keeps the revision it has until you update it there.
        </EmptyState>
        {dialog}
      </main>
    );
  }
  return (
    <main className="fragments" id="main">
      <title>Fragments · Cortex Studio</title>
      <nav className="fragment-list" aria-label="Fragments">
        <header>
          <h1>Fragments</h1>
          {newButton}
        </header>
        <ul>
          {fragments.map((f) => (
            <li key={f.name}>
              <NavLink to={`/w/${workspace.id}/fragments/${f.name}`} className={f === selected ? "active" : ""} aria-current={f === selected ? "page" : undefined}>
                <strong className="code">{f.name}</strong>
                <span className="hint">{summary(f)}</span>
              </NavLink>
            </li>
          ))}
        </ul>
      </nav>
      {selected ? (
        <FragmentView key={selected.name} fragment={selected} />
      ) : (
        <EmptyState title="Fragment not found">There is no fragment called “{name}” in this workspace.</EmptyState>
      )}
      {dialog}
    </main>
  );
}

function summary(f: Fragment): string {
  if (f.archived_at) return "Archived";
  const behind = f.used_by.filter((u) => u.revision < f.revision).length;
  if (!f.used_by.length) return "Not used yet";
  return `In ${plural(f.used_by.length, "harness", "harnesses")}${behind ? `, ${behind} behind` : ""}`;
}

function CreateDialog({ onClose }: { onClose: () => void }) {
  const { workspace } = useWorkspace();
  const client = useQueryClient();
  const navigate = useNavigate();
  const toast = useToast();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [text, setText] = useState("");
  const variables = useVariablesIn(text);
  const create = useMutation({
    mutationFn: () => call(http.POST("/v1/workspaces/{workspace_id}/fragments", { params: { path: { workspace_id: workspace.id } }, body: { name, description, text } })),
    onSuccess: async (fragment) => {
      await client.invalidateQueries({ queryKey: ["fragments", workspace.id] });
      toast(`Created ${fragment.name}`);
      onClose();
      void navigate(`/w/${workspace.id}/fragments/${fragment.name}`);
    },
  });
  return (
    <Dialog title="New fragment" sticky onClose={onClose}>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          create.mutate();
        }}
      >
        <div className="field">
          <label htmlFor="fragment-name">Name</label>
          <input id="fragment-name" className="code" autoFocus required spellCheck={false} maxLength={64} pattern="[a-z][a-z0-9_\-]*" title="Lowercase letters, digits, hyphens and underscores, starting with a letter" placeholder="refund-policy" aria-describedby="fragment-name-hint" value={name} onChange={(e) => setName(e.target.value)} />
          <p className="hint" id="fragment-name-hint">Prompts use it as <code>{`{{> ${name || "refund-policy"}}}`}</code>, so it cannot be changed later.</p>
        </div>
        <div className="field">
          <label htmlFor="fragment-description">Description (optional)</label>
          <input id="fragment-description" maxLength={300} value={description} onChange={(e) => setDescription(e.target.value)} />
        </div>
        <div className="field">
          <span className="field-label">Text</span>
          <CodeEditor label="Text" value={text} onChange={setText} variables={variables} minLines={6} describedBy="fragment-text-hint" />
          <p className="hint" id="fragment-text-hint">It can use <code>{"{{variables}}"}</code>. Each harness that uses it declares them.</p>
        </div>
        {create.error && <p className="form-error" role="alert">{errorMessage(create.error)}</p>}
        <div className="dialog-actions">
          <button type="button" className="button" onClick={onClose}>Cancel</button>
          <button type="submit" className="button primary" disabled={create.isPending || !name || !text.trim()}>Create fragment</button>
        </div>
      </form>
    </Dialog>
  );
}
