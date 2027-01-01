// Which visual froze the page (ADR-042). Chrome and Edge run each imported visual in a
// process of its own. Firefox and Safari run it with the page: an endless loop in one then
// stops everything, and nothing in the page can end it. It can only be kept from happening
// at each visit. So a tile leaves a note in this browser while its visual is drawing, with the
// time the page was last seen running. A note that got old is of a visual that froze its
// page, and such a visual is not drawn again until somebody asks for it.
const PREFIX = "opsis-drawing:";
/** In milliseconds: as long as a drawing may take (session.ts). */
const FROZEN = 5_000;
const EVERY = 1_000;

/** Nothing is remembered in a browser that does not let pages keep anything. */
function stored<T>(ask: (storage: Storage) => T, without: T): T {
  try {
    return ask(localStorage);
  } catch {
    return without;
  }
}

const notesOf = (frame: string, storage: Storage): string[] =>
  Array.from({ length: storage.length }, (_, index) => storage.key(index)!).filter((key) => key.startsWith(`${PREFIX}${frame}#`));

/** Whether this version of the visual froze a page before. `frame` is its address. */
export const frozeBefore = (frame: string): boolean =>
  stored((storage) => notesOf(frame, storage).some((key) => Date.now() - Number(storage.getItem(key)) >= FROZEN), false);

export const forget = (frame: string): void => stored((storage) => notesOf(frame, storage).forEach((key) => storage.removeItem(key)), undefined);

/** The note of one tile: says when its visual begins to draw, and when it no longer does. */
export function noteOf(frame: string): (drawing: boolean) => void {
  const key = `${PREFIX}${frame}#${Math.random().toString(36).slice(2)}`;
  let seen: number | null = null; // running, while it was drawing
  let froze = false;
  let timer: ReturnType<typeof setInterval> | undefined;
  const look = () => {
    const now = Date.now();
    // The page runs again: the browser has stopped the visual, or it did end after all.
    if (seen !== null && now - seen >= FROZEN) froze = true;
    seen = now;
    if (!froze) stored((storage) => storage.setItem(key, String(now)), undefined);
  };
  return (drawing) => {
    clearInterval(timer);
    if (drawing) {
      look();
      timer = setInterval(look, EVERY);
    } else if (seen !== null) {
      look();
      seen = null;
      if (!froze) stored((storage) => storage.removeItem(key), undefined);
    }
  };
}
