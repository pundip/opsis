// The kinds of screen the app tells apart (ADR-043). A dashboard is one column on a phone,
// on its side too; tablets keep the grid and the editor. index.css has the same queries as
// the variants phone:, compact: and touch:, so a change belongs in both.
import { useSyncExternalStore } from "react";

const SMALL = "(height < 500px) and (pointer: coarse)";
const PHONE = `(width < 768px), (${SMALL})`;
/** No room for the menu beside the page: phones, and tablets held upright. */
const COMPACT = `(width < 1024px), (${SMALL})`;
/** A finger, which is less exact than a mouse and cannot hover. */
const TOUCH = "(pointer: coarse)";

function useMedia(query: string): boolean {
  return useSyncExternalStore(
    (changed) => {
      const list = window.matchMedia(query);
      list.addEventListener("change", changed);
      return () => list.removeEventListener("change", changed);
    },
    () => window.matchMedia(query).matches,
  );
}

export const usePhone = (): boolean => useMedia(PHONE);
export const useCompact = (): boolean => useMedia(COMPACT);
export const useTouch = (): boolean => useMedia(TOUCH);
