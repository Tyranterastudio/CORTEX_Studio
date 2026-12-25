import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { call, errorMessage, http, type AssembledContext, type HarnessConfig } from "@/api/client";
import { Dialog } from "@/components/Dialog";
import { plural } from "../lib/modules";
import { splitItems } from "../lib/testValues";
import { useDebounced } from "../lib/useDebounced";
import { useDraft } from "./draft";
import { ValueField } from "./PreviewDialog";

type Kind = HarnessConfig["context"]["sources"][number]["kind"];
type Source = AssembledContext["sources"][number];

const STATUS: Record<Source["status"], string> = {
  included: "Included",
  trimmed: "Cut to fit",
  dropped: "Dropped",
  refused: "Does not fit, so the run is refused",
  empty: "Nothing given",
};

interface Props {
  labels: Record<Kind, string>;
  inputs: Partial<Record<Kind, string>>;
  onInputs: (inputs: Partial<Record<Kind, string>>) => void;
  onClose: () => void;
}

/** Shows what the server would keep of some test content, which is not stored anywhere. */
export function ContextPreviewDialog({ labels, inputs, onInputs, onClose }: Props) {
  const { config } = useDraft();
  const kinds = [...new Set(config.context.sources.filter((s) => s.enabled).map((s) => s.kind))];
  const contents = useMemo(
    () => Object.fromEntries(Object.entries(inputs).map(([kind, text]) => [kind, kind === "user_input" ? [text].filter(Boolean) : splitItems(text)])),
    [inputs],
  );
  const request = useDebounced(useMemo(() => ({ config, contents }), [config, contents]), 250);
  const preview = useQuery({
    queryKey: ["context-preview", request],
    queryFn: () => call(http.POST("/v1/harness-config/context", { body: request })),
    placeholderData: keepPreviousData,
    // Test content may be personal data, so results are not kept once the dialog closes.
    gcTime: 0,
  });
  return (
    <Dialog wide title="Context preview" onClose={onClose}>
      <div className="preview">
        <section aria-label="Test content">
          <h3>Test content</h3>
          <p className="hint">Used for this preview only. It is not saved.</p>
          {kinds.map((kind) => (
            <ValueField
              key={kind}
              label={labels[kind]}
              hint={kind === "user_input" ? undefined : "Oldest first, with a blank line between items."}
              value={inputs[kind] ?? ""}
              onChange={(text) => onInputs({ ...inputs, [kind]: text })}
            />
          ))}
        </section>
        <section aria-label="Assembled context" aria-busy={preview.isFetching}>
          {preview.error ? (
            <p className="form-error" role="alert">{errorMessage(preview.error)}</p>
          ) : (
            preview.data && <Assembled context={preview.data} given={request.contents} labels={labels} />
          )}
        </section>
      </div>
    </Dialog>
  );
}

function Assembled({ context, given, labels }: { context: AssembledContext; given: Record<string, string[]>; labels: Record<Kind, string> }) {
  return (
    <>
      {context.sources.map((source, index) => (
        <div key={index} className="rendered">
          <h3>{labels[source.kind]}</h3>
          <p className={source.status === "refused" ? "field-issues error" : "hint"}>
            {STATUS[source.status]}
            {source.status !== "empty" && `, about ${source.kept_tokens.toLocaleString("en")} of ${plural(source.given_tokens, "token")}`}
          </p>
          {source.kept.length > 0 && (
            <ol className="context-items">
              {source.kept.map((kept, i) => {
                // The previous answer stays on screen while a new one loads, so an item can be gone.
                const removed = (given[source.kind]?.[i] ?? "").slice(kept?.length ?? 0);
                return <li key={i}>{kept}{removed && <del>{removed}</del>}</li>;
              })}
            </ol>
          )}
        </div>
      ))}
      <p className="hint">
        About {context.kept_tokens.toLocaleString("en")} of the {plural(context.available_tokens, "token")} left after instructions, tools and output schema. Estimated from text length. No model was called.
      </p>
    </>
  );
}
