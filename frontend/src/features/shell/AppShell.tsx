import { useMutation, useQuery, useQueryClient, useSuspenseQuery } from "@tanstack/react-query";
import { ChevronDown, LogOut, Plus } from "lucide-react";
import { useMemo, useState } from "react";
import { Link, Navigate, NavLink, Outlet, useLocation, useNavigate, useParams } from "react-router";
import { call, errorMessage, http, type Workspace } from "@/api/client";
import { meQuery, projectsQuery, reviewsQuery, useMe } from "@/api/queries";
import { Dialog } from "@/components/Dialog";
import { EmptyState } from "@/components/feedback";
import { Menu } from "@/components/Menu";
import { plural } from "@/features/harness/lib/modules";
import { Mark } from "./Mark";
import { WorkspaceContext, type WorkspaceAccess } from "./workspace";

const LAST_WORKSPACE = "tyr.workspace";

export function RequireUser() {
  const { data: me } = useSuspenseQuery(meQuery);
  const location = useLocation();
  if (!me) return <Navigate to={`/sign-in?next=${encodeURIComponent(location.pathname)}`} replace />;
  return <Outlet />;
}

export function HomeRedirect() {
  const { workspaces } = useMe();
  const last = localStorage.getItem(LAST_WORKSPACE);
  const target = workspaces.find((w) => w.id === last) ?? workspaces[0];
  if (target) return <Navigate to={`/w/${target.id}`} replace />;
  return (
    <>
      <TopBar workspace={null} />
      <main className="page" id="main">
        <title>Workspaces · Cortex Studio</title>
        <EmptyState page title="You are not in a workspace">Create one from the workspace menu, or ask someone to add you to theirs.</EmptyState>
      </main>
    </>
  );
}

export function WorkspaceRoute() {
  const { workspaceId } = useParams();
  const me = useMe();
  const workspace = me.workspaces.find((w) => w.id === workspaceId);
  const access = useMemo<WorkspaceAccess | null>(
    () => workspace ? { workspace, can: (p) => workspace.permissions.includes(p) } : null,
    [workspace],
  );
  if (!access) {
    return (
      <>
        <TopBar workspace={null} />
        <main className="page" id="main">
          <title>Workspace not found · Cortex Studio</title>
          <EmptyState page title="Workspace not found" action={<Link className="button" to="/">Go to your workspace</Link>}>
            It does not exist, or you are not a member.
          </EmptyState>
        </main>
      </>
    );
  }
  localStorage.setItem(LAST_WORKSPACE, access.workspace.id);
  return (
    <WorkspaceContext value={access}>
      <TopBar workspace={access.workspace} />
      <Outlet key={access.workspace.id} />
    </WorkspaceContext>
  );
}

function TopBar({ workspace }: { workspace: Workspace | null }) {
  const me = useMe();
  const inHarness = useParams().harnessId !== undefined;
  const client = useQueryClient();
  const [creating, setCreating] = useState(false);
  const signOut = useMutation({
    mutationFn: () => call(http.POST("/v1/auth/logout")),
    onSuccess: () => {
      client.clear();
      window.location.assign("/sign-in");
    },
  });
  return (
    <header className="topbar">
      <a className="skip" href="#main">Skip to content</a>
      <Link to="/" aria-label="Cortex Studio home"><Mark /></Link>
      <Menu start summary={<><span>{workspace?.name ?? "Choose a workspace"}</span> <ChevronDown size={14} aria-hidden /></>}>
        {me.workspaces.map((w) => (
          <Link key={w.id} to={`/w/${w.id}`} aria-current={w.id === workspace?.id || undefined}>
            {w.name}
          </Link>
        ))}
        <button type="button" onClick={() => setCreating(true)}>
          <Plus size={15} aria-hidden /> New workspace
        </button>
      </Menu>
      {workspace && (
        <nav aria-label="Workspace">
          <NavLink to={`/w/${workspace.id}`} end>Overview</NavLink>
          <NavLink to={`/w/${workspace.id}/harnesses`} className={({ isActive }) => (isActive || inHarness ? "active" : "")}>Harnesses</NavLink>
          <NavLink to={`/w/${workspace.id}/fragments`}>Fragments</NavLink>
          <ReviewsLink workspace={workspace} />
          <NavLink to={`/w/${workspace.id}/settings`}>Settings</NavLink>
        </nav>
      )}
      <Menu className="user-menu" summary={<><span>{me.name}</span> <ChevronDown size={14} aria-hidden /></>}>
        <span className="menu-note">{me.email}</span>
        <button type="button" onClick={() => signOut.mutate()}>
          <LogOut size={15} aria-hidden /> Sign out
        </button>
      </Menu>
      {creating && <NewWorkspaceDialog onClose={() => setCreating(false)} />}
    </header>
  );
}

function ReviewsLink({ workspace }: { workspace: Workspace }) {
  const workspaceId = workspace.id;
  const projects = useQuery(projectsQuery(workspaceId)).data ?? [];
  const reviewer = [workspace, ...projects].some((place) => place.permissions.includes("run:review"));
  const waiting = useQuery({ ...reviewsQuery(workspaceId), enabled: reviewer }).data?.length ?? 0;
  if (!reviewer) return null;
  return (
    <>
      <NavLink to={`/w/${workspaceId}/reviews`}>
        Reviews{waiting > 0 && <span className="waiting-count">{waiting}<span className="visually-hidden"> waiting</span></span>}
      </NavLink>
      <span className="visually-hidden" role="status">{waiting > 0 && `${plural(waiting, "run")} to review`}</span>
    </>
  );
}

function NewWorkspaceDialog({ onClose }: { onClose: () => void }) {
  const client = useQueryClient();
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const create = useMutation({
    mutationFn: () => call(http.POST("/v1/workspaces", { body: { name } })),
    onSuccess: async (workspace) => {
      await client.invalidateQueries({ queryKey: meQuery.queryKey });
      onClose();
      void navigate(`/w/${workspace.id}`);
    },
  });
  return (
    <Dialog title="New workspace" onClose={onClose}>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          create.mutate();
        }}
      >
        <div className="field">
          <label htmlFor="workspace-name">Name</label>
          <input id="workspace-name" autoFocus required maxLength={80} value={name} onChange={(e) => setName(e.target.value)} />
          <p className="hint">Harnesses and members are kept separate between workspaces.</p>
        </div>
        {create.error && <p className="form-error" role="alert">{errorMessage(create.error)}</p>}
        <div className="dialog-actions">
          <button type="button" className="button" onClick={onClose}>Cancel</button>
          <button type="submit" className="button primary" disabled={create.isPending || !name.trim()}>Create workspace</button>
        </div>
      </form>
    </Dialog>
  );
}
