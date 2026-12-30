import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { call, errorMessage, http, type AuditEvent, type Member, type Role } from "@/api/client";
import { meQuery, useMe } from "@/api/queries";
import { ConfirmDialog } from "@/components/Dialog";
import { ErrorState, Loading, TimeAgo } from "@/components/feedback";
import { useToast } from "@/components/Toast";
import { ProjectsSection } from "@/features/projects/ProjectsSection";
import { CredentialsSection } from "./CredentialsSection";
import { ReviewWebhookSection } from "./ReviewWebhookSection";
import { useWorkspace } from "@/features/shell/workspace";

const ROLES: { value: Role; label: string }[] = [
  { value: "owner", label: "Owner" },
  { value: "admin", label: "Admin" },
  { value: "developer", label: "Developer" },
  { value: "evaluator", label: "Evaluator" },
  { value: "operator", label: "Operator" },
  { value: "viewer", label: "Viewer" },
];

export function SettingsPage() {
  const { workspace, can } = useWorkspace();
  return (
    <main className="page settings" id="main">
      <title>Settings · Cortex Studio</title>
      <header className="page-head">
        <h1>Workspace settings</h1>
      </header>
      {can("workspace:manage") && <NameSection key={workspace.name} />}
      <MembersSection />
      <ProjectsSection />
      <CredentialsSection />
      {can("workspace:manage") && <ReviewWebhookSection />}
      {can("audit:read") && <AuditSection />}
    </main>
  );
}

function NameSection() {
  const { workspace } = useWorkspace();
  const client = useQueryClient();
  const toast = useToast();
  const [name, setName] = useState(workspace.name);
  const rename = useMutation({
    mutationFn: () =>
      call(http.PATCH("/v1/workspaces/{workspace_id}", { params: { path: { workspace_id: workspace.id } }, body: { name } })),
    onSuccess: () => {
      toast("Workspace renamed");
      void client.invalidateQueries({ queryKey: meQuery.queryKey });
      void client.invalidateQueries({ queryKey: ["audit", workspace.id] });
    },
  });
  return (
    <section>
      <h2>Name</h2>
      <form
        className="inline-form"
        onSubmit={(event) => {
          event.preventDefault();
          rename.mutate();
        }}
      >
        <input aria-label="Workspace name" value={name} maxLength={80} required onChange={(e) => setName(e.target.value)} />
        <button type="submit" className="button" disabled={rename.isPending || !name.trim() || name === workspace.name}>
          Rename
        </button>
      </form>
      {rename.error && <p className="form-error" role="alert">{errorMessage(rename.error)}</p>}
    </section>
  );
}

