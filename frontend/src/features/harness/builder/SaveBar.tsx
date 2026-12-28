import { useEffect, useEffectEvent, useState } from "react";
import type { Module } from "@/api/client";
import { ConfirmDialog } from "@/components/Dialog";
import { moduleInfo } from "../lib/modules";

interface Props {
  modules: Module[];
  nextRevision: number;
  /** The newer revision someone else saved while this draft was open. */
  conflict: number | null;
  blockedBy: string | null;
  error: string | null;
  saving: boolean;
  onSave: (message: string) => void;
  onDiscard: () => void;
  onRebase: () => void;
}

const list = new Intl.ListFormat("en", { type: "conjunction" });

export function SaveBar(props: Props) {
  const [message, setMessage] = useState("");
  const [confirming, setConfirming] = useState(false);
  const blocked = props.saving || props.blockedBy !== null || props.conflict !== null;
  const save = () => {
    if (!blocked) props.onSave(message);
  };

  const onKey = useEffectEvent((event: KeyboardEvent) => {
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "s") {
      event.preventDefault();
      save();
    }
  });
  useEffect(() => {
    const listener = (event: KeyboardEvent) => onKey(event);
    window.addEventListener("keydown", listener);
    return () => window.removeEventListener("keydown", listener);
  }, []);

  // The bar comes up as someone types, and on a small screen it can land on the field they are in.
  useEffect(() => {
    const field = document.activeElement;
    if (field?.matches("input, select, textarea")) field.scrollIntoView({ block: "nearest" });
  }, []);

  if (props.conflict !== null) {
    return (
      <section className="save-bar conflict" aria-label="Unsaved changes" role="alert">
        <p>
          <strong>Revision {props.conflict} was saved while you were editing.</strong> Keeping yours
          puts it on top and replaces those changes. Both stay in the history.
        </p>
        <button type="button" className="button on-dark" onClick={props.onDiscard}>
          Load revision {props.conflict}
        </button>
        <button type="button" className="button signal" onClick={props.onRebase}>
          Keep mine
        </button>
      </section>
    );
  }

  const changed = props.modules.map((id) => moduleInfo(id).label);
  return (
    <section className="save-bar" aria-label="Unsaved changes">
      <p>
        <strong>Unsaved changes</strong>
        {changed.length > 0 && ` in ${list.format(changed)}`}
        {(props.blockedBy ?? props.error) && (
          <span className="save-problem" role="alert">
            {props.blockedBy ?? props.error}
          </span>
        )}
      </p>
      <input
        aria-label="Describe this change (optional)"
        placeholder="Describe this change (optional)"
        maxLength={200}
        value={message}
        onChange={(e) => setMessage(e.target.value)}
        onKeyDown={(e) => e.key === "Enter" && save()}
      />
      <button type="button" className="button on-dark" onClick={() => setConfirming(true)}>
        Discard
      </button>
      <button type="button" className="button signal" disabled={blocked} onClick={save} title="Ctrl or ⌘ + S">
        {props.saving ? "Saving…" : `Save revision ${props.nextRevision}`}
      </button>
      {confirming && (
        <ConfirmDialog
          title="Discard your changes?"
          body={`The harness goes back to revision ${props.nextRevision - 1}.`}
          confirm="Discard changes"
          danger
          onConfirm={() => {
            setConfirming(false);
            props.onDiscard();
          }}
          onClose={() => setConfirming(false)}
        />
      )}
    </section>
  );
}
