import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { useId, useState, type ReactNode } from "react";
import { call, errorMessage, http, type Credential } from "@/api/client";
import { credentialsQuery } from "@/api/queries";
import { ConfirmDialog, Dialog } from "@/components/Dialog";
import { ErrorState, Loading, TimeAgo } from "@/components/feedback";
import { useToast } from "@/components/Toast";
import { useWorkspace } from "@/features/shell/workspace";

type Open = { kind: "add" } | { kind: "replace" | "remove"; credential: Credential } | null;

/** Refreshes what a change to the keys shows up in. */
function useRefresh() {
  const { workspace } = useWorkspace();
  const client = useQueryClient();
  return () => {
    void client.invalidateQueries({ queryKey: ["credentials", workspace.id] });
    void client.invalidateQueries({ queryKey: ["audit", workspace.id] });
  };
}

export function CredentialsSection() {
  const { workspace, can } = useWorkspace();
  const manage = can("credentials:manage");
  const [open, setOpen] = useState<Open>(null);
  const keys = useQuery(credentialsQuery(workspace.id));
  const close = () => setOpen(null);
  return (
    <section>
      <h2>API keys</h2>
      <p className="hint">
        For models that are called over the internet, and for tools that need one. A key is encrypted, goes only to the server it is for, and cannot be read back here.
      </p>
      {keys.isPending ? (
        <Loading rows={2} />
      ) : keys.isError ? (
        <ErrorState error={keys.error} onRetry={() => void keys.refetch()} />
      ) : (
        <>
          {!keys.data.can_store && (
            <div className="setup-note">
              <p>This server cannot store keys yet. Whoever runs it has to give it a key of its own to encrypt with:</p>
              <ol>
                <li>In the <code>backend</code> folder, run <code>uv run python -m tyrantera.core.vault</code>.</li>
                <li>Put the line it prints in <code>backend/.env</code>, and keep a copy somewhere safe.</li>
                <li>Restart the server.</li>
              </ol>
            </div>
          )}
          {keys.data.items.length > 0 ? (
            <ul className="members">
              {keys.data.items.map((c) => (
                <li key={c.name}>
                  <span>
                    <strong>{c.name}</strong>
                    <span className="hint">Only for {c.origin}, as {c.header}{c.scheme && ` ${c.scheme}`}</span>
                    <span className="hint">{c.used_by.length ? `Used by ${c.used_by.join(", ")}` : "Not used yet"}</span>
                    {!c.readable && <span className="form-error">The server can no longer read this key. Replace it.</span>}
                  </span>
                  <TimeAgo iso={c.updated_at} />
                  {manage && (
                    <>
                      <button type="button" className="button quiet" disabled={!keys.data.can_store} aria-label={`Replace ${c.name}`} onClick={() => setOpen({ kind: "replace", credential: c })}>Replace</button>
                      <button type="button" className="button quiet" aria-label={`Remove ${c.name}`} onClick={() => setOpen({ kind: "remove", credential: c })}>Remove</button>
                    </>
                  )}
                </li>
              ))}
            </ul>
          ) : (
            keys.data.can_store && <p className="hint">No keys stored.{!manage && " An owner or admin can add one."}</p>
          )}
          {manage && keys.data.can_store && (
            <button type="button" className="button" onClick={() => setOpen({ kind: "add" })}><Plus size={15} aria-hidden /> Store a key</button>
          )}
        </>
      )}
      {open?.kind === "add" && <AddDialog origins={keys.data?.model_origins ?? {}} onClose={close} />}
      {open?.kind === "replace" && <ReplaceDialog credential={open.credential} onClose={close} />}
      {open?.kind === "remove" && <RemoveDialog credential={open.credential} onClose={close} />}
    </section>
  );
}

