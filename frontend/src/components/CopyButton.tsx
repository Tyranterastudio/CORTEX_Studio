import { Copy } from "lucide-react";
import { useEffect, useState } from "react";

/** Copies text and says so beside the button, since a toast is out of reach behind an open dialog. */
export function CopyButton({ text, label, quiet }: { text: string; label: string; quiet?: boolean }) {
  const [outcome, setOutcome] = useState("");
  useEffect(() => {
    if (!outcome) return;
    const timer = setTimeout(() => setOutcome(""), 4_000);
    return () => clearTimeout(timer);
  }, [outcome]);
  const copy = async () => {
    setOutcome("");
    try {
      await navigator.clipboard.writeText(text);
      setOutcome("Copied");
    } catch {
      setOutcome("Your browser did not allow copying");
    }
  };
  return (
    <span className="copy">
      <button type="button" className={quiet ? "button quiet" : "button"} onClick={() => void copy()}>
        <Copy size={15} aria-hidden /> {label}
      </button>
      <span className="hint" role="status">{outcome}</span>
    </span>
  );
}
