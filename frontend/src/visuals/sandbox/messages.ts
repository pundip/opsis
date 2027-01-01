// What the frame of an imported visual and the page say to each other (ADR-042).
//
// The code in the frame is not trusted. Whatever comes out of it is read here into a new
// object of a known shape and size, and what does not fit is dropped: nothing of the
// message itself goes any further. Tested in messages.test.ts.
import type { AppConfig } from "../../lib/config";
import type { ChartTheme } from "../../lib/theme";

/** What a visual is given as `data`: spec/visual-data.schema.json. */
export interface VisualData {
  fields: VisualField[];
  columns: unknown[][];
  rowCount: number;
  truncated: boolean;
  highlight: unknown[][] | null;
}

export interface VisualField {
  name: string;
  label: string;
  type: string;
  role: string;
  format?: string;
  grain?: string;
}

export type SelectedValue = string | number | boolean;

export interface Selection {
  field: string;
  values: SelectedValue[];
}

export interface Context {
  theme: Omit<ChartTheme, "mode"> & { font: string };
  mode: ChartTheme["mode"];
  size: { width: number; height: number };
  locale: string;
  calendar: AppConfig["calendar"];
  selection: Selection | null;
  canSelect: boolean;
}

export interface Tip {
  x: number;
  y: number;
  items: { label: string; value: string }[];
}

export interface LogEntry {
  level: "info" | "warn" | "error";
  message: string;
}

export type FrameMessage =
  | { type: "ready" }
  | { type: "rendered"; id: number }
  | { type: "select"; selection: Selection | null }
  | { type: "drill"; grain: string }
  | { type: "tooltip"; tip: Tip | null }
  | { type: "resize"; height: number }
  | { type: "log"; entry: LogEntry }
  | { type: "error"; message: string; stack: string };

export const MOST_SELECTED = 1_000;
const MOST_LINES = 20;
const LONGEST_LINE = 200;
const LONGEST_VALUE = 2_000;
const LONGEST_TEXT = 2_000;

type Fields = Record<string, unknown>;

const isRecord = (value: unknown): value is Fields => typeof value === "object" && value !== null && !Array.isArray(value);
const isFinite = (value: unknown): value is number => typeof value === "number" && Number.isFinite(value);
/** Text, cut to a length. Anything else is not turned into text: that could run code. */
const cut = (value: unknown, most: number): string => (typeof value === "string" ? value.slice(0, most) : "");

function readSelection(payload: unknown): Selection | null | undefined {
  if (payload === null) return null;
  if (!isRecord(payload) || typeof payload.field !== "string" || !Array.isArray(payload.values)) return undefined;
  if (payload.field.length > LONGEST_LINE || payload.values.length > MOST_SELECTED) return undefined;
  const values: SelectedValue[] = [];
  for (const value of payload.values) {
    if (typeof value === "boolean" || isFinite(value) || (typeof value === "string" && value.length <= LONGEST_VALUE)) values.push(value);
    else if (value !== null) return undefined; // an empty value cannot be selected
  }
  return { field: payload.field, values: [...new Set(values)] };
}

function readTip(payload: unknown): Tip | null | undefined {
  if (payload === null) return null;
  if (!isRecord(payload) || !isFinite(payload.x) || !isFinite(payload.y) || !Array.isArray(payload.items)) return undefined;
  const items = payload.items
    .slice(0, MOST_LINES)
    .filter(isRecord)
    .map((item) => ({ label: cut(item.label, LONGEST_LINE), value: cut(item.value, LONGEST_LINE) }));
  return { x: payload.x, y: payload.y, items };
}

/** A message of the frame, or null when it is none of those it may send. */
export function readFrameMessage(data: unknown): FrameMessage | null {
  if (!isRecord(data) || data.opsis !== 1) return null;
  const { type, payload } = data;
  if (type === "ready") return { type };
  if (type === "select") {
    const selection = readSelection(payload);
    return selection === undefined ? null : { type, selection };
  }
  if (type === "tooltip") {
    const tip = readTip(payload);
    return tip === undefined ? null : { type, tip };
  }
  if (!isRecord(payload)) return null;
  if (type === "rendered") return isFinite(payload.id) ? { type, id: payload.id } : null;
  if (type === "drill") return typeof payload.grain === "string" ? { type, grain: cut(payload.grain, 40) } : null;
  if (type === "resize") return isFinite(payload.height) ? { type, height: payload.height } : null;
  if (type === "log") {
    const { level } = payload;
    if (level !== "info" && level !== "warn" && level !== "error") return null;
    return { type, entry: { level, message: cut(payload.message, LONGEST_TEXT) } };
  }
  if (type === "error") {
    const message = cut(payload.message, LONGEST_TEXT) || "It stopped with an error.";
    return { type, message, stack: cut(payload.stack, LONGEST_TEXT) };
  }
  return null;
}
