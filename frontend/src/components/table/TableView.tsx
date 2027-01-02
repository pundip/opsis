// The Table view (BUILD_BRIEF_V2 4.1): every row of a dataset or transform that you may
// see, read from the server a page at a time as you scroll, sorted, filtered per column
// and searched there. A column's header opens its profile and quick actions.
import { keepPreviousData, useQueries } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useState } from "react";
import { formatNumber } from "../../lib/format";
import {
  PAGE_ROWS, type QuickAction, type RowFilter, type RowsQuery, parseFilter, rowsPage,
} from "../../lib/transforms";
import { ErrorNote, Input } from "../ui";
import { ColumnProfile } from "./ColumnProfile";
import { DataGrid, type GridColumn } from "./DataGrid";
import { QuickActions } from "./QuickActions";

const KEPT_PAGES = 12;

/** `value`, once it has stopped changing for `ms`. */
export function useSettled<T>(value: T, ms = 350): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), ms);
    return () => window.clearTimeout(timer);
  }, [value, ms]);
  return settled;
}

interface Props {
  datasetId: string;
  /** The data's snapshot: a new one reloads the rows. */
  snapshotId?: string;
  /** An earlier version, whose rows these are. Its columns have no profile. */
  version?: string;
  label: string;
  /** Quick actions, when they may be used here: each writes a transform step. */
  onQuickAction?: (action: QuickAction, columns: GridColumn[]) => Promise<void>;
  quickActionHint?: string;
}

export function TableView({ datasetId, snapshotId, version, label, onQuickAction, quickActionHint }: Props) {
  const [sort, setSort] = useState<{ column: string; desc: boolean } | null>(null);
  const [texts, setTexts] = useState<Record<string, string>>({});
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const settledTexts = useSettled(texts);
  const settledSearch = useSettled(search);
  const [columnTypes, setColumnTypes] = useState<Record<string, string>>({});

  const { filters, errors } = useMemo(() => {
    const found: RowFilter[] = [];
    const problems: Record<string, string> = {};
    for (const [column, text] of Object.entries(settledTexts)) {
      const parsed = parseFilter(text, column, columnTypes[column] ?? "string");
      if (parsed === null) continue;
      if ("error" in parsed) problems[column] = parsed.error;
      else found.push(parsed);
    }
    return { filters: found, errors: problems };
  }, [settledTexts, columnTypes]);

  const query: RowsQuery = useMemo(
    () => ({ sort: sort ? [sort] : [], filters, search: settledSearch.trim() }),
    [sort, filters, settledSearch],
  );
  const signature = JSON.stringify(query);
  const [wanted, setWanted] = useState<{ signature: string; pages: number[] }>({ signature, pages: [0] });
  const pages = useMemo(() => (wanted.signature === signature ? wanted.pages : [0]), [wanted, signature]);
  const results = useQueries({
    queries: pages.map((page) => ({
      queryKey: ["datasets", datasetId, "rows", version ?? snapshotId, signature, page],
      queryFn: () => rowsPage(datasetId, query, page, version),
      staleTime: 60_000,
      placeholderData: page === 0 ? keepPreviousData : undefined,
      retry: false,
    })),
  });
  const loaded = results.find((result) => result.data)?.data;
  const columns: GridColumn[] = useMemo(() => loaded?.columns ?? [], [loaded]);
  const rowCount = loaded?.rowCount ?? 0;
  const error = results.find((result) => result.error)?.error;

  useEffect(() => {
    if (columns.length) setColumnTypes(Object.fromEntries(columns.map((c) => [c.name, c.type])));
  }, [columns]);

  const onRange = useCallback(
    (first: number, last: number) => {
      const need: number[] = [];
      for (let page = Math.floor(first / PAGE_ROWS); page <= Math.floor(last / PAGE_ROWS); page += 1) need.push(page);
      setWanted((previous) => {
        const base = previous.signature === signature ? previous.pages : [0];
        const missing = need.filter((page) => !base.includes(page));
        if (missing.length === 0 && previous.signature === signature) return previous;
        return { signature, pages: [...base, ...missing].slice(-KEPT_PAGES) };
      });
    },
    [signature],
  );

  const rowAt = useCallback(
    (index: number) => {
      const at = pages.indexOf(Math.floor(index / PAGE_ROWS));
      return at < 0 ? undefined : results[at]?.data?.rows[index % PAGE_ROWS];
    },
    [pages, results],
  );

  const column = columns.find((c) => c.name === selected) ?? null;
  const filtering = filters.length > 0 || query.search !== "";

  return (
    <div className={version ? "grid" : "grid gap-4 lg:grid-cols-[minmax(0,1fr)_20rem]"}>
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-3 border-b border-zinc-200 px-3 py-2 dark:border-zinc-800">
          <Input
            aria-label={`Search ${label}`}
            placeholder="Search every column"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            className="max-w-xs"
          />
          <p role="status" className="text-xs text-zinc-500">
            {loaded
              ? `${formatNumber(rowCount)} ${rowCount === 1 ? "row" : "rows"}${filtering ? " match" : ""}, ${columns.length} columns.`
              : "Loading rows..."}
            {loaded?.rlsApplied && " Row-level security applies to you: only rows you may see are here."}
          </p>
        </div>
        {error ? (
          <div className="p-3">
            <ErrorNote error={error} />
          </div>
        ) : (
          <DataGrid
            label={label}
            columns={columns}
            rowCount={rowCount}
            rowAt={rowAt}
            onRange={onRange}
            sort={sort}
            onSort={(name) =>
              setSort(sort?.column !== name ? { column: name, desc: false } : sort.desc ? null : { column: name, desc: true })
            }
            filters={texts}
            filterErrors={errors}
            onFilter={(name, text) => setTexts({ ...texts, [name]: text })}
            selected={selected}
            onSelect={version ? undefined : (name) => setSelected(selected === name ? null : name)}
          />
        )}
      </div>
      {!version && <aside aria-label="Column" className="space-y-4 border-t border-zinc-200 p-3 lg:border-t-0 lg:border-l dark:border-zinc-800">
        {column ? (
          <>
            <ColumnProfile datasetId={datasetId} column={column.name} snapshotId={snapshotId} />
            {onQuickAction && (
              <QuickActions
                key={column.name}
                column={column}
                columns={columns}
                hint={quickActionHint ?? "Each adds a step to a transform."}
                onAction={(action) => onQuickAction(action, columns)}
              />
            )}
          </>
        ) : (
          <p className="text-sm text-zinc-500">Choose a column&apos;s name to see its profile{onQuickAction ? " and quick actions" : ""}.</p>
        )}
      </aside>}
    </div>
  );
}
