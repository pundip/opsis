// A dashboard as a PDF or a PNG (ADR-044): it is drawn once, all of it, and only to be
// looked at. So nothing waits until it is scrolled to, nothing moves, and what a reader
// would scroll to or point at has to be there in full.
import { createContext, type RefObject, useContext, useLayoutEffect, useRef, useState } from "react";

export const Printed = createContext(false);

/** For a box with one element in it: where nobody can scroll, that is written smaller until
 * it fits, at most to half its size. And whether there is more of it even so. */
export function useWhole(): [RefObject<HTMLDivElement | null>, boolean] {
  const printed = useContext(Printed);
  const box = useRef<HTMLDivElement>(null);
  const [more, setMore] = useState(false);
  useLayoutEffect(() => {
    if (!printed) return;
    const around = box.current!;
    const inside = around.firstElementChild as HTMLElement;
    const fit = () => {
      for (let size = 100; size >= 50; size -= 5) {
        inside.style.zoom = String(size / 100);
        if (around.scrollHeight <= around.clientHeight + 1) return;
      }
      setMore(true);
    };
    const observer = new ResizeObserver(fit);
    observer.observe(around);
    return () => observer.disconnect();
  }, [printed]);
  return [box, more];
}
