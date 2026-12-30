import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Archive, Download, FolderInput, MoreHorizontal, Pencil } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, NavLink, Outlet, useBlocker, useLocation, useParams } from "react-router";
import { call, errorMessage, http, type Harness, type HarnessConfig } from "@/api/client";
import { harnessQuery, projectsQuery, useHarnessMutation } from "@/api/queries";
import { ConfirmDialog } from "@/components/Dialog";
import { ErrorState, Loading, TimeAgo } from "@/components/feedback";
import { Menu } from "@/components/Menu";
import { useCurrentInView } from "@/components/useCurrentInView";
import { useToast } from "@/components/Toast";
import { MoveDialog } from "@/features/projects/MoveDialog";
import { useWorkspace, WorkspaceContext } from "@/features/shell/workspace";
import { Draft, type DraftContext } from "./builder/draft";
import { SaveBar } from "./builder/SaveBar";
import { DetailsDialog } from "./DetailsDialog";
import { EMPTY_SESSION, type Session } from "./playground/session";
import { structuralIssues } from "./lib/issues";
import { MODULES, pageName, plural } from "./lib/modules";
import { useDebounced } from "./lib/useDebounced";

export function HarnessLayout() {
  const { workspace } = useWorkspace();
  const { harnessId = "" } = useParams();
  const query = useQuery(harnessQuery(workspace.id, harnessId));
  if (query.isPending) return <Loading rows={6} />;
  // A failed background refresh keeps the page, and any unsaved work, on screen.
  if (!query.data) {
    return (
      <main id="main">
        <title>Harness not loaded · Cortex Studio</title>
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      </main>
    );
  }
  const { permissions } = query.data;
  // The project decides what this person may do here, which can be more or less than elsewhere.
  return (
    <WorkspaceContext value={{ workspace, can: (p) => permissions.includes(p) }}>
      <LoadedHarness key={query.data.id} harness={query.data} refresh={() => void query.refetch()} />
    </WorkspaceContext>
  );
}

interface Edit {
  base: number;
  config: HarnessConfig;
}

