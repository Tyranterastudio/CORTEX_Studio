import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { call, errorMessage, http, type ReviewWebhook } from "@/api/client";
import { reviewWebhookQuery } from "@/api/queries";
import { CopyButton } from "@/components/CopyButton";
import { ConfirmDialog, Dialog } from "@/components/Dialog";
import { ErrorState, Loading, TimeAgo } from "@/components/feedback";
import { useToast } from "@/components/Toast";
import { useWorkspace } from "@/features/shell/workspace";
import { Field, ServerKeyNote } from "./parts";

type Kind = ReviewWebhook["kind"];

/** Each service's name, where its address comes from, and what one looks like. */
const KINDS: Record<Kind, [string, string, string]> = {
  slack: ["Slack", "In your Slack app, turn on Incoming Webhooks and add one for the channel.", "https://hooks.slack.com/services/…"],
  discord: ["Discord", "In the channel's settings, under Integrations, make a webhook and copy its address.", "https://discord.com/api/webhooks/…"],
  teams: ["Microsoft Teams", "In Workflows, choose “Send webhook alerts to a channel”. Not one that is limited to certain people, because Cortex Studio does not sign in to Teams.", "https://….api.powerplatform.com/…"],
  own: ["A server of your own", "It gets plain JSON, with a signature that shows it came from here.", "https://example.com/reviews"],
};

/** Refreshes what a change to the webhook shows up in. */
function useRefresh() {
  const { workspace } = useWorkspace();
  const client = useQueryClient();
  return () => {
    void client.invalidateQueries({ queryKey: reviewWebhookQuery(workspace.id).queryKey });
    void client.invalidateQueries({ queryKey: ["audit", workspace.id] });
  };
}

export function ReviewWebhookSection() {
  const { workspace } = useWorkspace();
  const [open, setOpen] = useState<"set" | "remove" | null>(null);
  const settings = useQuery(reviewWebhookQuery(workspace.id));
  const close = () => setOpen(null);
  const webhook = settings.data?.webhook;
  return (
    <section>
      <h2>Review notices</h2>
      <p className="hint">
        A run that a policy escalates waits 10 minutes for a reviewer. Cortex Studio can tell them in a chat, or through a server of your own. The message names the harness and the policy, and links to Reviews. The text under review is never sent.
      </p>
      {settings.isPending ? (
        <Loading rows={2} />
      ) : settings.isError ? (
        <ErrorState error={settings.error} onRetry={() => void settings.refetch()} />
      ) : (
        <>
          {!settings.data.can_store && <ServerKeyNote what="an address" />}
          {webhook ? (
            <Stored key={webhook.created_at} webhook={webhook} link={settings.data.link} canStore={settings.data.can_store} onReplace={() => setOpen("set")} onRemove={() => setOpen("remove")} />
          ) : (
            settings.data.can_store && (
              <>
                <p className="hint">Nobody is told outside the Studio.</p>
                <button type="button" className="button" onClick={() => setOpen("set")}>Set up notices</button>
              </>
            )
          )}
        </>
      )}
      {open === "set" && <SetDialog current={webhook?.kind} onClose={close} />}
      {open === "remove" && webhook && <RemoveDialog webhook={webhook} onClose={close} />}
    </section>
  );
}

function Stored({ webhook, link, canStore, onReplace, onRemove }: { webhook: ReviewWebhook; link: string; canStore: boolean; onReplace: () => void; onRemove: () => void }) {
  const { workspace } = useWorkspace();
  const refresh = useRefresh();
  const test = useMutation({
    mutationFn: () => call(http.POST("/v1/workspaces/{workspace_id}/review-webhook/test", { params: { path: { workspace_id: workspace.id } } })),
    onSettled: refresh,
  });
  // The answer to a test is newer than what was loaded, until that is loaded again.
  const last = test.data && (!webhook.last || test.data.at > webhook.last.at) ? test.data : webhook.last;
  return (
    <>
      <ul className="members">
        <li>
          <span>
            <strong>{KINDS[webhook.kind][0]}</strong>
            <span className="hint">{webhook.host}</span>
            {!webhook.readable && <span className="form-error">The server can no longer read this address. Replace it.</span>}
            <span role="status">
              {test.isPending ? (
                <span className="hint">Sending a test…</span>
              ) : last ? (
                <span className={last.ok ? "hint" : "form-error"}>
                  {last.ok ? "The last message was delivered" : "The last message failed"} <TimeAgo iso={last.at} />.{!last.ok && ` ${last.detail}`}
                </span>
              ) : (
                <span className="hint">Nothing sent yet. Send a test to see if it works.</span>
              )}
            </span>
          </span>
          <button type="button" className="button" disabled={test.isPending} onClick={() => test.mutate()}>Send a test</button>
          <button type="button" className="button quiet" disabled={!canStore} aria-label="Replace the address for review notices" onClick={onReplace}>Replace</button>
          <button type="button" className="button quiet" aria-label="Remove the address for review notices" onClick={onRemove}>Remove</button>
        </li>
      </ul>
      {test.error && <p className="form-error" role="alert">{errorMessage(test.error)}</p>}
      <p className="hint">Messages link to <code>{link}</code>. If people cannot open that, whoever runs the server has to set <code>TYR_PUBLIC_URL</code>.</p>
    </>
  );
}

