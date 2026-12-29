import { useId, type ReactNode } from "react";

export function Field({ label, hint, children }: { label: string; hint?: string; children: (props: { id: string; "aria-describedby": string | undefined }) => ReactNode }) {
  const id = useId();
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      {children({ id, "aria-describedby": hint && `${id}-hint` })}
      {hint && <p className="hint" id={`${id}-hint`}>{hint}</p>}
    </div>
  );
}

/** What whoever runs the server has to do before it can encrypt anything. */
export function ServerKeyNote({ what }: { what: string }) {
  return (
    <div className="setup-note">
      <p>This server cannot store {what} yet. Whoever runs it has to give it a key of its own to encrypt with:</p>
      <ol>
        <li>In the <code>backend</code> folder, run <code>uv run python -m tyrantera.core.vault</code>.</li>
        <li>Put the line it prints in <code>backend/.env</code>, and keep a copy somewhere safe.</li>
        <li>Restart the server.</li>
      </ol>
    </div>
  );
}
