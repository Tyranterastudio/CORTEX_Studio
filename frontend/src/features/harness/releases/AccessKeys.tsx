import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Copy, Plus } from "lucide-react";
import { useId, useState, type FormEvent } from "react";
import { call, errorMessage, http, type AccessKey } from "@/api/client";
import { accessKeysQuery, harnessKeys } from "@/api/queries";
import { ConfirmDialog, Dialog } from "@/components/Dialog";
import { ErrorState, Loading, TimeAgo } from "@/components/feedback";
import { useToast } from "@/components/Toast";
import { useWorkspace } from "@/features/shell/workspace";
import { useDraft } from "../builder/draft";
import { exampleValues, LANGUAGES, snippet, type Language } from "./snippets";

const day = (iso: string) => new Date(iso).toLocaleDateString("en", { dateStyle: "medium" });
const expired = (key: AccessKey) => key.expires_at !== null && new Date(key.expires_at) <= new Date();

/** Keys that let an application run a stage, and a request to start from. */
export function AccessKeys() {
  const { workspace, can } = useWorkspace();
  const { harness } = useDraft();
  const [making, setMaking] = useState(false);
  const [revoking, setRevoking] = useState<AccessKey | null>(null);
  const keys = useQuery(accessKeysQuery(workspace.id, harness.id));
  const active = keys.data?.filter((k) => k.revoked_at === null) ?? [];
  return (
    <section aria-labelledby="access-keys">
      <h2 id="access-keys">Call it from your application</h2>
      <p className="hint">An access key runs whatever is in its stage, and opens nothing else. Your application follows each release without a change.</p>
      {keys.isPending ? (
        <Loading rows={2} />
      ) : !keys.data ? (
        <ErrorState error={keys.error} onRetry={() => void keys.refetch()} />
      ) : (
        active.length > 0 && (
          <ul className="members" aria-label="Access keys">
            {active.map((key) => (
              <li key={key.id}>
                <span>
                  <strong>{key.name}</strong>
                  <span className="hint">For {key.stage}, ends in <code>{key.ending}</code>, up to {key.runs_per_minute} runs a minute</span>
                  <span className="hint">Made by {key.created_by}. {key.last_used_at ? <>Last used <TimeAgo iso={key.last_used_at} />.</> : "Not used yet."}</span>
                </span>
                {expired(key) ? <span className="form-error">Expired</span> : <span className="hint">{key.expires_at ? `Until ${day(key.expires_at)}` : "Does not expire"}</span>}
                {can(`release:${key.stage}`) && (
                  <button type="button" className="button quiet" aria-label={`Revoke ${key.name}`} onClick={() => setRevoking(key)}>Revoke</button>
                )}
              </li>
            ))}
          </ul>
        )
      )}
      {can("release:staging") && harness.archived_at === null && (
        <button type="button" className="button" onClick={() => setMaking(true)}><Plus size={15} aria-hidden /> Make an access key</button>
      )}
      <Example />
      {making && <MakeDialog onClose={() => setMaking(false)} />}
      {revoking && <RevokeDialog accessKey={revoking} onClose={() => setRevoking(null)} />}
    </section>
  );
}

function CopyButton({ text, label }: { text: string; label: string }) {
  const toast = useToast();
  return (
    <button type="button" className="button" onClick={() => void navigator.clipboard.writeText(text).then(() => toast("Copied"))}>
      <Copy size={14} aria-hidden /> {label}
    </button>
  );
}

function Example() {
  const { harness } = useDraft();
  const [language, setLanguage] = useState<Language>("Python");
  const text = snippet(language, `${window.location.origin}/v1/harnesses/${harness.id}/runs`, exampleValues(harness.config));
  return (
    <div className="call-example">
      <div className="call-example-head">
        <div className="view-switch" role="group" aria-label="Language">
          {LANGUAGES.map((l) => (
            <button key={l} type="button" aria-pressed={l === language} onClick={() => setLanguage(l)}>{l}</button>
          ))}
        </div>
        <CopyButton text={text} label="Copy" />
      </div>
      <pre tabIndex={0} aria-label="Example request">{text}</pre>
      <p className="hint">
        Put the key in <code>TYRANTERA_KEY</code> on your server, never in a web page or an app that people install. Nobody is there to approve anything, so tool calls that need approval are declined. A policy that escalates waits up to 10 minutes for a reviewer.
      </p>
    </div>
  );
}

