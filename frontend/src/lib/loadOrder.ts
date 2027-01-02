// What is on the screen loads first, and the rest of the page when that is done (ADR-043).
import { useIsFetching } from "@tanstack/react-query";
import { type RefObject, createContext, useContext, useEffect, useState } from "react";
import { Printed } from "./printed";

/** Whether the tiles that are not on the screen may load too. */
export const RestMayLoad = createContext(true);

/** Whether an element is on the screen, or within half a screen of it. What is printed is
 * all on it. */
export function useNear(element: RefObject<Element | null>): boolean {
  const printed = useContext(Printed);
  const [near, setNear] = useState(printed);
  useEffect(() => {
    if (printed) return;
    const watcher = new IntersectionObserver((entries) => setNear(entries.at(-1)!.isIntersecting), { rootMargin: "50% 0px" });
    watcher.observe(element.current!);
    return () => watcher.disconnect();
  }, [element, printed]);
  return near;
}

/** Anew for each `turn`, such as another page or another selection. A page that is not
 * seen at all, in a tab behind this one, loads as well. */
export function useRestMayLoad(dashboardId: string, turn: string): boolean {
  const busy =
    useIsFetching({ predicate: ({ queryKey: [kind, id] }) => (kind === "item-data" || kind === "slicer-options") && id === dashboardId }) > 0;
  const [done, setDone] = useState<string | null>(null);
  useEffect(() => {
    if (busy || done === turn) return;
    const timer = setTimeout(() => setDone(turn), 150);
    return () => clearTimeout(timer);
  }, [busy, done, turn]);
  return done === turn;
}
