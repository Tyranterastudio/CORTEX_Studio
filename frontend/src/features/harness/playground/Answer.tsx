import { PolicyApproval, ToolCall } from "./Tools";
import type { Exchange } from "./session";

/** What came back for one message. `of` names the run when several are shown at once. */
export function Answer({ exchange, json, of }: { exchange: Exchange; json: boolean; of?: string }) {
  const { result, running } = exchange;
  const text = result?.output ?? exchange.provisional;
  const warnings = result?.run.steps.filter((s) => s.type === "warning" || (s.type === "policy" && s.decision === "warned")) ?? [];
  const problem = problemOf(exchange);
  return (
    <>
      {exchange.thinking && (
        <details className="thinking" open={running && !text}>
          <summary>Thinking</summary>
          <p>{exchange.thinking}</p>
        </details>
      )}
      {exchange.calls.map((call) => (
        <ToolCall key={call.call_id} call={call} runId={exchange.runId} running={running} of={of} />
      ))}
      {exchange.question && running && <PolicyApproval key={exchange.question.approval_id} question={exchange.question} runId={exchange.runId} of={of} />}
      {text && (json ? <pre tabIndex={0} aria-label={of ? `Response, ${of}` : "Response"}>{pretty(text)}</pre> : <p className="answer-text">{text}</p>)}
      {warnings.map((s, index) => (
        <p key={index} className="warning">{s.type === "policy" ? <>Warning from <code>{s.policy}</code>:</> : "Near a limit:"} {s.detail}</p>
      ))}
      {problem && (
        <div className="refusal">
          <p className="error">{problem}</p>
          {result?.failure_message && <p>Your user would see: “{result.failure_message}”</p>}
        </div>
      )}
    </>
  );
}

/** Where a run is, or how it ended. */
export function Verdict({ exchange, json }: { exchange: Exchange; json: boolean }) {
  const kind = exchange.result?.output != null ? " ok" : problemOf(exchange) ? " bad" : "";
  return <span className={`verdict${kind}`}>{exchange.running ? progressOf(exchange) : outcomeOf(exchange, json)}</span>;
}

const problemOf = ({ interrupted, result }: Exchange) => interrupted ?? result?.run.error_message;

function progressOf(exchange: Exchange): string {
  const last = exchange.steps.at(-1);
  if (last?.type === "stage" && last.state === "waiting_for_approval") return exchange.question?.escalated ? "Waiting for a reviewer" : "Waiting for you";
  if (exchange.provisional) return "Not accepted yet";
  return exchange.calls.some((c) => c.result === null) ? "Using a tool" : "Waiting for the model";
}

export function outcomeOf({ result, provisional }: Exchange, json: boolean): string {
  if (result?.output != null) return json ? "Accepted, matches the schema" : "Accepted";
  return provisional ? "Not accepted" : "No response";
}

function pretty(text: string): string {
  try {
    return JSON.stringify(JSON.parse(text), null, 2);
  } catch {
    return text;
  }
}
