// Types for Opsis visuals, SDK 1.0. The rules behind them are in README.md.
//
// A package's entry is one ES module that exports `create`:
//
//   /** @type {import("./opsis-visual").Create} */
//   export function create(host) {
//     return { update(data, config, context) {}, destroy() {} };
//   }

/** What the entry must export. It may be async. */
export type Create = (host: Host) => Visual | Promise<Visual>;

export interface Visual {
  /**
   * Draw. Called first once the visual is made, and then whenever anything changes: the
   * rows, an option, the theme, the size or the selection. Each call has everything, and
   * the objects are the visual's own to change. Return a promise when drawing takes more
   * than one step: Opsis waits for it, at most 5 seconds, and never calls again meanwhile.
   */
  update(data: VisualData, config: Config, context: Context): void | Promise<void>;
  /** The tile is going away. Its page goes with it, so there is rarely anything to do. */
  destroy(): void;
}

/** The item's options: one value for each in the manifest's `configSchema`. */
export type Config = Record<string, any>;

// ---- the rows ---------------------------------------------------------------------------

/** Text, a number, true or false, as the `type` of its field says, or null. A date is
 * "2026-03-31" and a timestamp "2026-03-31T14:30:00". */
export type Value = any;

export interface VisualData {
  /** One entry for each field bound to a role, in the order of the manifest's roles. */
  fields: Field[];
  /** `columns[i][row]` is the value of `fields[i]`. */
  columns: Value[][];
  rowCount: number;
  /** There were more rows than the item's limit. */
  truncated: boolean;
  /**
   * With the "highlight" capability: the part of each row that is selected somewhere else,
   * in the same places as `columns`. A measure has the value of that part, null for none.
   * null when nothing is highlighted.
   */
  highlight: Value[][] | null;
}

export interface Field {
  /** The field, as dataset.field: what `host.select` takes. */
  name: string;
  /** The name to show. */
  label: string;
  type: "string" | "integer" | "float" | "decimal" | "boolean" | "date" | "timestamp";
  /** The role it is bound to. A field bound to two roles is there twice. */
  role: string;
  /** How to show a number: "currency_aud", "percent" (0.25 is 25%), or a name of the model's own. */
  format?: string;
  /** A date grouped by period: each value is the first day of one. */
  grain?: Grain;
}

export type Grain = "day" | "week" | "month" | "quarter" | "year" | "fiscal_month" | "fiscal_quarter" | "fiscal_year";

// ---- what is around the visual ------------------------------------------------------------

export interface Context {
  theme: Theme;
  mode: "light" | "dark";
  /** The space there is, in pixels. `document.body` has exactly this size. */
  size: { width: number; height: number };
  /** For Intl, for example "en-AU". */
  locale: string;
  calendar: Calendar;
  /** What is selected in this visual now, by its own `host.select`. */
  selection: Selection | null;
  /** Whether selecting does anything here: the dashboard may have it off. */
  canSelect: boolean;
}

/** Colours are #rrggbb. Each is a CSS variable too: `--opsis-ink-secondary`, `--opsis-palette-1`. */
export interface Theme {
  /** For series, in the order to use them: neighbours stay apart for colour-blind readers. */
  palette: string[];
  /** For what is left over: an "Other" group, and marks that are not the point. */
  other: string;
  /** Behind the visual. */
  surface: string;
  /** Text, from the strongest to the weakest. */
  ink: string;
  inkSecondary: string;
  muted: string;
  /** Lines: of the grid, and of the axes. */
  grid: string;
  axis: string;
  /** For good and bad only, never for a series. */
  good: string;
  bad: string;
  /** A list of font families. */
  font: string;
}

/** The workspace's calendar. */
export interface Calendar {
  timezone: string;
  weekStart: "monday" | "sunday";
  /** 7 is July, as in Australia. */
  fiscalYearStartMonth: number;
  /** "fy_end_year" calls the year to June 2026 FY2026. "year_span" calls it 2025-26. */
  fiscalYearLabel: "fy_end_year" | "year_span";
}

export interface Selection {
  /** The `name` of a field in the data. */
  field: string;
  /** Values of that field that are in the data, at most 1,000. */
  values: (string | number | boolean)[];
}

// ---- what the visual may ask for ------------------------------------------------------------

export interface Host {
  /**
   * Select values of one field: the rest of the dashboard is filtered to them. null selects
   * nothing. Needs the "crossFilter" capability. The answer is the next update, which has it
   * in `context.selection`: draw from that. A date grouped by period cannot be selected.
   */
  select(selection: Selection | null): void;
  /** Group this visual's date by another period. Needs the "drill" capability. */
  drill(grain: Grain): void;
  /** Show a tooltip, drawn by Opsis outside the frame so that it is never cut off. null hides it. */
  tooltip(tooltip: Tooltip | null): void;
  /** Ask for a height in pixels. The tile scrolls when it has less. Needs the "resize" capability. */
  requestResize(height: number): void;
  /** Say something to whoever tries the visual out: the playground shows it. */
  log(level: "info" | "warn" | "error", ...values: unknown[]): void;
  /** A library the manifest asks for in `libraries`: Apache ECharts 6 or D3 7, as their own documentation has them. */
  lib(name: "echarts" | "d3"): any;
}

export interface Tooltip {
  /** Where, in pixels from the top left of the visual. */
  x: number;
  y: number;
  /** At most 20 lines. Text only. */
  items: { label: string; value: string }[];
}