function MembersSection() {
  const { workspace, can } = useWorkspace();
  const me = useMe();
  const client = useQueryClient();
  const toast = useToast();
  const manage = can("members:manage");
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("developer");
  const [removing, setRemoving] = useState<Member | null>(null);
  const members = useQuery({
    queryKey: ["members", workspace.id],
    queryFn: () => call(http.GET("/v1/workspaces/{workspace_id}/members", { params: { path: { workspace_id: workspace.id } } })),
  });
  const refresh = () => {
    void client.invalidateQueries({ queryKey: ["members", workspace.id] });
    void client.invalidateQueries({ queryKey: ["audit", workspace.id] });
    void client.invalidateQueries({ queryKey: meQuery.queryKey });
    void client.invalidateQueries({ queryKey: ["projects", workspace.id] });
  };
  const add = useMutation({
    mutationFn: () =>
      call(http.POST("/v1/workspaces/{workspace_id}/members", { params: { path: { workspace_id: workspace.id } }, body: { email, role } })),
    onSuccess: (member) => {
      setEmail("");
      toast(`Added ${member.name}`);
      refresh();
    },
  });
  const memberPath = (userId: string) => ({ params: { path: { workspace_id: workspace.id, user_id: userId } } });
  const change = useMutation({
    mutationFn: (next: { userId: string; role: Role }) =>
      call(http.PATCH("/v1/workspaces/{workspace_id}/members/{user_id}", { ...memberPath(next.userId), body: { role: next.role } })),
    onSuccess: (member) => {
      toast(`${member.name} is now ${member.role}`);
      refresh();
    },
  });
  const remove = useMutation({
    mutationFn: (userId: string) => call(http.DELETE("/v1/workspaces/{workspace_id}/members/{user_id}", memberPath(userId))),
    onSuccess: () => {
      setRemoving(null);
      toast("Member removed");
      refresh();
    },
  });
  const isOwner = workspace.role === "owner";
  const assignable = ROLES.filter((r) => isOwner || r.value !== "owner");

  return (
    <section>
      <h2>Members</h2>
      <p className="hint">
        Owners and admins manage everything. Developers change harnesses and what is in staging. Evaluators run harnesses and measure them. Operators release to production and review runs. Viewers only read.
      </p>
      {members.isPending ? (
        <Loading rows={2} />
      ) : members.isError ? (
        <ErrorState error={members.error} onRetry={() => void members.refetch()} />
      ) : (
        <ul className="members">
          {members.data.map((m) => {
            const editable = manage && (isOwner || m.role !== "owner");
            return (
              <li key={m.user_id}>
                <span>
                  <strong>{m.name}{m.user_id === me.id && " (you)"}</strong>
                  <span className="hint">{m.email}</span>
                </span>
                {editable ? (
                  <>
                    <select aria-label={`Role for ${m.name}`} value={m.role} disabled={change.isPending} onChange={(e) => change.mutate({ userId: m.user_id, role: e.target.value as Role })}>
                      {assignable.map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
                    </select>
                    <button type="button" className="button quiet" aria-label={`Remove ${m.name}`} onClick={() => setRemoving(m)}>Remove</button>
                  </>
                ) : (
                  <span>{ROLES.find((r) => r.value === m.role)?.label}</span>
                )}
              </li>
            );
          })}
        </ul>
      )}
      {change.error && <p className="form-error" role="alert">{errorMessage(change.error)}</p>}
      {manage && (
        <form
          className="inline-form"
          onSubmit={(event) => {
            event.preventDefault();
            add.mutate();
          }}
        >
          <input type="email" required aria-label="Email of the person to add" placeholder="name@company.com" value={email} onChange={(e) => setEmail(e.target.value)} />
          <select aria-label="Role for the new member" value={role} onChange={(e) => setRole(e.target.value as Role)}>
            {assignable.map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
          </select>
          <button type="submit" className="button" disabled={add.isPending}>Add member</button>
        </form>
      )}
      {add.error && <p className="form-error" role="alert">{errorMessage(add.error)}</p>}
      {removing && (
        <ConfirmDialog
          title={`Remove ${removing.name}?`}
          body="They lose access to this workspace straight away. Their revisions stay in the history."
          confirm="Remove"
          danger
          busy={remove.isPending}
          error={remove.error ? errorMessage(remove.error) : undefined}
          onConfirm={() => remove.mutate(removing.user_id)}
          onClose={() => {
            remove.reset();
            setRemoving(null);
          }}
        />
      )}
    </section>
  );
}

const ACTIONS: Record<string, string> = {
  "workspace.created": "created workspace",
  "workspace.renamed": "renamed the workspace to",
  "member.added": "added",
  "member.role_changed": "changed the role of",
  "member.removed": "removed",
  "harness.created": "created harness",
  "harness.updated": "updated the details of",
  "harness.config_changed": "changed",
  "harness.revision_restored": "restored a revision of",
  "harness.archived": "archived",
  "review.approved": "let a run go on in",
  "review.declined": "stopped a run of",
  "tool.tested": "tested a tool of",
  "test_cases.added": "added test cases to",
  "test_cases.changed": "changed a test case of",
  "test_cases.removed": "removed a test case of",
  "test_set.added": "added a test set to",
  "test_set.renamed": "renamed a test set of",
  "test_set.removed": "removed a test set of",
  "access_key.created": "made an access key for",
  "access_key.revoked": "revoked an access key of",
  "release.promoted": "released",
  "release.rolled_back": "rolled back",
  "release.withdrawn": "took a stage out of use for",
  "evaluation.started": "started an evaluation of",
  "evaluation.cancelled": "stopped an evaluation of",
  "harness.unarchived": "restored from archive",
  "harness.moved": "moved",
  "project.created": "created the project",
  "project.updated": "changed the project",
  "project.deleted": "deleted the project",
  "project.member_set": "gave someone a role in",
  "project.member_removed": "took away a role in",
  "fragment.created": "created the fragment",
  "fragment.changed": "changed the fragment",
  "fragment.described": "described the fragment",
  "fragment.archived": "archived the fragment",
  "fragment.unarchived": "restored the fragment",
  "credential.added": "stored the API key",
  "credential.replaced": "replaced the API key",
  "credential.removed": "removed the API key",
  "review_webhook.set": "turned on review notices to",
  "review_webhook.removed": "turned off review notices to",
};

function detail({ details }: AuditEvent): string {
  const { revision, modules, role, previous, origin, stage, replaced, key, policy, person, private: hidden, from_project, to_project } = details as { person?: string; private?: boolean; from_project?: string | null; to_project?: string | null; policy?: string; stage?: string; key?: string; replaced?: number; revision?: number; modules?: string[]; role?: string; previous?: string; origin?: string };
  if (from_project !== undefined) return to_project ? `Into ${to_project}` : `Out of ${from_project}`;
  if (person) return previous ? `${person}, ${previous} to ${role}` : `${person}, ${role}`;
  if (hidden !== undefined) return hidden ? "Private" : "Open to the workspace";
  if (policy) return `Asked by ${policy}`;
  if (key) return `${key}, for ${stage}`;
  if (stage) return revision ? `Revision ${revision} to ${stage}` : `Revision ${replaced} from ${stage}`;
  if (origin) return `for ${origin}`;
  if (revision) return `Revision ${revision}${modules?.length ? `: ${modules.join(", ")}` : ""}`;
  if (role) return previous ? `${previous} to ${role}` : `as ${role}`;
  return previous ? `was ${previous}` : "";
}

function AuditSection() {
  const { workspace } = useWorkspace();
  const log = useInfiniteQuery({
    queryKey: ["audit", workspace.id],
    queryFn: ({ pageParam }) =>
      call(
        http.GET("/v1/workspaces/{workspace_id}/audit-events", {
          params: { path: { workspace_id: workspace.id }, query: { limit: 20, ...(pageParam && { cursor: pageParam }) } },
        }),
      ),
    initialPageParam: "",
    getNextPageParam: (page) => page.next_cursor,
    staleTime: 0,
  });
  return (
    <section>
      <h2>Audit log</h2>
      {log.isPending ? (
        <Loading />
      ) : log.isError ? (
        <ErrorState error={log.error} onRetry={() => void log.refetch()} />
      ) : (
        <ol className="audit">
          {log.data.pages.flatMap((p) => p.items).map((e) => (
            <li key={e.id}>
              <span>
                {e.actor_name} {ACTIONS[e.action] ?? e.action} <strong>{e.target_label}</strong>
              </span>
              <span className="hint">{detail(e)}</span>
              <TimeAgo iso={e.created_at} />
            </li>
          ))}
        </ol>
      )}
      {log.hasNextPage && (
        <button type="button" className="button" disabled={log.isFetchingNextPage} onClick={() => void log.fetchNextPage()}>Show more</button>
      )}
    </section>
  );
}
