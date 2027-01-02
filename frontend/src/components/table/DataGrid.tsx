// A grid that draws only the rows in view, so a table of millions of rows scrolls like
// one of ten. Rows come from `rowAt`; a row not loaded yet shows as a placeholder and
// `onRange` asks for it. Columns sort from their header and filter from the box below it.
import { useEffect, useMemo, useRef, useState } from "react";
import { formatCell } from "../../lib/format";
import { isNumeric } from "../../lib/transforms";

export const ROW_HEIGHT = 30;
const OVERSCAN = 12;

export interface GridColumn {
  name: string;
  type: string;
}

interface Props {
  label: string;
  columns: GridColumn[];
  rowCount: number;
  rowAt: (index: number) => unknown[] | undefined;
  onRange?: (first: number, last: number) => void;
  sort?: { column: string; desc: boolean } | null;
  onSort?: (column: string) => void;
  filters?: Record<string, string>;
  filterErrors?: Record<string, string>;
  onFilter?: (column: string, text: string) => void;
  selected?: string | null;
  onSelect?: (column: string) => void;
  height?: number;
}

const width = (column: GridColumn) =>
  isNumeric(column.type) ? 130 : column.type === "boolean" ? 100 : column.type === "date" ? 120 : 190;

export function DataGrid({
  label, columns, rowCount, rowAt, onRange, sort, onSort, filters, filterErrors, onFilter, selected,
  onSelect, height = 420,
}: Props) {
  const scroller = useRef<HTMLDivElement>(null);
  const [top, setTop] = useState(0);
  const [view, setView] = useState(height);
  const template = useMemo(() => `56px ${columns.map((c) => `${width(c)}px`).join(" ")}`, [columns]);
  const total = 56 + columns.reduce((sum, c) => sum + width(c), 0);
  const header = onFilter ? ROW_HEIGHT * 2 + 8 : ROW_HEIGHT + 8;
  const first = Math.max(0, Math.floor((top - header) / ROW_HEIGHT) - OVERSCAN);
  const last = Math.min(rowCount - 1, Math.ceil((top + view) / ROW_HEIGHT) + OVERSCAN);

  useEffect(() => {
    const element = scroller.current;
    if (!element) return;
    const observer = new ResizeObserver(() => setView(element.clientHeight));
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    if (rowCount > 0) onRange?.(first, last);
  }, [first, last, rowCount, onRange]);

  // A new query starts at the top.
  useEffect(() => {
    if (scroller.current && top > rowCount * ROW_HEIGHT) scroller.current.scrollTop = 0;
  }, [rowCount, top]);

  const rows = [];
  for (let index = first; index <= last; index += 1) rows.push(index);

  return (
    <div
      ref={scroller}
      role="grid"
      aria-label={label}
      aria-rowcount={rowCount + 1}
      aria-colcount={columns.length}
      tabIndex={0}
      onScroll={(event) => setTop(event.currentTarget.scrollTop)}
      className="relative overflow-auto text-sm"
      style={{ height }}
    >
      <div style={{ width: total, minWidth: "100%" }}>
        <div className="sticky top-0 z-10 bg-zinc-50 dark:bg-zinc-900" role="rowgroup">
          <div role="row" aria-rowindex={1} className="grid border-b border-zinc-200 dark:border-zinc-800" style={{ gridTemplateColumns: template }}>
            <div role="columnheader" className="px-2 py-1.5 text-right text-xs text-zinc-400">
              #
            </div>
            {columns.map((column) => {
              const sorted = sort?.column === column.name ? (sort.desc ? "descending" : "ascending") : "none";
              return (
                <div
                  key={column.name}
                  role="columnheader"
                  aria-sort={sorted}
                  className={`flex min-w-0 items-center gap-1 border-l border-zinc-200 px-2 py-1 dark:border-zinc-800 ${selected === column.name ? "bg-brand/10" : ""}`}
                >
                  <button
                    type="button"
                    className="min-w-0 flex-1 truncate text-left"
                    disabled={!onSelect}
                    title={onSelect ? `${column.name} (${column.type}): show its profile and quick actions` : column.name}
                    aria-label={`Column ${column.name}`}
                    aria-pressed={selected === column.name}
                    onClick={() => onSelect?.(column.name)}
                  >
                    <span className="font-medium">{column.name}</span>
                    <span className="ml-1 text-xs text-zinc-500">{column.type}</span>
                  </button>
                  {onSort && (
                    <button
                      type="button"
                      className="shrink-0 rounded px-1 text-xs text-zinc-500 hover:bg-zinc-200 dark:hover:bg-zinc-800"
                      aria-label={`Sort by ${column.name}`}
                      title="Sort: lowest first, then highest first, then as stored"
                      onClick={() => onSort(column.name)}
                    >
                      {sorted === "ascending" ? "▲" : sorted === "descending" ? "▼" : "⇅"}
                    </button>
                  )}
                </div>
              );
            })}
          </div>
          {onFilter && (
            <div role="row" className="grid border-b border-zinc-200 dark:border-zinc-800" style={{ gridTemplateColumns: template }}>
              <div role="gridcell" className="px-1 py-1 text-right text-xs text-zinc-400" title="Filter each column">
                ⌕
              </div>
              {columns.map((column) => (
                <div key={column.name} role="gridcell" className="border-l border-zinc-200 px-1 py-1 dark:border-zinc-800">
                  <input
                    aria-label={`Filter ${column.name}`}
                    aria-invalid={Boolean(filterErrors?.[column.name])}
                    title={filterErrors?.[column.name] ?? (isNumeric(column.type) || column.type === "date" || column.type === "timestamp" ? "A value, or >, >=, <, <=, != before one. empty, not empty." : "Text the value contains. =x is exactly x, ^x starts with x. empty, not empty.")}
                    value={filters?.[column.name] ?? ""}
                    onChange={(event) => onFilter(column.name, event.target.value)}
                    placeholder="Filter"
                    className={`w-full rounded border bg-white px-1.5 py-0.5 text-xs dark:bg-zinc-950 ${filterErrors?.[column.name] ? "border-red-500" : "border-zinc-300 dark:border-zinc-700"}`}
                  />
                </div>
              ))}
            </div>
          )}
        </div>
        <div role="rowgroup" className="relative" style={{ height: rowCount * ROW_HEIGHT }}>
          {rows.map((index) => {
            const row = rowAt(index);
            return (
              <div
                key={index}
                role="row"
                aria-rowindex={index + 2}
                className="absolute left-0 grid w-full odd:bg-zinc-50/60 dark:odd:bg-zinc-800/30"
                style={{ top: index * ROW_HEIGHT, height: ROW_HEIGHT, gridTemplateColumns: template }}
              >
                <div role="rowheader" className="truncate px-2 py-1 text-right text-xs leading-5 text-zinc-400 tabular-nums">
                  {index + 1}
                </div>
                {columns.map((column, cellIndex) => {
                  if (!row) {
                    return (
                      <div key={column.name} role="gridcell" className="border-l border-zinc-100 px-2 py-1.5 dark:border-zinc-800">
                        <span className="block h-3 rounded bg-zinc-200 dark:bg-zinc-800" />
                      </div>
                    );
                  }
                  const cell = row[cellIndex];
                  const text = cell === null || cell === undefined ? null : formatCell(cell, column.type);
                  return (
                    <div
                      key={column.name}
                      role="gridcell"
                      title={text ?? undefined}
                      className={`truncate border-l border-zinc-100 px-2 py-1 leading-5 dark:border-zinc-800 ${isNumeric(column.type) ? "text-right tabular-nums" : ""}`}
                    >
                      {text === null ? <span className="text-zinc-400 italic">null</span> : text}
                    </div>
                  );
                })}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