function LoadedHarness({ harness, refresh }: { harness: Harness; refresh: () => void }) {
  const { workspace, can } = useWorkspace();
  const toast = useToast();
  const [edit, setEdit] = useState<Edit | null>(null);
  const [textErrors, setTextErrors] = useState<Record<string, string>>({});
  // Bumped on discard, so editors drop text that never made it into the configuration.
  const [epoch, setEpoch] = useState(0);
  // Kept here so that going back to the Builder to change something does not lose the conversation.
  const session = useState<Session>(EMPTY_SESSION);

  const config = edit?.config ?? harness.config;
  const canEdit = can("harness:write") && harness.archived_at === null;
  const dirtyModules = useMemo(
    () =>
      MODULES.map((m) => m.id).filter(
        (id) => JSON.stringify(config[id]) !== JSON.stringify(harness.config[id]),
      ),
    [config, harness.config],
  );
  const hasTextErrors = Object.keys(textErrors).length > 0;
  const dirty = dirtyModules.length > 0 || hasTextErrors;

  const { head_revision: head, config: savedConfig } = harness;
  const setModule: DraftContext["setModule"] = useCallback(
    (module, value) =>
      setEdit((current) => ({
        base: current?.base ?? head,
        config: { ...(current?.config ?? savedConfig), [module]: value },
      })),
    [head, savedConfig],
  );
  const setTextError = useCallback((path: string, message: string | null) => {
    setTextErrors((current) => {
      if ((current[path] ?? null) === message) return current;
      const next = Object.fromEntries(Object.entries(current).filter(([key]) => key !== path));
      return message === null ? next : { ...next, [path]: message };
    });
  }, []);

  // The server is the only judge of a configuration, so unsaved edits are checked there too.
  const checked = useDebounced(config, 350);
  const validation = useQuery({
    queryKey: ["validate", checked],
    queryFn: () => call(http.POST("/v1/harness-config/validate", { body: checked })),
    enabled: checked !== harness.config && dirtyModules.length > 0,
    placeholderData: keepPreviousData,
    gcTime: 30_000,
    staleTime: Infinity,
  });
  const structural = useMemo(() => structuralIssues(validation.error), [validation.error]);
  const report = (dirtyModules.length > 0 && validation.data?.report) || harness.report;
  const statuses = useMemo(() => {
    const merged = { ...report.modules } as DraftContext["statuses"];
    for (const issue of structural) merged[issue.module] = "invalid";
    return merged;
  }, [report.modules, structural]);

  const save = useHarnessMutation(workspace.id, (message: string) =>
    call(
      http.PUT("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/config", {
        params: { path: { workspace_id: workspace.id, harness_id: harness.id } },
        body: { base_revision: edit?.base ?? head, config, message },
      }),
    ),
  );

  const saveNow = (message: string) => {
    save.mutate(message, {
      onSuccess: (saved) => {
        // Edits typed while the request was in flight stay, now based on the new revision.
        setEdit((current) =>
          current && current.config !== config ? { ...current, base: saved.head_revision } : null,
        );
        toast(saved.head_revision === head ? "Nothing had changed" : `Saved revision ${saved.head_revision}`);
      },
      onError: refresh,
    });
  };

  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  const base = `/w/${workspace.id}/h/${harness.id}`;
  const { pathname } = useLocation();
  const blocker = useBlocker(({ currentLocation, nextLocation }) => {
    if (nextLocation.pathname === currentLocation.pathname) return false;
    // Text that does not parse lives only in its editor, so even changing module would lose it.
    return hasTextErrors || (dirty && !nextLocation.pathname.startsWith(base));
  });

  const issues = structural.length ? structural : report.issues;
  const errors = issues.filter((i) => i.severity === "error").length + Object.keys(textErrors).length;
  const context: DraftContext = {
    harness,
    config,
    setModule,
    dirtyModules,
    canEdit,
    issues,
    statuses,
    pipeline: report.pipeline,
    budget: report.budget,
    runBlockers: report.run_blockers,
    setTextError,
    epoch,
    unchecked: dirtyModules.length > 0 && validation.isError && structural.length === 0,
  };

  return (
    <Draft value={context}>
      <title>{`${pageName(pathname.slice(base.length + 1))} · ${harness.name} · Cortex Studio`}</title>
      <div className="harness">
        <HarnessHeader harness={harness} config={config} base={base} />
        <Outlet context={session} />
        <p className="visually-hidden" role="status">{dirty && canEdit && `You have unsaved changes, with ${errors ? plural(errors, "error") : "no errors"}.`}</p>
        {dirty && canEdit && (
          <SaveBar
            modules={dirtyModules}
            nextRevision={head + 1}
            conflict={edit !== null && edit.base !== head ? head : null}
            blockedBy={
              hasTextErrors
                ? "Fix the JSON that does not parse before saving."
                : structural.length
                  ? "Fix the fields marked as errors before saving."
                  : null
            }
            error={save.error && !save.isPending ? errorMessage(save.error) : null}
            saving={save.isPending}
            onSave={saveNow}
            onDiscard={() => {
              setEdit(null);
              setTextErrors({});
              setEpoch((n) => n + 1);
              save.reset();
            }}
            onRebase={() => {
              setEdit((current) => current && { ...current, base: head });
              save.reset();
            }}
          />
        )}
      </div>
      {blocker.state === "blocked" && (
        <ConfirmDialog
          title="Leave without saving?"
          body={
            blocker.location.pathname.startsWith(base)
              ? "The JSON you are editing does not parse yet, so it will be lost."
              : "Your unsaved changes to this harness will be lost."
          }
          confirm="Leave without saving"
          danger
          onConfirm={() => blocker.proceed()}
          onClose={() => blocker.reset()}
        />
      )}
    </Draft>
  );
}

