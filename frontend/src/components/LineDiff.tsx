import { useMemo } from "react";
import { diffLines } from "./diffLines";

/** Two texts as one, with the lines that were added and removed. */
export function LineDiff({ before, after }: { before: string; after: string }) {
  const lines = useMemo(() => diffLines(before, after), [before, after]);
  return (
    <pre className="line-diff">
      {lines.map((line, i) => (
        <span key={i} className={line.kind}>
          <span className="visually-hidden">{line.kind === "same" ? "" : `${line.kind}: `}</span>
          {line.text || " "}
          {"\n"}
        </span>
      ))}
    </pre>
  );
}
