import { useLayoutEffect, type RefObject } from "react";
import { useLocation } from "react-router";

/** On a small screen a row of links scrolls sideways. This keeps the current one in sight. */
export function useCurrentInView(ref: RefObject<HTMLElement | null>) {
  const { pathname } = useLocation();
  useLayoutEffect(() => {
    const row = ref.current;
    const link = row?.querySelector("[aria-current]");
    if (!row || !link) return;
    const [outer, inner] = [row.getBoundingClientRect(), link.getBoundingClientRect()];
    if (inner.left < outer.left || inner.right > outer.right) row.scrollLeft += inner.left - outer.left - (outer.width - inner.width) / 2;
  }, [ref, pathname]);
}