function SetDialog({ current, onClose }: { current: Kind | undefined; onClose: () => void }) {
  const { workspace } = useWorkspace();
  const toast = useToast();
  const refresh = useRefresh();
  const [kind, setKind] = useState<Kind>(current ?? "slack");
  const [url, setUrl] = useState("");
  const store = useMutation({
    mutationFn: () => call(http.PUT("/v1/workspaces/{workspace_id}/review-webhook", { params: { path: { workspace_id: workspace.id } }, body: { kind, url } })),
    onSuccess: ({ signing_secret }) => {
      toast("Stored the address");
      refresh();
      if (!signing_secret) onClose();
    },
  });
  const secret = store.data?.signing_secret;
  if (secret) {
    return (
      <Dialog key="stored" title="Copy the signing key now" sticky onClose={onClose}>
        <p className="dialog-text">This is the only time it is shown. Your server uses it to check that a message came from here. It works with any library for Standard Webhooks. If you lose it, store the address again.</p>
        <Field label="Signing key">
          {(field) => <input {...field} type="text" className="code" readOnly value={secret} onFocus={(e) => e.target.select()} />}
        </Field>
        <div className="dialog-actions">
          <CopyButton text={secret} label="Copy key" />
          <button type="button" className="button primary" onClick={onClose}>I have copied it</button>
        </div>
      </Dialog>
    );
  }
  const [, hint, example] = KINDS[kind];
  return (
    <Dialog title={current ? "Replace the address" : "Set up review notices"} onClose={onClose}>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          store.mutate();
        }}
      >
        <Field label="Where to send them" hint={hint}>
          {(field) => (
            <select {...field} value={kind} onChange={(e) => setKind(e.target.value as Kind)}>
              {Object.entries(KINDS).map(([value, [name]]) => <option key={value} value={value}>{name}</option>)}
            </select>
          )}
        </Field>
        <Field label="Address" hint="Whoever has it can post there, so it is encrypted and not shown again. Only its host is.">
          {(field) => <input {...field} type="password" className="code" autoComplete="off" data-1p-ignore required maxLength={2000} placeholder={example} value={url} onChange={(e) => setUrl(e.target.value)} />}
        </Field>
        {store.error && <p className="form-error" role="alert">{errorMessage(store.error)}</p>}
        <div className="dialog-actions">
          <button type="button" className="button" onClick={onClose}>Cancel</button>
          <button type="submit" className="button primary" disabled={store.isPending}>Store address</button>
        </div>
      </form>
    </Dialog>
  );
}

function RemoveDialog({ webhook, onClose }: { webhook: ReviewWebhook; onClose: () => void }) {
  const { workspace } = useWorkspace();
  const toast = useToast();
  const refresh = useRefresh();
  const remove = useMutation({
    mutationFn: () => call(http.DELETE("/v1/workspaces/{workspace_id}/review-webhook", { params: { path: { workspace_id: workspace.id } } })),
    onSuccess: () => {
      toast("Review notices are off");
      refresh();
      onClose();
    },
  });
  return (
    <ConfirmDialog
      title="Stop sending review notices?"
      body={`Nothing more goes to ${webhook.host}. Reviews still show up in the Studio. This does not remove the webhook at the service it belongs to.`}
      confirm="Remove"
      danger
      busy={remove.isPending}
      error={remove.error ? errorMessage(remove.error) : undefined}
      onConfirm={() => remove.mutate()}
      onClose={onClose}
    />
  );
}
