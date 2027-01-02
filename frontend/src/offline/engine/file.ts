// What is in an exported file, and reading it: backend/opsis/services/exports.py and
// backend/opsis/exports write it, and pack.py there explains how numbers are kept.
import type { AppConfig } from "../../lib/config";
import type { FilterOptions, ItemData, Manifest, SlicerOffer, Spec, ViewState } from "../../lib/dashboard";
import type { Grain, ResultColumn } from "../../lib/semantic";
import type { FieldType, Reach } from "./conditions";
import type { Tree } from "./formula";

export interface ExportedFile {
  format: 1;
  about: {
    by: string;
    /** When it was made, in the workspace's time. */
    at: string;
    /** The day that relative dates count from. */
    today: string;
    version: number;
    opsis: string;
    branding: AppConfig["branding"];
    calendar: AppConfig["calendar"];
  };
  view: {
    /** Not for the pages a PDF or PNG is made from. */
    interactive: boolean;
    layout: "desktop" | "phone";
    page: string | null;
    pages: "all" | "one";
  };
  model: string;
  /** The page of each imported visual, by `id@version`. */
  frames: Record<string, string>;
  cubes: CubeFile[];
  values: string[];
  sketch: { registers: number; rankBits: number };
}

/** A failed answer, as the server had it. */
export interface Failed {
  error: { status: number; code: string; message: string; details?: { path?: string; message: string }[] };
}

/** What everything in the file is about. It is unpacked first. */
export interface Model {
  spec: Spec;
  state: ViewState;
  packages: Manifest[];
  parts: { tile: Record<string, TilePart>; slicer: Record<string, SlicerPart>; control: Record<string, object> };
  /** Tiles that always show what they showed, and why. */
  still: Record<string, string>;
  kept: { controls: string[]; slicers: string[]; items: string[] };
  fields: Record<string, { type: FieldType }>;
  /** Distinct counts that are close, and not exact. */
  approximate: string[];
  /** What everything showed when the file was made. */
  answers: {
    tile: Record<string, ItemData | Failed>;
    slicer: Record<string, SlicerOffer | Failed>;
    control: Record<string, FilterOptions | Failed>;
  };
  /** When the data of each tile was last refreshed. */
  asAt: Record<string, string>;
}

interface Part extends Reach {
  /** The cubes its data is in: one for each table whose rows are measured. */
  cubes: number[];
}

export interface TilePart extends Part {
  groups: [field: string, grain: Grain | null][];
  /** The periods it may be shown by, when a viewer can change that. */
  grains?: Grain[];
  measures: [name: string, formula: Tree][];
  having?: [formula: Tree, test: { op: string; values?: unknown[] }][];
  columns: ResultColumn[];
  sort?: { field: string; dir?: "asc" | "desc" }[];
  limit: number;
  comparison?: {
    mode: "previous_period" | "previous_year";
    /** Dates that are chosen in parts, so that no one period comes before. */
    apart: string[];
    /** The date whose days are all in the cube: the tile's own ranges are applied here. */
    field?: string;
    ranges?: { relative?: string; from?: string; to?: string }[];
  };
}

export interface SlicerPart extends Part {
  /** What the field of each level is called in the model. */
  labels: (string | null)[];
}

export interface CubeFile {
  rows: number;
  columns: Record<string, ColumnFile>;
  streams: Stream[];
  data: string;
  /** Where a field is: a column, or a member of a column of lists. */
  fields: Record<string, [column: string, member?: string]>;
  parts: Record<string, [kind: PartKind, column: string][]>;
}
export type PartKind = "sum" | "count" | "min" | "max" | "list" | "sketch";
export type Stream = [width: number, count: number, steps: 0 | 1];
export type Coded = { codes: number; values: number };
export type ColumnFile =
  | Coded
  | { codes: number; lengths: number; rows: number; members: Record<string, Coded> }
  | { number: number; low: number; digits: number; blanks: 0 | 1 }
  | { float: number }
  | { ids: number; lengths: number };

/** Gzip in base64, as bytes. */
export async function unpacked(text: string): Promise<Uint8Array<ArrayBuffer>> {
  const packed = atob(text);
  const bytes = new Uint8Array(packed.length);
  for (let i = 0; i < packed.length; i++) bytes[i] = packed.charCodeAt(i);
  const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream("gzip"));
  return new Uint8Array(await new Response(stream).arrayBuffer());
}

export const unpackedText = async (text: string): Promise<string> => new TextDecoder().decode(await unpacked(text));
export const unpackedJson = async <T>(text: string): Promise<T> => JSON.parse(await unpackedText(text)) as T;

/** The whole numbers of a stream: all their lowest bytes, then all their second ones, and
 * so on. With steps, each is the step from the one before it (0, -1, 1, -2 are 0, 1, 2, 3). */
export function numbersOf<T extends Int32Array | Float64Array>(bytes: Uint8Array, at: number, [width, count, steps]: Stream, found: T): T {
  // A number can have more bits than the browser works with at once, so it is in two halves.
  const halves = [new Uint32Array(count), new Uint32Array(width > 4 ? count : 0)];
  for (let place = 0; place < width; place++) {
    const half = halves[place >> 2]!;
    const from = at + place * count;
    const shift = 8 * (place & 3);
    for (let i = 0; i < count; i++) half[i]! |= bytes[from + i]! << shift;
  }
  const [low, high] = halves as [Uint32Array, Uint32Array];
  let last = 0;
  for (let i = 0; i < count; i++) {
    const [l, h] = [low[i]!, width > 4 ? high[i]! : 0];
    if (steps) {
      const half = (l >>> 1) + (h & 1) * 2 ** 31 + (h >>> 1) * 2 ** 32;
      last += l & 1 ? -half - 1 : half;
      found[i] = last;
    } else found[i] = l + h * 2 ** 32;
  }
  return found;
}

/** Numbers of eight bytes, kept in the same way. */
export function floatsOf(bytes: Uint8Array, at: number, count: number): Float64Array {
  const found = new Uint8Array(8 * count);
  for (let place = 0; place < 8; place++) {
    const from = at + place * count;
    for (let i = 0; i < count; i++) found[8 * i + place] = bytes[from + i]!;
  }
  return new Float64Array(found.buffer);
}
