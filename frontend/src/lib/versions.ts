// The earlier versions of a table (ADR-051): for how long they stay, what differs between two,
// and bringing one back. What to send, and what to say about it.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiGet, apiPost, apiPut } from "./api";
import type { Column, Job } from "./data";
import { formatNumber } from "./format";

/** For how many days every version stays, for how many days the last one of each day, and for
 * how many months the last one of each month. 0 is not at all. */
export interface Rules {
  every: number;
  daily: number;
  monthly: number;
}

export interface Version {
  id: string;
  createdAt: string;
  rowCount: number;
  sizeBytes: number;
  mode: string;
  /** The name under which somebody keeps it. */
  keptAs: string | null;
  current: boolean;
}

export interface History {
  /** Null: history is off. */
  rules: Rules | null;
  suggested: Rules;
  most: Rules;
  /** This many of the newest versions always stay. */
  newest: number;
  /** What SQL calls the versions: history.gifts. Null while history is off. */
  sqlName: string | null;
  mayRestore: boolean;
  /** What the earlier versions take on the disk. */
  sizeBytes: number;
  /** Those of the current version. */
  columns: Column[];
  versions: Version[];
}

export type Kind = "added" | "removed" | "changed";

export interface Difference {
  key: string[];
  columns: { name: string; type: string }[];
  newColumns: string[];
  goneColumns: string[];
  retypedColumns: string[];
  rlsApplied: boolean;
  added: number;
  removed: number;
  changed: number;
  rows: { what: Kind; before: unknown[] | null; after: unknown[] | null }[];
}

/** `snapshotId`: the current version. A new one is a new list. */
export function useHistory(id: string, snapshotId: string | undefined) {
  return useQuery({
    queryKey: ["datasets", id, "history", snapshotId],
    queryFn: () => apiGet<History>(`/api/datasets/${id}/history`),
  });
}

/** What a change would delete, before it is made. */
export const askRules = (id: string, rules: Rules | null) =>
  apiPut<{ goes: number; oldest: string | null }>(`/api/datasets/${id}/history`, { rules, dryRun: true });

export function useSetRules(id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (rules: Rules | null) => apiPut<{ goes: number }>(`/api/datasets/${id}/history`, { rules }),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["datasets", id, "history"] }),
  });
}

export function useKeepVersion(id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ version, name }: { version: string; name: string | null }) =>
      apiPut<void>(`/api/datasets/${id}/history/${version}`, { name }),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["datasets", id, "history"] }),
  });
}

export function useRestoreVersion(id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (version: string) => apiPost<Job>(`/api/datasets/${id}/history/${version}/restore`),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["datasets"] });
      void client.invalidateQueries({ queryKey: ["jobs"] });
    },
  });
}

export function useDifference(id: string) {
  return useMutation({
    mutationFn: ({ before, after, key }: { before: string; after: string; key: string[] }) => {
      const query = new URLSearchParams({ before, after });
      key.forEach((name) => query.append("key", name));
      return apiGet<Difference>(`/api/datasets/${id}/history/compare?${query}`);
    },
  });
}

const days = (n: number) => (n === 1 ? "1 day" : `${formatNumber(n)} days`);
const months = (n: number) => (n === 1 ? "1 month" : `${formatNumber(n)} months`);

/** "one version a day for 30 days and one a month for 24 months" */
export function rulesText(rules: Rules): string {
  const parts = [
    ...(rules.every ? [`every version for ${days(rules.every)}`] : []),
    ...(rules.daily ? [`one version a day for ${days(rules.daily)}`] : []),
    ...(rules.monthly ? [`one ${rules.every || rules.daily ? "" : "version "}a month for ${months(rules.monthly)}`] : []),
  ];
  return parts.length < 2 ? (parts[0] ?? "") : `${parts.slice(0, -1).join(", ")} and ${parts.at(-1)}`;
}

/** What somebody typed for a number of days or months, or null when it is not one. */
export function amount(text: string, most: number): number | null {
  const value = text.trim() === "" ? 0 : Number(text);
  return Number.isInteger(value) && value >= 0 && value <= most ? value : null;
}

const MADE: Record<string, string> = {
  full: "loaded whole", incremental: "rows added", merge: "changes merged", rebuilt: "from raw data",
  restored: "brought back",
};
export const madeBy = (mode: string): string => MADE[mode] ?? mode;

const rows = (n: number) => (n === 1 ? "1 row" : `${formatNumber(n)} rows`);

/** "3 rows changed, 12 rows are new and 1 row is gone." */
export function differenceText(found: Difference): string {
  const parts = [
    ...(found.changed ? [`${rows(found.changed)} changed`] : []),
    ...(found.added ? [`${rows(found.added)} ${found.added === 1 ? "is" : "are"} new`] : []),
    ...(found.removed ? [`${rows(found.removed)} ${found.removed === 1 ? "is" : "are"} gone`] : []),
  ];
  const first = parts.length === 0 ? "The rows are the same" : parts.join(", ").replace(/, ([^,]*)$/, " and $1");
  const columns = [
    ...(found.newColumns.length ? [`New columns: ${found.newColumns.join(", ")}.`] : []),
    ...(found.goneColumns.length ? [`Columns that are gone: ${found.goneColumns.join(", ")}.`] : []),
    ...(found.retypedColumns.length
      ? [`Columns of another type, which are not compared: ${found.retypedColumns.join(", ")}.`]
      : []),
  ];
  return [`${first}.`, ...columns].join(" ");
}

/** What tells rows apart: the table's own key, or one column. An empty one is no key. */
export function keyChoices(primaryKey: string[], columns: Column[]): string[][] {
  const names = columns.map((column) => column.name);
  const own = primaryKey.length > 0 && primaryKey.every((name) => names.includes(name)) ? [primaryKey] : [];
  const single = names.filter((name) => !(own.length === 1 && primaryKey.length === 1 && primaryKey[0] === name));
  return [...own, [], ...single.map((name) => [name])];
}

/** A value in a cell. */
export const shown = (value: unknown): string =>
  value === null || value === undefined ? "" : typeof value === "object" ? JSON.stringify(value) : String(value);
