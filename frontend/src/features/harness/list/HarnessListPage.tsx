import { keepPreviousData, useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { Plus, Search } from "lucide-react";
import { useState } from "react";
import { Link, useSearchParams } from "react-router";
import { call, http, type HarnessSummary, type Project } from "@/api/client";
import { harnessKeys, projectsQuery } from "@/api/queries";
import { EmptyState, ErrorState, Loading, TimeAgo } from "@/components/feedback";
import { Wire } from "@/components/Wire";
import { ProjectSelect } from "@/features/projects/ProjectSelect";
import { PrivateMark } from "@/features/projects/ProjectsSection";
import { useWorkspace } from "@/features/shell/workspace";
import { MODULES, plural } from "../lib/modules";
import { useDebounced } from "../lib/useDebounced";
import { CreateDialog } from "./CreateDialog";

export function HarnessListPage() {
  const { workspace, can } = useWorkspace();
  const [text, setText] = useState("");
  const [archived, setArchived] = useState(false);
  const [creating, setCreating] = useState(false);
  const [params, setParams] = useSearchParams();
  const projects = useQuery(projectsQuery(workspace.id)).data ?? [];
  const project = params.get("project") ?? "";
  const chosen = projects.find((p) => p.id === project);
  // Where this person may put a new one.
  const writable = projects.filter((p) => p.permissions.includes("harness:write"));
  const search = useDebounced(text.trim(), 250);
  const query = useInfiniteQuery({
    queryKey: [...harnessKeys.list(workspace.id), { search, archived, project }],
    queryFn: ({ pageParam }) =>
      call(
        http.GET("/v1/workspaces/{workspace_id}/harnesses", {
          params: { path: { workspace_id: workspace.id }, query: { search, archived, ...(project && { project_id: project }), ...(pageParam && { cursor: pageParam }) } },
        }),
      ),
    initialPageParam: "",
    getNextPageParam: (page) => page.next_cursor,
    placeholderData: keepPreviousData,
  });
  const harnesses = query.data?.pages.flatMap((p) => p.items) ?? [];
  const createButton = (can("harness:write") || writable.length > 0) && (
    <button type="button" className="button primary" onClick={() => setCreating(true)}>
      <Plus size={16} aria-hidden /> New harness
    </button>
  );

  return (
    <main className="page" id="main">
      <title>Harnesses · Cortex Studio</title>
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
        {(projects.length > 0 || project) && (
          <ProjectSelect
            label="Project"
            projects={projects}
            value={project}
            none="All projects"
            onChange={(id) => setParams(id ? { project: id } : {}, { replace: true })}
          />
        )}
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
        ) : project ? (
          <EmptyState title={chosen ? `No harnesses in ${chosen.name}` : "Project not found"}>
            {chosen ? "Create one here, or move one from its own menu." : "It does not exist, or you are not a member."}
          </EmptyState>
        ) : (
          <EmptyState title="Wire up your first harness" action={createButton}>
            Start with system instructions and a model. Limits, retries and context already have safe defaults.
          </EmptyState>
        )
      ) : (
        <ul className="harness-list">
          {harnesses.map((h) => (
            <Row key={h.id} harness={h} project={projects.find((p) => p.id === h.project_id)} />
          ))}
        </ul>
      )}
      {query.hasNextPage && (
        <button type="button" className="button" disabled={query.isFetchingNextPage} onClick={() => void query.fetchNextPage()}>
          Show more
        </button>
      )}
      {creating && <CreateDialog projects={writable} preset={writable.some((p) => p.id === project) ? project : ""} onClose={() => setCreating(false)} />}
    </main>
  );
}

function Row({ harness: h, project }: { harness: HarnessSummary; project: Project | undefined }) {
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
          {project && <span>In {project.name}{project.private && <PrivateMark />}</span>}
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
