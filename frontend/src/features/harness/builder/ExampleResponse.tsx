import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Check, X } from "lucide-react";
import { useId, useMemo, useState } from "react";
import { call, errorMessage, http } from "@/api/client";
import { useDebounced } from "../lib/useDebounced";
import { useDraft } from "./draft";

/** Checks a response someone pastes, on the server, the way a run would. */
export function ExampleResponse() {
  const id = useId();
  const { config } = useDraft();
  const [text, setText] = useState("");
  const request = useDebounced(useMemo(() => ({ config, text }), [config, text]), 250);
  const filled = text.trim() !== "";
  const checked = useQuery({
    queryKey: ["output-check", request],
    queryFn: () => call(http.POST("/v1/harness-config/output", { body: request })),
    enabled: filled && request.text.trim() !== "",
    placeholderData: keepPreviousData,
    retry: false,
    // An example may be a real response, so results are not kept once this closes.
    gcTime: 0,
  });
  const problems = checked.data?.problems;
  return (
    <div className="field example-response">
      <label htmlFor={id}>Try an example response</label>
      <textarea id={id} className="code" rows={4} spellCheck={false} maxLength={100_000} aria-describedby={`${id}-hint ${id}-result`} value={text} onChange={(e) => setText(e.target.value)} />
      <p className="hint" id={`${id}-hint`}>Checked against the schema as it is now. It is not saved.</p>
      <div id={`${id}-result`} role="status">
        {filled && checked.error && <p className="error">{errorMessage(checked.error)}</p>}
        {filled && !checked.error && problems?.length === 0 && <p className="verdict ok"><Check size={15} aria-hidden /> A run would accept this</p>}
        {filled && !checked.error && problems && problems.length > 0 && (
          <>
            <p className="verdict bad"><X size={15} aria-hidden /> A run would refuse this</p>
            <ul>{problems.map((p) => <li key={p}><code>{p}</code></li>)}</ul>
          </>
        )}
      </div>
    </div>
  );
}
