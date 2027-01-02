// A table in a PDF or a picture, where nobody can scroll (ADR-044). It is drawn smaller until
// its columns fit, at most to half its size. Then it has the columns and the rows that there is
// room for, and says how many those are. `fitted` is tested in fit.test.ts.
import { type RefObject, useContext, useLayoutEffect, useRef, useState } from "react";
import { Printed } from "../../lib/printed";

/** Where each column and each row ends in full size, in pixels from the left and the top. */
export interface Ends {
  columns: number[];
  rows: number[];
}

export interface Fit {
  zoom: number;
  columns: number;
  rows: number;
}

const SMALLEST = 0.5;
/** For its rows it is drawn a little smaller, and only if all of them fit then. */
const FOR_ROWS = 0.7;

export function fitted({ columns, rows }: Ends, room: { width: number; height: number }): Fit {
  const forRows = room.height / rows.at(-1)!;
  const zoom = Math.max(SMALLEST, Math.min(1, room.width / columns.at(-1)!, forRows >= FOR_ROWS ? forRows : 1));
  const within = (ends: number[], most: number) => Math.max(1, ends.filter((end) => end * zoom <= most + 1).length);
  return { zoom, columns: within(columns, room.width), rows: within(rows, room.height) };
}

/** For the box around a table, and undefined where it can be scrolled. */
export function useFit(): [RefObject<HTMLDivElement | null>, Fit | undefined] {
  const printed = useContext(Printed);
  const box = useRef<HTMLDivElement>(null);
  const [fit, setFit] = useState<Fit>();
  useLayoutEffect(() => {
    if (!printed) return;
    const table = box.current!.querySelector("table")!;
    table.style.width = "max-content"; // and not as wide as its box
    const { left, top } = table.getBoundingClientRect();
    const ends: Ends = {
      columns: [...table.tHead!.rows[0]!.cells].map((cell) => cell.getBoundingClientRect().right - left),
      rows: [...table.tBodies[0]!.rows].map((row) => row.getBoundingClientRect().bottom - top),
    };
    table.style.width = "";
    const observer = new ResizeObserver(([entry]) => setFit(fitted(ends, entry!.contentRect)));
    observer.observe(box.current!);
    return () => observer.disconnect();
  }, [printed]);
  return [box, fit];
}
