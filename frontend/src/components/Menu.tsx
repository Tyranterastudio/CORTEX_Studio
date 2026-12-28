import { useEffect, useRef, type MouseEvent, type ReactNode } from "react";

/** A button that opens a short list of links and actions. Escape, a click elsewhere or tabbing away closes it. */
export function Menu({ className, start, label, summary, children }: { className?: string; /** Lines up with the left edge. */ start?: boolean; label?: string; summary: ReactNode; children: ReactNode }) {
  const ref = useRef<HTMLDetailsElement>(null);
  const close = () => ref.current?.removeAttribute("open");
  const closeToButton = () => {
    close();
    ref.current?.querySelector("summary")?.focus();
  };

  useEffect(() => {
    const onPointer = (event: PointerEvent) => {
      if (!ref.current?.contains(event.target as Node)) close();
    };
    document.addEventListener("pointerdown", onPointer);
    return () => document.removeEventListener("pointerdown", onPointer);
  }, []);

  const onClick = (event: MouseEvent) => {
    const chosen = (event.target as Element).closest("a, button");
    // A dialog that an action opens gives focus back to what had it, which has to be something still shown.
    if (chosen?.matches("button")) closeToButton();
    else if (chosen) close();
  };
  return (
    <details
      ref={ref}
      className={className ? `menu ${className}` : "menu"}
      onKeyDown={(event) => {
        if (event.key === "Escape" && ref.current?.open) closeToButton();
      }}
      onBlur={(event) => {
        if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget)) close();
      }}
    >
      <summary className={label ? "icon-button" : undefined} aria-label={label}>{summary}</summary>
      <div className={start ? "menu-items start" : "menu-items"} onClick={onClick}>{children}</div>
    </details>
  );
}
