// Changing a dataset after it was made, and the raw data that it keeps: what to send, and how
// to say what it does.
import type {
  ColumnUses, Dataset, DatasetChange, RefreshMode,
} from "./data";

/** Keep the raw data of every load. */
export const KEEP_ALL = -1;
const REPLACED = 3;
const GROWING = 1;

/** What a new dataset keeps, as the server suggests it too (raw_data.default_keep). */
export const suggestedKeep = (mode: RefreshMode): number => (mode === "full" ? REPLACED : GROWING);

/** In words, how much raw data is kept. What is added to a table that grows belongs to the
 * full load before it, so there the number counts full loads. */
export function keepText(mode: RefreshMode, keep: number): string {
  if (keep === 0) return "Keep none";
  if (mode === "full") {
    if (keep === KEEP_ALL) return "Keep every load";
    return keep === 1 ? "Keep the newest load" : `Keep the ${keep} newest loads`;
  }
  if (keep === KEEP_ALL) return "Keep every load, also from before the last full one";
  return keep === 1
    ? "Keep every load since the last full one"
    : `Keep every load since the last ${keep} full ones`;
}

/** The amounts to choose from, with the one that is set now. */
export function keepChoices(mode: RefreshMode, current: number): { value: number; label: string }[] {
  const offered = mode === "full" ? [0, 1, REPLACED, 10, KEEP_ALL] : [0, GROWING, KEEP_ALL];
  const values = offered.includes(current) ? offered : [...offered, current];
  const order = (value: number) => (value === KEEP_ALL ? Infinity : value);
  return values
    .sort((a, b) => order(a) - order(b))
    .map((value) => ({ value, label: `${keepText(mode, value)}${value === suggestedKeep(mode) ? " (suggested)" : ""}` }));
}

/** The settings of a dataset in its edit form. */
export interface DatasetDraft {
  label: string;
  stream: string;
  /** null: every column, also those that the source gets later. */
  columns: string[] | null;
  refreshMode: RefreshMode;
  cursorField: string | null;
  primaryKey: string[];
}

export const draftOf = (dataset: Dataset): DatasetDraft => ({
  label: dataset.label,
  stream: dataset.stream,
  columns: dataset.columns,
  refreshMode: dataset.refreshMode,
  cursorField: dataset.cursorField,
  primaryKey: dataset.primaryKey,
});

const same = (a: string[] | null, b: string[] | null): boolean =>
  a === null || b === null ? a === b : a.length === b.length && [...a].sort().join("\n") === [...b].sort().join("\n");

/** Only what differs from the dataset, as the server takes it. */
export function changeOf(dataset: Dataset, draft: DatasetDraft): DatasetChange {
  const change: DatasetChange = {};
  if (draft.label.trim() && draft.label.trim() !== dataset.label) change.label = draft.label.trim();
  if (draft.stream !== dataset.stream) change.stream = draft.stream;
  if (!same(draft.columns, dataset.columns)) change.columns = draft.columns;
  if (draft.refreshMode !== dataset.refreshMode) change.refreshMode = draft.refreshMode;
  const cursor = draft.refreshMode === "full" ? null : draft.cursorField;
  if (cursor !== dataset.cursorField) change.cursorField = cursor;
  const key = draft.refreshMode === "merge" ? draft.primaryKey : [];
  if (!same(key, dataset.primaryKey)) change.primaryKey = key;
  return change;
}

const join = (parts: string[]): string =>
  parts.length < 2 ? (parts[0] ?? "") : `${parts.slice(0, -1).join(", ")} and ${parts.at(-1)}`;

/** "the transform Clean gifts, the dashboard Giving and 2 more that you may not see". */
export function usesText(found: ColumnUses): string {
  const parts = found.uses.map((use) =>
    use.kind === "transform" || use.kind === "dashboard" ? `the ${use.kind} ${use.name}` : use.name,
  );
  if (found.hidden) parts.push(`${found.hidden}${parts.length ? " more" : ""} that you may not see`);
  return join(parts);
}
