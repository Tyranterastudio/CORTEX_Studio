import { useMutation } from "@tanstack/react-query";
import { useId, useState, type ReactNode } from "react";
import { call as request, errorMessage, http } from "@/api/client";
import { useWorkspace } from "@/features/shell/workspace";
import { useDraft } from "../builder/draft";
import { duration } from "./RunTimeline";
import type { Call, Question } from "./session";

/** Something a run waits on. Nothing more happens in it until a person answers. */
function Approval({ id, runId, label, alert, title, onDecided, children }: { id: string; runId: string | null; label: string; alert: string; title: ReactNode; onDecided: () => void; children: ReactNode }) {
  const { workspace } = useWorkspace();
  const decide = useMutation({
    mutationFn: (approved: boolean) =>
      request(
        http.POST("/v1/workspaces/{workspace_id}/runs/{run_id}/approvals/{call_id}", {
          params: { path: { workspace_id: workspace.id, run_id: runId ?? "", call_id: id } },
          body: { approved },
        }),
      ),
    onSuccess: onDecided,
  });
  return (
    <section className="tool-call asking" aria-label={label}>
      <p className="visually-hidden" role="alert">{alert}</p>
      <h3>{title}</h3>
      {children}
      {decide.error && <p className="error" role="alert">{errorMessage(decide.error)}</p>}
      <div className="dialog-actions">
        <button type="button" className="button primary" disabled={decide.isPending} onClick={() => decide.mutate(true)}>Approve</button>
        <button type="button" className="button" disabled={decide.isPending} onClick={() => decide.mutate(false)}>Decline</button>
      </div>
    </section>
  );
}

const ABOUT: Record<Question["stage"], string> = {
  input: "this request",
  context: "this added context",
  tool: "this tool call",
  output: "this response",
};

/** Tells apart what several runs ask at the same time. */
const named = (label: string, of: string | undefined) => (of ? `${label}, ${of}` : label);

/** A policy found something and leaves it to a person. */
export function PolicyApproval({ question, runId, of }: { question: Question; runId: string | null; of?: string | undefined }) {
  const [decided, setDecided] = useState(false);
  if (decided) return null;
  if (question.escalated) {
    return (
      <section className="tool-call" aria-label={named(`Review of ${question.policy}`, of)}>
        <p className="visually-hidden" role="alert">This run is waiting for a reviewer.</p>
        <h3>Waiting for a reviewer</h3>
        <p><code>{question.policy}</code> stopped here. {question.detail}</p>
        <p className="hint">Another owner, admin or operator can answer under Reviews. The run stops after 10 minutes without an answer.</p>
      </section>
    );
  }
  return (
    <Approval id={question.approval_id} runId={runId} label={named(`Decide on ${question.policy}`, of)} alert="A policy is waiting for your decision." title={<>Let {ABOUT[question.stage]} through?</>} onDecided={() => setDecided(true)}>
      <p><code>{question.policy}</code> stopped here. {question.detail}</p>
      {question.reason && <p className="judge-reason">The judge’s reason: {question.reason}</p>}
      <pre tabIndex={0} aria-label="What it is about">{question.text}</pre>
      <p className="hint">Declining stops the run. So does 10 minutes without an answer.</p>
    </Approval>
  );
}

/** One call the model asked for. When it needs a person, nothing happens until one answers. */
export function ToolCall({ call, runId, running, of }: { call: Call; runId: string | null; running: boolean; of?: string | undefined }) {
  const [decided, setDecided] = useState(false);
  const input = JSON.stringify(call.arguments, null, 2);

  if (call.needs_approval && call.result === null && running && !decided) {
    return (
      <Approval id={call.call_id} runId={runId} label={named(`Approve ${call.tool}`, of)} alert="The model is waiting for your approval." title={<>Let the model use <code>{call.tool}</code>?</>} onDecided={() => setDecided(true)}>
        <p className="hint">Check what it would send. It is declined after 10 minutes without an answer.</p>
        <pre tabIndex={0} aria-label="Input">{input}</pre>
      </Approval>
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
            {test.data.not_judged.length > 0 && <p className="hint">Not applied here, because a test asks no model to judge: {test.data.not_judged.join(", ")}.</p>}
            {test.data.event.status === "done" && <pre tabIndex={0} aria-label="Tool answer">{test.data.text}</pre>}
          </>
        )}
        {test.error && <p className="error">{errorMessage(test.error)}</p>}
      </div>
    </section>
  );
}
