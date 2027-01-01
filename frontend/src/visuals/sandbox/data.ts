// An item's rows in the shape an imported visual gets them (spec/visual-data.schema.json):
// one entry, and one column of values, for each field bound to a role. Tested in data.test.ts.
import { type Item, type ItemData, type Manifest, bindingField, defaultConfig } from "../../lib/dashboard";
import type { ResultColumn } from "../../lib/semantic";
import type { ChartTheme } from "../../lib/theme";
import type { Context, VisualData, VisualField } from "./messages";

const TYPES = new Set(["string", "integer", "float", "decimal", "boolean", "date", "timestamp"]);
const FONT = 'ui-sans-serif, system-ui, "Segoe UI", Roboto, sans-serif';

/** `highlight` of a query has only the rows that have a selected part: here each row of
 * the data gets its own, as in lib/highlight.ts. */
function highlighted(data: ItemData): unknown[][] | null {
  if (!data.highlight) return null;
  const measures = data.columns.map((column) => column.role === "measure");
  const key = (row: unknown[]) => JSON.stringify(row.filter((_, at) => !measures[at]));
  const selected = new Map(data.highlight.rows.map((row) => [key(row), row]));
  const parts = data.rows.map((row) => selected.get(key(row)));
  return data.columns.map((_, at) =>
    data.rows.map((row, index) => (measures[at] ? (parts[index]?.[at] ?? null) : row[at])),
  );
}

export function visualData(manifest: Manifest, item: Pick<Item, "bindings">, data: ItemData): VisualData {
  // A visual without roles has no query, and gets no rows.
  const { columns = [], rows = [] } = data;
  const places = new Map(columns.map((column, at) => [column.name, at]));
  const fields: VisualField[] = [];
  const taken: number[] = [];
  for (const role of Object.keys(manifest.roles)) {
    for (const binding of item.bindings?.[role] ?? []) {
      const at = places.get(bindingField(binding));
      if (at === undefined) continue;
      const column = columns[at]!;
      fields.push({
        name: column.name,
        label: column.label ?? column.name,
        type: TYPES.has(column.type) ? column.type : "string",
        role,
        ...(column.format ? { format: column.format } : {}),
        ...(column.grain ? { grain: column.grain } : {}),
      });
      taken.push(at);
    }
  }
  const parts = highlighted(data);
  return {
    fields,
    columns: taken.map((at) => rows.map((row) => row[at] ?? null)),
    rowCount: rows.length,
    truncated: data.truncated ?? false,
    highlight: parts && taken.map((at) => parts[at]!),
  };
}

/** The roles that have fewer fields than the manifest asks for, by their names. */
export const missingRoles = (manifest: Manifest, data: VisualData): string[] =>
  Object.entries(manifest.roles)
    .filter(([role, { min }]) => data.fields.filter((field) => field.role === role).length < min)
    .map(([role, { label }]) => label ?? role);

/** The fields a value can be selected of: as the server has it, not a date shown by period. */
export const selectable = (columns: ResultColumn[]): string[] =>
  columns.filter((column) => column.role !== "measure" && !column.grain).map((column) => column.name);

/** A value for each option of the visual: the item's own, or else the default. */
export function fullConfig(manifest: Manifest, config: Record<string, unknown> | undefined): Record<string, unknown> {
  const known = Object.keys(manifest.configSchema.properties ?? {});
  const own = Object.fromEntries(Object.entries(config ?? {}).filter(([key]) => known.includes(key)));
  return { ...defaultConfig(manifest), ...own };
}

export function themeFor({ mode, ...colours }: ChartTheme): Pick<Context, "theme" | "mode"> {
  return { mode, theme: { ...colours, font: FONT } };
}
