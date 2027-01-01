// Highlighting (Edit interactions): a chart keeps every row, and the part selected
// somewhere else is drawn in full colour over it. The server sends that part as rows of
// the same columns; they are matched here by the values the rows are grouped by.
import type { ItemData } from "./dashboard";

/** How strongly the part of a mark that is not selected is drawn. */
export const FADED = 0.28;

/** The two parts of a mark: the selected one, and the rest, drawn beyond it. An average
 * can be higher in the selected part than in the whole: the mark is then all selected.
 * Parts on either side of zero do not add up: both are drawn from zero. */
export function partsOf(whole: number | null, selected: number | null): [number | null, number | null] {
  if (whole === null || !selected || whole * selected < 0) return [selected, whole];
  return [selected, Math.abs(selected) >= Math.abs(whole) ? 0 : whole - selected];
}

/** The same rows with the selected part of each measure beside it, for the table view of a chart. */
export function withSelected(data: ItemData): ItemData {
  if (!data.highlight) return data;
  const key = (row: unknown[]) => JSON.stringify(row.filter((_, at) => data.columns[at]?.role !== "measure"));
  const selected = new Map(data.highlight.rows.map((row) => [key(row), row]));
  return {
    ...data,
    columns: data.columns.flatMap((column) =>
      column.role === "measure"
        ? [column, { ...column, name: `${column.name} selected`, label: `${column.label ?? column.name} (selected)` }]
        : [column],
    ),
    rows: data.rows.map((row) => {
      const part = selected.get(key(row));
      return row.flatMap((value, at) => (data.columns[at]?.role === "measure" ? [value, part?.[at] ?? null] : [value]));
    }),
  };
}
