import { keepPreviousData, useInfiniteQuery } from "@tanstack/react-query";
import { Plus, Search } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import { call, http, type HarnessSummary } from "@/api/client";
import { harnessKeys } from "@/api/queries";
import { EmptyState, ErrorState, Loading, TimeAgo } from "@/components/feedback";
import { Wire } from "@/components/Wire";
import { useWorkspace } from "@/features/shell/workspace";
import { MODULES, plural } from "../lib/modules";
import { useDebounced } from "../lib/useDebounced";
import { CreateDialog } from "./CreateDialog";

export function HarnessListPage() {
  const { workspace, can } = useWorkspace();
  const [text, setText] = useState("");
  const [archived, setArchived] = useState(false);
  const [creating, setCreating] = useState(false);
  const search = useDebounced(text.trim(), 250);
  const query = useInfiniteQuery({
    queryKey: [...harnessKeys.list(workspace.id), { search, archived }],
    queryFn: ({ pageParam }) =>
      call(
        http.GET("/v1/workspaces/{workspace_id}/harnesses", {
          params: { path: { workspace_id: workspace.id }, query: { search, archived, ...(pageParam && { cursor: pageParam }) } },
        }),
      ),
    initialPageParam: "",
    getNextPageParam: (page) => page.next_cursor,
    placeholderData: keepPreviousData,
  });
  const harnesses = query.data?.pages.flatMap((p) => p.items) ?? [];
  const createButton = can("harness:write") && (
    <button type="button" className="button primary" onClick={() => setCreating(true)}>
      <Plus size={16} aria-hidden /> New harness
    </button>
  );

  return (
    <main className="page" id="main">
      <title>Harnesses · Tyrantera</title>
      <header className="page-head">
        <div>
          <h1>Harnesses</h1>
          <p>A harness decides what your model sees, what it may do, and what happens when it fails.</p>
        </div>
        {createButton}
      </header>
      <div className="toolbar">
        <label className="search">
          <Search size={16} aria-hidden />
          <input type="search" placeholder="Search by name" aria-label="Search by name" value={text} onChange={(e) => setText(e.target.value)} />
        </label>
        <label className="inline-check">
          <input type="checkbox" checked={archived} onChange={(e) => setArchived(e.target.checked)} /> Show archived
        </label>
      </div>
      {query.isPending ? (
        <Loading />
      ) : query.isError ? (
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      ) : harnesses.length === 0 ? (
        search ? (
          <EmptyState title="No matches">No {archived ? "archived " : ""}harness has “{search}” in its name.</EmptyState>
        ) : archived ? (
          <EmptyState title="Nothing archived">Archived harnesses are kept here, with their revisions.</EmptyState>
        ) : (
          <EmptyState title="Wire up your first harness" action={createButton}>
            Start with system instructions and a model. Limits, retries and context already have safe defaults.
          </EmptyState>
        )
      ) : (
        <ul className="harness-list">
          {harnesses.map((h) => (
            <Row key={h.id} harness={h} />
          ))}
        </ul>
      )}
      {query.hasNextPage && (
        <button type="button" className="button" disabled={query.isFetchingNextPage} onClick={() => void query.fetchNextPage()}>
          Show more
        </button>
      )}
      {creating && <CreateDialog onClose={() => setCreating(false)} />}
    </main>
  );
}

function Row({ harness: h }: { harness: HarnessSummary }) {
  const { workspace } = useWorkspace();
  const health = h.error_count
    ? { tone: "error", text: `${plural(h.error_count, "error")} to fix` }
    : h.warning_count
      ? { tone: "warning", text: plural(h.warning_count, "warning") }
      : { tone: "ok", text: "Complete" };
  return (
    <li>
      <Link className="harness-row" to={`/w/${workspace.id}/h/${h.id}/build`}>
        <span className="row-name">
          <strong>{h.name}</strong>
          <span>{h.description || h.models.join(", ") || "No model yet"}</span>
        </span>
        <span className="row-wires" aria-hidden>
          {MODULES.map((m) => (
            <Wire key={m.id} module={m.id} status={h.modules[m.id] ?? "default"} width={22} />
          ))}
        </span>
        <span className={`health ${health.tone}`}>{health.text}</span>
        <span className="row-meta">
          Revision {h.head_revision}
          <br />
          <TimeAgo iso={h.updated_at} />
        </span>
      </Link>
    </li>
  );
}
