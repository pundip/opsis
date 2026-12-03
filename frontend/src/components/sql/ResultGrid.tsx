// Rows that are already here (a SQL Lab result, a step's preview) in the Table view's
// grid, sorted and filtered in the browser.
import { useMemo, useState } from "react";
import { type RowFilter, type StepPreview, applyLocal, parseFilter } from "../../lib/transforms";
import { DataGrid } from "../table/DataGrid";

interface Props {
  label: string;
  result: StepPreview;
  height?: number;
  selected?: string | null;
  onSelect?: (column: string) => void;
}

export function ResultGrid({ label, result, height = 320, selected, onSelect }: Props) {
  const columns = useMemo(() => result.columns ?? [], [result.columns]);
  const [sort, setSort] = useState<{ column: string; desc: boolean } | null>(null);
  const [texts, setTexts] = useState<Record<string, string>>({});
  const { filters, errors } = useMemo(() => {
    const found: RowFilter[] = [];
    const problems: Record<string, string> = {};
    for (const [name, text] of Object.entries(texts)) {
      const type = columns.find((c) => c.name === name)?.type ?? "string";
      const parsed = parseFilter(text, name, type);
      if (parsed === null) continue;
      if ("error" in parsed) problems[name] = parsed.error;
      else found.push(parsed);
    }
    return { filters: found, errors: problems };
  }, [texts, columns]);
  const rows = useMemo(() => applyLocal(result.rows ?? [], columns, sort, filters), [result.rows, columns, sort, filters]);
  const rowHeight = 30;
  const fitted = Math.min(height, rowHeight * (rows.length + 3) + 12);
  return (
    <DataGrid
      label={label}
      columns={columns}
      rowCount={rows.length}
      rowAt={(index) => rows[index]}
      sort={sort}
      onSort={(name) => setSort(sort?.column !== name ? { column: name, desc: false } : sort.desc ? null : { column: name, desc: true })}
      filters={texts}
      filterErrors={errors}
      onFilter={(name, text) => setTexts({ ...texts, [name]: text })}
      selected={selected}
      onSelect={onSelect}
      height={Math.max(fitted, 130)}
    />
  );
}