function Field({ label, hint, children }: { label: string; hint?: string; children: (props: { id: string; "aria-describedby": string | undefined }) => ReactNode }) {
  const id = useId();
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      {children({ id, "aria-describedby": hint && `${id}-hint` })}
      {hint && <p className="hint" id={`${id}-hint`}>{hint}</p>}
    </div>
  );
}

function SecretField({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  return (
    <Field label="Key" hint="8 characters or more. You will not see it again, so keep your own copy.">
      {(field) => <input {...field} type="password" className="code" autoComplete="off" data-1p-ignore required minLength={8} maxLength={4000} value={value} onChange={(e) => onChange(e.target.value)} />}
    </Field>
  );
}

/** The API answers a bad field with a list. Its first entry says what to change. */
function problem(error: unknown): string {
  const details = (error as { details?: unknown }).details;
  const first: unknown = Array.isArray(details) ? details[0] : undefined;
  const message = (first as { message?: string } | undefined)?.message;
  return message ? message.replace(/^Value error, /, "") : errorMessage(error);
}

const WAYS = { Bearer: "Authorization: Bearer", Token: "Authorization: Token", Basic: "Authorization: Basic", own: "In a header of its own" } as const;

/** Where people find each provider's keys. Their servers are set by whoever runs Tyrantera. */
const PROVIDERS = {
  anthropic: ["Claude models", "From the Claude Console, under API keys."],
  openai: ["OpenAI models", "From the OpenAI platform, under API keys."],
  google_gemini: ["Gemini models", "From Google AI Studio, under API keys."],
} as const;
type Purpose = keyof typeof PROVIDERS | "azure" | "other";

function AddDialog({ origins, onClose }: { origins: Record<string, string>; onClose: () => void }) {
  const { workspace } = useWorkspace();
  const toast = useToast();
  const refresh = useRefresh();
  const providers = (Object.keys(PROVIDERS) as (keyof typeof PROVIDERS)[]).filter((p) => origins[p]);
  const [purpose, setPurpose] = useState<Purpose>(providers[0] ?? "other");
  const [name, setName] = useState("");
  const [origin, setOrigin] = useState("");
  const [secret, setSecret] = useState("");
  const [way, setWay] = useState<keyof typeof WAYS>("Bearer");
  const [header, setHeader] = useState("X-Api-Key");
  const fixed = origins[purpose];
  const custom = purpose === "other";
  let sent: { header: string; scheme: "" | "Bearer" | "Basic" | "Token" } = { header: "Authorization", scheme: "Bearer" };
  if (purpose === "azure") sent = { header: "api-key", scheme: "" };
  else if (purpose === "google_gemini") sent = { header: "x-goog-api-key", scheme: "" };
  else if (custom) sent = way === "own" ? { header, scheme: "" } : { header: "Authorization", scheme: way };
  let hint = "For a tool, or a model server that is not listed here.";
  if (purpose === "azure") hint = "From your resource in the Azure portal, under Keys and Endpoint.";
  else if (!custom) hint = `${PROVIDERS[purpose][1]} Only sent to ${fixed}.`;
  const add = useMutation({
    mutationFn: () =>
      call(
        http.POST("/v1/workspaces/{workspace_id}/credentials", {
          params: { path: { workspace_id: workspace.id } },
          body: { name, secret, origin: fixed ?? origin, ...sent },
        }),
      ),
    onSuccess: () => {
      toast(`Stored ${name}`);
      refresh();
      onClose();
    },
  });
  return (
    <Dialog title="Store a key" onClose={onClose}>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          add.mutate();
        }}
      >
        <Field label="What it is for" hint={hint}>
          {(field) => (
            <select {...field} value={purpose} onChange={(e) => setPurpose(e.target.value as Purpose)}>
              {providers.map((p) => <option key={p} value={p}>{PROVIDERS[p][0]}</option>)}
              <option value="azure">Azure models</option>
              <option value="other">A tool or another server</option>
            </select>
          )}
        </Field>
        <Field label="Name" hint="Harnesses refer to it by this name. Lowercase letters, numbers, - and _.">
          {(field) => <input {...field} type="text" className="code" required pattern="[a-z][a-z0-9_\-]{0,63}" title="Start with a lowercase letter, then lowercase letters, numbers, - or _" placeholder={custom ? "orders-api" : purpose.replace("google_", "")} value={name} onChange={(e) => setName(e.target.value)} />}
        </Field>
        {!fixed && <Field label="Server" hint="The only place it is ever sent. Write just the start of the address.">
          {(field) => <input {...field} type="url" className="code" required placeholder={purpose === "azure" ? "https://your-resource.openai.azure.com" : "https://api.example.com"} value={origin} onChange={(e) => setOrigin(e.target.value)} />}
        </Field>}
        <SecretField value={secret} onChange={setSecret} />
        {custom && <Field label="How it is sent" hint="The service's documentation says which. Bearer is the most common.">
          {(field) => (
            <select {...field} value={way} onChange={(e) => setWay(e.target.value as keyof typeof WAYS)}>
              {Object.entries(WAYS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          )}
        </Field>}
        {custom && way === "own" && (
          <Field label="Header">
            {(field) => <input {...field} type="text" className="code" required pattern="[A-Za-z0-9\-]{1,100}" title="Letters, numbers and -" value={header} onChange={(e) => setHeader(e.target.value)} />}
          </Field>
        )}
        {add.error && <p className="form-error" role="alert">{problem(add.error)}</p>}
        <div className="dialog-actions">
          <button type="button" className="button" onClick={onClose}>Cancel</button>
          <button type="submit" className="button primary" disabled={add.isPending}>Store key</button>
        </div>
      </form>
    </Dialog>
  );
}

function ReplaceDialog({ credential, onClose }: { credential: Credential; onClose: () => void }) {
  const { workspace } = useWorkspace();
  const toast = useToast();
  const refresh = useRefresh();
  const [secret, setSecret] = useState("");
  const replace = useMutation({
    mutationFn: () =>
      call(http.PUT("/v1/workspaces/{workspace_id}/credentials/{name}/secret", { params: { path: { workspace_id: workspace.id, name: credential.name } }, body: { secret } })),
    onSuccess: () => {
      toast(`Replaced ${credential.name}`);
      refresh();
      onClose();
    },
  });
  return (
    <Dialog title={`Replace ${credential.name}`} onClose={onClose}>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          replace.mutate();
        }}
      >
        <p className="dialog-text">The next call uses the new key. It still goes only to {credential.origin}.</p>
        <SecretField value={secret} onChange={setSecret} />
        {replace.error && <p className="form-error" role="alert">{problem(replace.error)}</p>}
        <div className="dialog-actions">
          <button type="button" className="button" onClick={onClose}>Cancel</button>
          <button type="submit" className="button primary" disabled={replace.isPending}>Replace key</button>
        </div>
      </form>
    </Dialog>
  );
}

function RemoveDialog({ credential, onClose }: { credential: Credential; onClose: () => void }) {
  const { workspace } = useWorkspace();
  const toast = useToast();
  const refresh = useRefresh();
  const remove = useMutation({
    mutationFn: () => call(http.DELETE("/v1/workspaces/{workspace_id}/credentials/{name}", { params: { path: { workspace_id: workspace.id, name: credential.name } } })),
    onSuccess: () => {
      toast(`Removed ${credential.name}`);
      refresh();
      onClose();
    },
  });
  const users = credential.used_by;
  return (
    <ConfirmDialog
      title={`Remove ${credential.name}?`}
      body={`${users.length ? `${users.join(", ")} will not run until it uses another key. ` : ""}This cannot be undone. It does not cancel the key at the service it belongs to.`}
      confirm="Remove"
      danger
      busy={remove.isPending}
      error={remove.error ? errorMessage(remove.error) : undefined}
      onConfirm={() => remove.mutate()}
      onClose={onClose}
    />
  );
}
