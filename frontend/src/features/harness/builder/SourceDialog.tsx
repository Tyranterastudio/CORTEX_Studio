import { useMutation } from "@tanstack/react-query";
import { Copy } from "lucide-react";
import { useState } from "react";
import { call, errorMessage, http, type HarnessConfig, type Module } from "@/api/client";
import { CodeEditor } from "@/components/CodeEditor";
import { Dialog } from "@/components/Dialog";
import { useToast } from "@/components/Toast";
import { structuralIssues } from "../lib/issues";
import { moduleInfo } from "../lib/modules";
import { useDraft } from "./draft";

/** Edits one module as JSON. The server checks it and fills defaults before it reaches the draft. */
export function SourceDialog({ module, onClose }: { module: Module; onClose: () => void }) {
  const { config, setModule, canEdit } = useDraft();
  const toast = useToast();
  const [text, setText] = useState(() => JSON.stringify(config[module], null, 2));
  const apply = useMutation({
    mutationFn: async () => {
      let value: unknown;
      try {
        value = JSON.parse(text);
      } catch (error) {
        throw new Error(`Not valid JSON: ${errorMessage(error)}`, { cause: error });
      }
      const body = { ...config, [module]: value } as HarnessConfig;
      return call(http.POST("/v1/harness-config/validate", { body }));
    },
    onSuccess: (checked) => {
      setModule(module, checked.config[module]);
      onClose();
    },
  });
  const findings = structuralIssues(apply.error);

  return (
    <Dialog title={`${moduleInfo(module).label} as JSON`} onClose={onClose}>
      <CodeEditor label="Module JSON" language="json" value={text} onChange={setText} readOnly={!canEdit} invalid={apply.isError} minLines={16} />
      {apply.error && (
        <div className="form-error" role="alert">
          {findings.length ? (
            <ul>
              {findings.map((f) => (
                <li key={f.path + f.message}>
                  <code>{f.path}</code> {f.message}
                </li>
              ))}
            </ul>
          ) : (
            errorMessage(apply.error)
          )}
        </div>
      )}
      <div className="dialog-actions">
        <button
          type="button"
          className="button quiet"
          onClick={() => void navigator.clipboard.writeText(text).then(() => toast("Copied"))}
        >
          <Copy size={15} aria-hidden /> Copy
        </button>
        <button type="button" className="button" onClick={onClose}>
          {canEdit ? "Cancel" : "Close"}
        </button>
        {canEdit && (
          <button type="button" className="button primary" disabled={apply.isPending} onClick={() => apply.mutate()}>
            Apply to draft
          </button>
        )}
      </div>
    </Dialog>
  );
}
