import { X } from "lucide-react";
import { useId, useLayoutEffect, useRef, type ReactNode } from "react";

/** A modal on the native dialog element, which handles focus trapping, Escape and inertness. */
export function Dialog({ title, wide, sticky, onClose, children }: { title: string; wide?: boolean; /** A click beside it does not close it. */ sticky?: boolean; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  // Closing gives focus back to what had it, which only works while the dialog is still on the page.
  // A layout effect cleans up before the dialog is removed. A passive one would be too late.
  useLayoutEffect(() => {
    const dialog = ref.current;
    dialog?.showModal();
    // Without this the close button comes first, even in a form.
    dialog?.querySelector<HTMLElement>("form :is(input, select, textarea)")?.focus();
    return () => dialog?.close();
  }, []);
  return (
    <dialog
      ref={ref}
      className={wide ? "dialog wide" : "dialog"}
      aria-labelledby={titleId}
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
      onClick={(event) => {
        if (event.target === ref.current && !sticky) onClose();
      }}
    >
      <div className="dialog-body">
        <header className="dialog-head">
          <h2 id={titleId}>{title}</h2>
          <button type="button" className="icon-button" onClick={onClose} aria-label="Close">
            <X size={18} />
          </button>
        </header>
        {children}
      </div>
    </dialog>
  );
}

export function ConfirmDialog(props: {
  title: string;
  body: ReactNode;
  confirm: string;
  busy?: boolean;
  error?: string | undefined;
  danger?: boolean;
  onConfirm: () => void;
  onClose: () => void;
}) {
  return (
    <Dialog title={props.title} onClose={props.onClose}>
      <div className="dialog-text">{props.body}</div>
      {props.error && <p className="form-error" role="alert">{props.error}</p>}
      <div className="dialog-actions">
        <button type="button" className="button" onClick={props.onClose}>
          Cancel
        </button>
        <button
          type="button"
          className={props.danger ? "button danger" : "button primary"}
          disabled={props.busy}
          onClick={props.onConfirm}
        >
          {props.confirm}
        </button>
      </div>
    </Dialog>
  );
}
