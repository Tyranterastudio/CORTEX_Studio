import { useEffect, useRef } from "react";

/** Keeps focus on the page when what had it goes away, and announces each new page by its title. */
export function PageGuide() {
  const status = useRef<HTMLParagraphElement>(null);

  useEffect(() => {
    let last: Element | null = null;
    let above: Element[] = [];
    let path = window.location.pathname;

    const onFocus = (event: FocusEvent) => {
      last = event.target as Element;
      above = [];
      for (let e = last.parentElement; e; e = e.parentElement) above.push(e);
    };
    const onBlur = (event: FocusEvent) => {
      // Removing an element also blurs it, just before it goes. Only a moment later is it clear that someone left it.
      queueMicrotask(() => {
        if (event.target === last && last?.isConnected && !last.matches(":disabled")) last = null;
      });
    };
    const keepFocus = () => {
      if (!last || last.isConnected) return;
      if (document.activeElement !== document.body) {
        last = null;
        return;
      }
      const main = document.getElementById("main");
      const near = above.find((e) => e.isConnected && e.checkVisibility());
      const target = near && main?.contains(near) ? near : main;
      // The next page is still loading, so this waits for it.
      if (!target) return;
      last = null;
      target.setAttribute("tabindex", "-1");
      target.addEventListener("blur", () => target.removeAttribute("tabindex"), { once: true });
      (target as HTMLElement).focus({ preventScroll: true });
    };
    const announce = () => {
      if (window.location.pathname === path || document.title === "Cortex Studio") return;
      path = window.location.pathname;
      if (status.current) status.current.textContent = document.title;
    };

    const body = new MutationObserver(keepFocus);
    const head = new MutationObserver(announce);
    document.addEventListener("focusin", onFocus);
    document.addEventListener("focusout", onBlur);
    body.observe(document.body, { childList: true, subtree: true });
    head.observe(document.head, { childList: true, characterData: true, subtree: true });
    return () => {
      document.removeEventListener("focusin", onFocus);
      document.removeEventListener("focusout", onBlur);
      body.disconnect();
      head.disconnect();
    };
  }, []);

  return <p ref={status} className="visually-hidden" role="status" />;
}