function HarnessHeader({ harness, config, base }: { harness: Harness; config: HarnessConfig; base: string }) {
  const { workspace, can } = useWorkspace();
  const toast = useToast();
  const [open, setOpen] = useState<"details" | "move" | "archive" | null>(null);
  const project = useQuery(projectsQuery(workspace.id)).data?.find((p) => p.id === harness.project_id);
  const tabs = useRef<HTMLElement>(null);
  useCurrentInView(tabs);
  const archived = harness.archived_at !== null;
  const setArchived = useHarnessMutation(workspace.id, (archive: boolean) => {
    const options = { params: { path: { workspace_id: workspace.id, harness_id: harness.id } } };
    return call(
      archive
        ? http.POST("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/archive", options)
        : http.POST("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/unarchive", options),
    );
  });

  const download = () => {
    const url = URL.createObjectURL(new Blob([JSON.stringify(config, null, 2)], { type: "application/json" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = `${harness.name.toLowerCase().replace(/[^a-z0-9]+/g, "-") || "harness"}.json`;
    link.click();
    URL.revokeObjectURL(url);
  };

  return (
    <section className="harness-head" aria-label="Harness details">
      <div className="harness-title">
        <h1>{harness.name}</h1>
        <p>
          {project && <><Link to={`/w/${workspace.id}/harnesses?project=${project.id}`}>{project.name}</Link>{project.private && " (private)"}. </>}
          Revision {harness.head_revision}, updated <TimeAgo iso={harness.updated_at} />
        </p>
      </div>
      <nav ref={tabs} className="tabs" aria-label="Harness">
        <NavLink to={`${base}/build`}>Builder</NavLink>
        <NavLink to={`${base}/playground`}>Playground</NavLink>
        <NavLink to={`${base}/evaluations`}>Evaluations</NavLink>
        <NavLink to={`${base}/traces`}>Traces</NavLink>
        <NavLink to={`${base}/revisions`}>Revisions</NavLink>
        <NavLink to={`${base}/releases`}>Releases</NavLink>
      </nav>
      <Menu label="Harness actions" summary={<MoreHorizontal size={18} aria-hidden />}>
        {can("harness:write") && !archived && (
          <button type="button" onClick={() => setOpen("details")}>
            <Pencil size={15} aria-hidden /> Rename or describe
          </button>
        )}
        {can("projects:manage") && (
          <button type="button" onClick={() => setOpen("move")}>
            <FolderInput size={15} aria-hidden /> Move to a project
          </button>
        )}
        <button type="button" onClick={download}>
          <Download size={15} aria-hidden /> Download as JSON
        </button>
        {can("harness:archive") && !archived && (
          <button type="button" onClick={() => setOpen("archive")}>
            <Archive size={15} aria-hidden /> Archive
          </button>
        )}
      </Menu>
      {archived && (
        <div className="banner">
          <span>This harness is archived, so it is read-only.</span>
          {can("harness:archive") && (
            <button
              type="button"
              className="button"
              disabled={setArchived.isPending}
              onClick={() => setArchived.mutate(false, { onSuccess: () => toast("Restored from archive") })}
            >
              Restore
            </button>
          )}
          {setArchived.error && <span role="alert">{errorMessage(setArchived.error)}</span>}
        </div>
      )}
      {open === "details" && <DetailsDialog harness={harness} onClose={() => setOpen(null)} />}
      {open === "move" && <MoveDialog harness={harness} onClose={() => setOpen(null)} />}
      {open === "archive" && (
        <ConfirmDialog
          title={`Archive ${harness.name}?`}
          body="It leaves the harness list and becomes read-only. Its revisions are kept, and you can restore it."
          confirm="Archive"
          danger
          busy={setArchived.isPending}
          error={setArchived.error ? errorMessage(setArchived.error) : undefined}
          onConfirm={() =>
            setArchived.mutate(true, {
              onSuccess: () => {
                setOpen(null);
                toast("Archived");
              },
            })
          }
          onClose={() => setOpen(null)}
        />
      )}
    </section>
  );
}

