import { useMutation } from "@tanstack/react-query";
import { useId, useState } from "react";
import { call as request, errorMessage, http } from "@/api/client";
import { useWorkspace } from "@/features/shell/workspace";
import { useDraft } from "../builder/draft";
import { duration } from "./RunTimeline";
import type { Call } from "./session";

/** One call the model asked for. When it needs a person, nothing happens until one answers. */
export function ToolCall({ call, runId, running }: { call: Call; runId: string | null; running: boolean }) {
  const { workspace } = useWorkspace();
  const decide = useMutation({
    mutationFn: (approved: boolean) =>
      request(
        http.POST("/v1/workspaces/{workspace_id}/runs/{run_id}/approvals/{call_id}", {
          params: { path: { workspace_id: workspace.id, run_id: runId ?? "", call_id: call.call_id } },
          body: { approved },
        }),
      ),
  });
  const input = JSON.stringify(call.arguments, null, 2);

  if (call.needs_approval && call.result === null && running && !decide.isSuccess) {
    return (
      <section className="tool-call asking" aria-label={`Approve ${call.tool}`}>
        <p className="visually-hidden" role="alert">The model is waiting for your approval.</p>
        <h3>Let the model use <code>{call.tool}</code>?</h3>
        <p className="hint">Check what it would send. It is declined after 10 minutes without an answer.</p>
        <pre tabIndex={0} aria-label="Input">{input}</pre>
        {decide.error && <p className="error" role="alert">{errorMessage(decide.error)}</p>}
        <div className="dialog-actions">
          <button type="button" className="button primary" disabled={decide.isPending} onClick={() => decide.mutate(true)}>Approve</button>
          <button type="button" className="button" disabled={decide.isPending} onClick={() => decide.mutate(false)}>Decline</button>
        </div>
      </section>
    );
  }
  return (
    <details className="tool-call">
      <summary>{call.result !== null ? "Used" : running ? "Using" : "Did not finish"} <code>{call.tool}</code></summary>
      <pre tabIndex={0} aria-label="Input">{input}</pre>
      {call.result !== null && <pre tabIndex={0} aria-label="What the model was told">{call.result}</pre>}
    </details>
  );
}

const EFFECT = {
  read: null,
  write: "This makes a real call that changes data.",
  consequential: "This makes a real call that cannot be undone.",
};

/** Calls one saved tool without a model. */
export function ToolTest() {
  const id = useId();
  const { workspace } = useWorkspace();
  const { harness } = useDraft();
  const tools = harness.config.tools.items.filter((t) => t.enabled);
  const [name, setName] = useState(tools[0]?.name ?? "");
  const [text, setText] = useState("{}");
  const [problem, setProblem] = useState<string | null>(null);
  const test = useMutation({
    mutationFn: (input: Record<string, never>) =>
      request(
        http.POST("/v1/workspaces/{workspace_id}/harnesses/{harness_id}/tools/{name}/test", {
          params: { path: { workspace_id: workspace.id, harness_id: harness.id, name } },
          body: { arguments: input },
        }),
      ),
  });
  const effect = EFFECT[tools.find((t) => t.name === name)?.effect ?? "read"];

  const run = () => {
    test.reset();
    try {
      const input: unknown = JSON.parse(text);
      if (typeof input !== "object" || input === null || Array.isArray(input)) throw new Error();
      setProblem(null);
      test.mutate(input as Record<string, never>);
    } catch {
      setProblem("The input has to be a JSON object.");
    }
  };

  return (
    <section className="tool-test">
      <h2>Test a tool</h2>
      <div className="field">
        <label htmlFor={`${id}-tool`}>Tool</label>
        <select id={`${id}-tool`} value={name} onChange={(e) => { setName(e.target.value); test.reset(); }}>
          {tools.map((t) => <option key={t.name}>{t.name}</option>)}
        </select>
      </div>
      <div className="field">
        <label htmlFor={`${id}-input`}>Input, as JSON</label>
        <textarea id={`${id}-input`} className="code" rows={3} spellCheck={false} value={text} aria-invalid={problem ? true : undefined} aria-describedby={`${id}-note`} onChange={(e) => setText(e.target.value)} />
        <p id={`${id}-note`} className={problem ? "field-issues error" : "hint"}>{problem ?? effect ?? "This makes a real call."}</p>
      </div>
      <button type="button" className="button" disabled={test.isPending} onClick={run}>{test.isPending ? "Calling…" : "Call it"}</button>
      <div role="status">
        {test.data && (
          <>
            <p className={`verdict ${test.data.event.status === "done" ? "ok" : "bad"}`}>
              {test.data.event.detail} {test.data.event.status === "done" && duration(test.data.event.duration_ms)}
            </p>
            {test.data.event.status === "done" && <pre tabIndex={0} aria-label="Tool answer">{test.data.text}</pre>}
          </>
        )}
        {test.error && <p className="error">{errorMessage(test.error)}</p>}
      </div>
    </section>
  );
}
