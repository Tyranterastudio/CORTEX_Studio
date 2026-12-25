import { Eye } from "lucide-react";
import { useState } from "react";
import type { HarnessConfig } from "@/api/client";
import { useDraft } from "../draft";
import { BudgetPanel } from "../BudgetPanel";
import { ContextPreviewDialog } from "../ContextPreviewDialog";
import { CheckField, NumberField, PathIssues, SelectField } from "../fields";
import { ListItem, moveItem, replaceAt, useModule } from "./list";

type Source = HarnessConfig["context"]["sources"][number];

const KINDS: Record<Source["kind"], string> = {
  user_input: "User input",
  conversation_history: "Conversation history",
  variables: "Variables",
  retrieved_documents: "Retrieved documents",
  tool_results: "Tool results",
  session_memory: "Session memory",
};

export function ContextEditor() {
  const { value, patch } = useModule("context");
  const { canEdit, budget } = useDraft();
  const { sources } = value;
  const [previewing, setPreviewing] = useState(false);
  // Kept here so test content survives closing the preview. It is never saved.
  const [testContent, setTestContent] = useState<Partial<Record<Source["kind"], string>>>({});
  const missing = (Object.keys(KINDS) as Source["kind"][]).filter((kind) => !sources.some((s) => s.kind === kind));
  return (
    <>
    <button type="button" className="button preview-button" onClick={() => setPreviewing(true)}>
      <Eye size={16} aria-hidden /> Preview context
    </button>
    {previewing && <ContextPreviewDialog labels={KINDS} inputs={testContent} onInputs={setTestContent} onClose={() => setPreviewing(false)} />}
    <BudgetPanel budget={budget} />
    <section className="block">
      <h3>Sources, in the order they are assembled</h3>
      <PathIssues path="context.sources" />
      <ol className="items">
        {sources.map((source, index) => {
          const path = `context.sources[${index}]`;
          const change = (changes: Partial<Source>) => patch({ sources: replaceAt(sources, index, changes) });
          return (
            <ListItem
              key={index}
              title={KINDS[source.kind]}
              path={path}
              index={index}
              count={sources.length}
              onMove={(to) => patch({ sources: moveItem(sources, index, to) })}
              onRemove={() => patch({ sources: sources.filter((_, i) => i !== index) })}
            >
              <div className="grid">
                <NumberField path={`${path}.priority`} label="Priority" hint="1 is cut first, 100 last." min={1} max={100} value={source.priority} onChange={(priority) => change({ priority })} />
                <NumberField path={`${path}.max_tokens`} label="Token cap" unit="tokens" placeholder="No cap" optional min={1} value={source.max_tokens} onChange={(max_tokens) => change({ max_tokens })} />
                <SelectField
                  path={`${path}.truncation`}
                  label="When it does not fit"
                  value={source.truncation}
                  options={[["drop_oldest", "Drop the oldest"], ["drop_newest", "Drop the newest"], ["truncate_end", "Cut the end off"], ["reject", "Refuse the run"]]}
                  onChange={(truncation) => change({ truncation })}
                />
              </div>
              <CheckField path={`${path}.enabled`} label="Include this source" value={source.enabled} onChange={(enabled) => change({ enabled })} />
            </ListItem>
          );
        })}
      </ol>
      {canEdit && missing.length > 0 && (
        <div className="chips">
          <span>Add</span>
          {missing.map((kind) => (
            <button
              key={kind}
              type="button"
              className="button"
              onClick={() => patch({ sources: [...sources, { kind, enabled: true, priority: 50, max_tokens: null, truncation: "drop_oldest" }] })}
            >
              {KINDS[kind]}
            </button>
          ))}
        </div>
      )}
    </section>
    </>
  );
}
