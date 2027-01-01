// The playground's stand-ins for a dashboard: sample data as Opsis would give it, and what
// a selection made in another visual does to the rows. Tested in preview.test.ts.
import type { Manifest } from "../../lib/dashboard";
import type { SelectedValue, VisualData, VisualField } from "./messages";

/** The sample data of a package, in which some parts may be left out. */
export type SampleData = Pick<VisualData, "fields" | "columns"> & Partial<VisualData>;

/** What a visual without roles gets. */
export const NO_DATA: VisualData = { fields: [], columns: [], rowCount: 0, truncated: false, highlight: null };

export const sampleOf = ({ fields, columns, truncated, highlight }: SampleData): VisualData => ({
  fields,
  columns,
  rowCount: columns[0]?.length ?? 0,
  truncated: truncated ?? false,
  highlight: highlight ?? null,
});

const NUMBERS = new Set(["integer", "float", "decimal"]);

/** Whether a field is a measure. A role that takes any kind has only the type to go by. */
export function isMeasure(manifest: Manifest, { role, type }: VisualField): boolean {
  const kind = manifest.roles[role]?.kind;
  return kind === "measure" || (kind === "any" && NUMBERS.has(type));
}

/** The fields a value can be selected of, as `selectable` in data.ts finds them in rows
 * that have been queried. */
export const selectableFields = (manifest: Manifest, { fields }: VisualData): VisualField[] =>
  fields.filter((field, at) => !field.grain && !isMeasure(manifest, field) && fields.findIndex(({ name }) => name === field.name) === at);

/** Something selected in another visual: a value this one shows too, or something that is
 * in every row of it (null), such as a region when this one shows funds. */
export interface Elsewhere {
  does: "filter" | "highlight";
  of: { field: string; value: SelectedValue } | null;
}

const PART = 0.4;

export function withElsewhere(manifest: Manifest, data: VisualData, elsewhere: Elsewhere | null): VisualData {
  if (!elsewhere) return data;
  const { does, of } = elsewhere;
  const values = data.columns[data.fields.findIndex(({ name }) => name === of?.field)];
  const hit = (row: number) => !of || values?.[row] === of.value;
  const part = (value: unknown) => (typeof value === "number" && !of ? Math.round(value * PART * 100) / 100 : value);
  const measures = data.fields.map((field) => isMeasure(manifest, field));
  if (does === "highlight") {
    return {
      ...data,
      highlight: data.columns.map((column, at) => (measures[at] ? column.map((value, row) => (hit(row) ? part(value) : null)) : column)),
    };
  }
  const columns = data.columns.map((column, at) => column.filter((_, row) => hit(row)).map(measures[at] ? part : (value) => value));
  return { ...data, columns, rowCount: columns[0]?.length ?? 0, highlight: null };
}
