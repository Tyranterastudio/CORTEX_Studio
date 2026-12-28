import { useInfiniteQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useBlocker } from "react-router";
import { call, errorMessage, http, type Fragment } from "@/api/client";
import { CodeEditor } from "@/components/CodeEditor";
import { ConfirmDialog, Dialog } from "@/components/Dialog";
import { ErrorState, Loading, TimeAgo } from "@/components/feedback";
import { LineDiff } from "@/components/LineDiff";
import { useToast } from "@/components/Toast";
import { useWorkspace } from "@/features/shell/workspace";
import { useVariablesIn } from "./variables";

function useFragmentPath(name: string) {
  const { workspace } = useWorkspace();
  return { params: { path: { workspace_id: workspace.id, name } } };
}

function useRefresh() {
  const { workspace } = useWorkspace();
  const client = useQueryClient();
  return () => client.invalidateQueries({ queryKey: ["fragments", workspace.id] });
}

export function FragmentView({ fragment }: { fragment: Fragment }) {
  const { can } = useWorkspace();
  const toast = useToast();
  const refresh = useRefresh();
  const path = useFragmentPath(fragment.name);
  const archived = fragment.archived_at !== null;
  const canEdit = can("harness:write") && !archived;
  const [describing, setDescribing] = useState(false);
  const archive = useMutation({
    mutationFn: (next: boolean) => call(http.PATCH("/v1/workspaces/{workspace_id}/fragments/{name}", { ...path, body: { archived: next } })),
    onSuccess: async (saved) => {
      await refresh();
      toast(saved.archived_at ? "Archived" : "Restored from archive");
    },
  });
  return (
    <article className="fragment">
      <header className="fragment-head">
        <div>
          <h2>{fragment.name}</h2>
          <p className="hint">{fragment.description || "No description"}</p>
        </div>
        {canEdit && <button type="button" className="button quiet" onClick={() => setDescribing(true)}>Describe</button>}
        {can("harness:write") && (
          <button type="button" className="button quiet" disabled={archive.isPending} onClick={() => archive.mutate(!archived)}>{archived ? "Restore" : "Archive"}</button>
        )}
      </header>
      {archive.error && <p className="form-error" role="alert">{errorMessage(archive.error)}</p>}
      {archived && <div className="notice"><p>This fragment is archived. Harnesses that have it keep working, and no other can add it.</p></div>}
      <TextEditor fragment={fragment} canEdit={canEdit} />
      <UsedBy fragment={fragment} />
      <History fragment={fragment} />
      {describing && <DescribeDialog fragment={fragment} onClose={() => setDescribing(false)} />}
    </article>
  );
}

function TextEditor({ fragment, canEdit }: { fragment: Fragment; canEdit: boolean }) {
  const toast = useToast();
  const refresh = useRefresh();
  const path = useFragmentPath(fragment.name);
  // What the edits started from. Someone else's save must not replace them or be overwritten.
  const [base, setBase] = useState({ revision: fragment.revision, text: fragment.text });
  const [text, setText] = useState(fragment.text);
  const [message, setMessage] = useState("");
  const dirty = text !== base.text;
  const newer = fragment.revision > base.revision;
  const take = () => {
    setBase({ revision: fragment.revision, text: fragment.text });
    setText(fragment.text);
  };
  if (newer && !dirty) take();

  const save = useMutation({
    mutationFn: () => call(http.POST("/v1/workspaces/{workspace_id}/fragments/{name}/revisions", { ...path, body: { base_revision: base.revision, text, message } })),
    onSuccess: async (saved) => {
      setBase({ revision: saved.revision, text: saved.text });
      setMessage("");
      toast(`Saved revision ${saved.revision}`);
      await refresh();
    },
    // Most likely someone else saved first, which the notice below then explains.
    onError: () => refresh(),
  });
  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);
  const blocker = useBlocker(({ currentLocation, nextLocation }) => dirty && nextLocation.pathname !== currentLocation.pathname);
  const variables = useVariablesIn(text);

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate();
      }}
    >
      {newer && dirty && (
        <div className="notice">
          <p>{fragment.author_name} saved revision {fragment.revision} while you were editing. Copy what you want to keep, then load it.</p>
          <button type="button" className="button" onClick={() => { save.reset(); take(); }}>Load revision {fragment.revision}</button>
        </div>
      )}
      <div className="field">
        <CodeEditor label={`Text of ${fragment.name}`} value={text} onChange={setText} variables={variables} readOnly={!canEdit} minLines={8} />
        <p className="hint">
          Revision {base.revision}. Prompts use it as <code>{`{{> ${fragment.name}}}`}</code>.
        </p>
      </div>
      {save.error && !newer && <p className="form-error" role="alert">{errorMessage(save.error)}</p>}
      {canEdit && dirty && !newer && (
        <div className="fragment-save">
          <input aria-label="What changed" placeholder="What changed (optional)" maxLength={200} value={message} onChange={(e) => setMessage(e.target.value)} />
          <button type="button" className="button" onClick={() => { save.reset(); setText(base.text); }}>Discard</button>
          <button type="submit" className="button primary" disabled={save.isPending || !text.trim()}>Save revision {base.revision + 1}</button>
        </div>
      )}
      {blocker.state === "blocked" && (
        <ConfirmDialog
          title="Leave without saving?"
          body={`Your changes to ${fragment.name} are lost.`}
          confirm="Leave"
          danger
          onConfirm={() => blocker.proceed()}
          onClose={() => blocker.reset()}
        />
      )}
    </form>
  );
}