function useRefresh() {
  const { workspace } = useWorkspace();
  const { harness } = useDraft();
  const client = useQueryClient();
  return () => {
    void client.invalidateQueries({ queryKey: harnessKeys.accessKeys(workspace.id, harness.id) });
    void client.invalidateQueries({ queryKey: ["audit", workspace.id] });
  };
}

function MakeDialog({ onClose }: { onClose: () => void }) {
  const id = useId();
  const { workspace, can } = useWorkspace();
  const { harness } = useDraft();
  const refresh = useRefresh();
  const [name, setName] = useState("");
  const [stage, setStage] = useState<AccessKey["stage"]>(can("release:production") ? "production" : "staging");
  const [days, setDays] = useState("90");
  const [pace, setPace] = useState("60");
  const make = useMutation({
    mutationFn: () =>
      call(
        http.POST("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/access-keys", {
          params: { path: { workspace_id: workspace.id, harness_id: harness.id } },
          body: { name, stage, expires_in_days: days ? Number(days) : null, runs_per_minute: Number(pace) },
        }),
      ),
    onSuccess: refresh,
    // The key itself must not stay in the page's memory after this dialog.
    gcTime: 0,
  });
  if (make.data) {
    return (
      <Dialog title={`Copy ${make.data.key.name} now`} sticky onClose={onClose}>
        <p className="dialog-text">This is the only time it is shown. If you lose it, make another and revoke this one.</p>
        <div className="field">
          <label htmlFor={`${id}-secret`}>Access key</label>
          <input id={`${id}-secret`} type="text" className="code" readOnly value={make.data.secret} onFocus={(e) => e.target.select()} />
        </div>
        <div className="dialog-actions">
          <CopyButton text={make.data.secret} label="Copy key" />
          <button type="button" className="button primary" onClick={onClose}>I have copied it</button>
        </div>
      </Dialog>
    );
  }
  const submit = (event: FormEvent) => {
    event.preventDefault();
    make.mutate();
  };
  return (
    <Dialog title="Make an access key" onClose={onClose}>
      <form onSubmit={submit}>
        <div className="field">
          <label htmlFor={`${id}-name`}>Name</label>
          <input id={`${id}-name`} type="text" required maxLength={80} placeholder="Web shop" value={name} onChange={(e) => setName(e.target.value)} />
        </div>
        <div className="field">
          <label htmlFor={`${id}-stage`}>Runs what is in</label>
          <select id={`${id}-stage`} value={stage} onChange={(e) => setStage(e.target.value as AccessKey["stage"])}>
            <option value="staging">Staging</option>
            {can("release:production") && <option value="production">Production</option>}
          </select>
        </div>
        <div className="field">
          <label htmlFor={`${id}-days`}>Expires</label>
          <select id={`${id}-days`} value={days} onChange={(e) => setDays(e.target.value)}>
            <option value="30">In 30 days</option>
            <option value="90">In 90 days</option>
            <option value="365">In a year</option>
            <option value="">Never</option>
          </select>
        </div>
        <div className="field">
          <label htmlFor={`${id}-pace`}>Runs a minute, at most</label>
          <input id={`${id}-pace`} type="number" required min={1} max={6000} step={1} value={pace} onChange={(e) => setPace(e.target.value)} />
        </div>
        {make.error && <p className="form-error" role="alert">{errorMessage(make.error)}</p>}
        <div className="dialog-actions">
          <button type="button" className="button" onClick={onClose}>Cancel</button>
          <button type="submit" className="button primary" disabled={make.isPending}>Make key</button>
        </div>
      </form>
    </Dialog>
  );
}

function RevokeDialog({ accessKey, onClose }: { accessKey: AccessKey; onClose: () => void }) {
  const { workspace } = useWorkspace();
  const { harness } = useDraft();
  const toast = useToast();
  const refresh = useRefresh();
  const revoke = useMutation({
    mutationFn: () =>
      call(
        http.DELETE("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/access-keys/{key_id}", {
          params: { path: { workspace_id: workspace.id, harness_id: harness.id, key_id: accessKey.id } },
        }),
      ),
    onSuccess: () => {
      toast(`Revoked ${accessKey.name}`);
      refresh();
      onClose();
    },
  });
  return (
    <ConfirmDialog
      title={`Revoke ${accessKey.name}?`}
      body="Applications that use it are refused from now on. This cannot be undone."
      confirm="Revoke"
      danger
      busy={revoke.isPending}
      error={revoke.error ? errorMessage(revoke.error) : undefined}
      onConfirm={() => revoke.mutate()}
      onClose={onClose}
    />
  );
}
