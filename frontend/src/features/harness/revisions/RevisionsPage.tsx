import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { call, errorMessage, http, type Change } from "@/api/client";
import { harnessKeys, releasesQuery, useHarnessMutation } from "@/api/queries";
import { ConfirmDialog } from "@/components/Dialog";
import { ErrorState, Loading, TimeAgo } from "@/components/feedback";
import { useToast } from "@/components/Toast";
import { useWorkspace } from "@/features/shell/workspace";
import { useDraft } from "../builder/draft";
import { lineDiff } from "../lib/lineDiff";
import { MODULES, plural } from "../lib/modules";

export function RevisionsPage() {
  const { workspace } = useWorkspace();
  const { harness, canEdit, dirtyModules } = useDraft();
  const toast = useToast();
  const path = { workspace_id: workspace.id, harness_id: harness.id };
  const [selected, setSelected] = useState<number | null>(null);
  const [against, setAgainst] = useState<number | null>(null);
  const [restoring, setRestoring] = useState(false);

  const history = useInfiniteQuery({
    queryKey: harnessKeys.revisions(workspace.id, harness.id),
    queryFn: ({ pageParam }) =>
      call(
        http.GET("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/revisions", {
          params: { path, query: pageParam ? { before: pageParam } : {} },
        }),
      ),
    initialPageParam: 0,
    getNextPageParam: (page) => page.next_before,
  });
  const releases = useQuery(releasesQuery(workspace.id, harness.id)).data;
  const after = selected ?? harness.head_revision;
  const before = against !== null && against !== after ? against : Math.max(1, after - 1);

  const comparison = useQuery({
    queryKey: ["compare", harness.id, before, after],
    queryFn: () =>
      call(
        http.GET("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/compare", {
          params: { path, query: { before, after } },
        }),
      ),
    enabled: before !== after,
    staleTime: Infinity,
  });
  const restore = useHarnessMutation(workspace.id, (number: number) =>
    call(
      http.POST("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/revisions/{number}/restore", {
        params: { path: { ...path, number } },
        body: { base_revision: harness.head_revision },
      }),
    ),
  );

  if (history.isPending) return <Loading />;
  if (history.isError) return <ErrorState error={history.error} onRetry={() => void history.refetch()} />;
  const revisions = history.data.pages.flatMap((p) => p.items);

  return (
    <main className="revisions" id="main">
      <section className="revision-list" aria-label="Revision history">
        <ol reversed>
          {revisions.map((r) => (
            <li key={r.number}>
              <button type="button" aria-pressed={r.number === after} onClick={() => setSelected(r.number)}>
                <strong>
                  Revision {r.number}
                  {r.number === releases?.production && ", in production"}
                  {r.number === releases?.staging && r.number !== releases.production && ", in staging"}
                </strong>
                <span>{r.message || "No description"}</span>
                <span className="hint">
                  {r.author_name}, <TimeAgo iso={r.created_at} />
                  {r.error_count > 0 && `, ${plural(r.error_count, "error")}`}
                </span>
              </button>
            </li>
          ))}
        </ol>
        {history.hasNextPage && (
          <button type="button" className="button" onClick={() => void history.fetchNextPage()}>
            Show older
          </button>
        )}
      </section>
      <section className="comparison" aria-label="Comparison">
        <header>
          <h2>Revision {after}</h2>
          {after > 1 && (
            <label className="against">
              compared with
              <select value={before} onChange={(e) => setAgainst(Number(e.target.value))}>
                {revisions
                  .filter((r) => r.number !== after)
                  .map((r) => (
                    <option key={r.number} value={r.number}>
                      revision {r.number}
                    </option>
                  ))}
                {!revisions.some((r) => r.number === before) && <option value={before}>revision {before}</option>}
              </select>
            </label>
          )}
          {canEdit && after !== harness.head_revision && (
            <button
              type="button"
              className="button primary"
              disabled={dirtyModules.length > 0}
              title={dirtyModules.length ? "Save or discard your changes first" : undefined}
              onClick={() => setRestoring(true)}
            >
              Restore revision {after}
            </button>
          )}
        </header>
        {before === after ? (
          <p className="hint">This is the first revision, so there is nothing to compare it with.</p>
        ) : comparison.isPending ? (
          <Loading />
        ) : comparison.isError ? (
          <ErrorState error={comparison.error} onRetry={() => void comparison.refetch()} />
        ) : comparison.data.changes.length === 0 ? (
          <p className="hint">These two revisions have the same configuration.</p>
        ) : (
          MODULES.map((m) => {
            const changes = comparison.data.changes.filter((c) => c.module === m.id);
            return (
              changes.length > 0 && (
                <section key={m.id} className={`change-group group-${m.group}`}>
                  <h3>{m.label}</h3>
                  {changes.map((c) => (
                    <ChangeView key={c.path + c.kind} change={c} />
                  ))}
                </section>
              )
            );
          })
        )}
      </section>
      {restoring && (
        <ConfirmDialog
          title={`Restore revision ${after}?`}
          body={`Its configuration becomes revision ${harness.head_revision + 1}. Nothing is removed from the history.`}
          confirm="Restore"
          busy={restore.isPending}
          error={restore.error ? errorMessage(restore.error) : undefined}
          onConfirm={() =>
            restore.mutate(after, {
              onSuccess: (saved) => {
                setRestoring(false);
                setSelected(null);
                setAgainst(null);
                toast(`Restored as revision ${saved.head_revision}`);
              },
            })
          }
          onClose={() => setRestoring(false)}
        />
      )}
    </main>
  );
}

const KIND = { added: "Added", removed: "Removed", changed: "Changed", reordered: "Reordered" };

function display(value: unknown): string {
  if (value === null || value === undefined || value === "") return "";
  return typeof value === "string" ? value : JSON.stringify(value, null, 2);
}

function ChangeView({ change }: { change: Change }) {
  const lines = lineDiff(display(change.before), display(change.after));
  return (
    <article className="change">
      <h4>
        <code>{change.path}</code> <span>{KIND[change.kind]}</span>
      </h4>
      <pre>
        {lines.map((line, i) => (
          <span key={i} className={line.kind}>
            <span className="visually-hidden">{line.kind === "same" ? "" : `${line.kind}: `}</span>
            {line.text || " "}
            {"\n"}
          </span>
        ))}
      </pre>
    </article>
  );
}