function UsedBy({ fragment }: { fragment: Fragment }) {
  const { workspace } = useWorkspace();
  return (
    <section>
      <h3>Used by</h3>
      {fragment.used_by.length === 0 ? (
        <p className="hint">No harness has it yet. Add it under Instructions in a harness.</p>
      ) : (
        <>
          <p className="hint">From the latest revision of each harness. A new revision here reaches one when you update it there, and what is released stays as it is.</p>
          <ul className="members">
            {fragment.used_by.map((user) => (
              <li key={user.harness_id}>
                <span><Link to={`/w/${workspace.id}/h/${user.harness_id}/build/instructions`}>{user.harness_name}</Link></span>
                {user.revision < fragment.revision ? <span className="behind">Has revision {user.revision}</span> : <span className="hint">Up to date</span>}
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}

function History({ fragment }: { fragment: Fragment }) {
  const { workspace } = useWorkspace();
  const path = useFragmentPath(fragment.name);
  const history = useInfiniteQuery({
    queryKey: ["fragments", workspace.id, "revisions", fragment.name],
    queryFn: ({ pageParam }) =>
      call(http.GET("/v1/workspaces/{workspace_id}/fragments/{name}/revisions", { params: { ...path.params, query: pageParam ? { before: pageParam } : {} } })),
    initialPageParam: 0,
    getNextPageParam: (page) => page.next_before,
  });
  if (history.isPending) return <Loading rows={2} />;
  if (history.isError) return <ErrorState error={history.error} onRetry={() => void history.refetch()} />;
  const revisions = history.data.pages.flatMap((p) => p.items);
  return (
    <section className="fragment-history">
      <h3>History</h3>
      {revisions.map((r, index) => {
        const previous = revisions[index + 1];
        return (
          <details key={r.number}>
            <summary>
              <strong>Revision {r.number}</strong> {r.message}
              <span className="hint">{r.author_name}, <TimeAgo iso={r.created_at} /></span>
            </summary>
            {/* The one before the last on this page is not loaded, so its text stands alone. */}
            {previous || r.number === 1 ? <LineDiff before={previous?.text ?? ""} after={r.text} /> : <pre className="fragment-text">{r.text}</pre>}
          </details>
        );
      })}
      {history.hasNextPage && (
        <button type="button" className="button" disabled={history.isFetchingNextPage} onClick={() => void history.fetchNextPage()}>Show older</button>
      )}
    </section>
  );
}

function DescribeDialog({ fragment, onClose }: { fragment: Fragment; onClose: () => void }) {
  const refresh = useRefresh();
  const path = useFragmentPath(fragment.name);
  const [description, setDescription] = useState(fragment.description);
  const describe = useMutation({
    mutationFn: () => call(http.PATCH("/v1/workspaces/{workspace_id}/fragments/{name}", { ...path, body: { description } })),
    onSuccess: async () => {
      await refresh();
      onClose();
    },
  });
  return (
    <Dialog title={`Describe ${fragment.name}`} onClose={onClose}>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          describe.mutate();
        }}
      >
        <div className="field">
          <label htmlFor="describe-fragment">Description</label>
          <input id="describe-fragment" autoFocus maxLength={300} value={description} onChange={(e) => setDescription(e.target.value)} />
        </div>
        {describe.error && <p className="form-error" role="alert">{errorMessage(describe.error)}</p>}
        <div className="dialog-actions">
          <button type="button" className="button" onClick={onClose}>Cancel</button>
          <button type="submit" className="button primary" disabled={describe.isPending}>Save description</button>
        </div>
      </form>
    </Dialog>
  );
}
