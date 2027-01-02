// Dashboards as files (ADR-044): how large one would be and what is in it, making it, and
// what an admin decides about it. Tested in exports.test.ts.
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiDownload, apiGet, apiPost, apiPut } from "./api";
import type { AppConfig, Me } from "./config";
import type { Item, Spec, ViewState } from "./dashboard";
import { chosenIn, filterLabel, filterName } from "./filters";
import { formatNumber } from "./format";
import { isSlicer, selectionKey } from "./interactions";
import { fieldName, selectedIn, selectionLabel, slicerName } from "./slicers";

export type Format = "html" | "pdf" | "png";

/** What stays as it is now in the file: filters and slicers (by what their selection is
 * kept under) at what is chosen in them, and tiles at what they show. */
export interface Keep {
  filters: string[];
  slicers: string[];
  items: string[];
}

export interface ExportRequest {
  format: Format;
  source: "draft" | "published";
  state: ViewState;
  keep: Keep;
  layout?: "desktop" | "phone";
  page?: string;
}

interface EstimatedPart {
  kind: "tile" | "slicer" | "control";
  id: string;
  /** Why it always shows the same. */
  still: string | null;
  bytes: number;
  rows: number;
  /** There is more than was counted. */
  more: boolean;
  /** Those with the most values first, each with what it is there for. */
  fields: { field: string; values: number; for: { kind: "own" | "control" | "slicer" | "item"; id: string }[] }[];
}

export interface Estimate {
  bytes: number;
  capBytes: number;
  over: boolean;
  rows: number;
  parts: EstimatedPart[];
  /** Distinct counts that are close, and not exact, once something else is chosen. */
  approximate: string[];
  rlsBypassed: boolean;
}

/** `asked` is what the file would be of, as JSON. */
export function useEstimate(dashboardId: string, asked: string, enabled: boolean) {
  return useQuery({
    queryKey: ["export-estimate", dashboardId, asked],
    queryFn: () => apiPost<Estimate>(`/api/dashboards/${dashboardId}/export/estimate`, JSON.parse(asked)),
    enabled,
    placeholderData: keepPreviousData,
    retry: false,
    // The data can have changed by the next time it is asked for.
    staleTime: 0,
    gcTime: 0,
  });
}

/** Makes the file, and has the browser save it. */
export function useExport(dashboardId: string) {
  return useMutation({
    mutationFn: async (request: ExportRequest) => {
      const { name, content } = await apiDownload(`/api/dashboards/${dashboardId}/export`, request);
      const address = URL.createObjectURL(content);
      const link = Object.assign(document.createElement("a"), { href: address, download: name ?? `dashboard.${request.format}` });
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(address), 60_000); // a phone may ask first where to save it
      return { name: link.download, bytes: content.size };
    },
  });
}

// ---- in words -----------------------------------------------------------------------------

/** As the cap counts: a megabyte is a million bytes. */
export const sizeText = (bytes: number): string =>
  bytes >= 1_000_000 ? `${(bytes / 1_000_000).toFixed(1)} MB` : `${Math.ceil(bytes / 1000)} KB`;

/** A part of the file that can be kept as it is now. */
export interface Part {
  list: keyof Keep;
  /** Its name in that list. */
  key: string;
  name: string;
  /** What is chosen in a filter or a slicer. */
  now?: string;
  bytes: number;
  more: boolean;
  /** What makes the file larger for it. */
  note: string;
}

const values = (count: number) => `${formatNumber(count)} ${count === 1 ? "value" : "values"}`;
const SHOWN = 3;

/** What can be kept, largest first: the filters and slicers, and the tiles. */
export function partsOf(
  estimate: Estimate,
  spec: Spec,
  state: ViewState,
  calendar: AppConfig["calendar"],
  nameOf: (item: Item) => string,
): { choices: Part[]; tiles: Part[] } {
  const controls = new Map((spec.filters ?? []).map((control) => [control.id, control]));
  const items = new Map(spec.items.map((item) => [item.id, item]));
  const keyOf = (id: string) => (items.has(id) ? selectionKey(items.get(id)!) : id);

  /** In how many parts of the file a filter or a slicer has its field, and with how many values. */
  const adds = (kind: "control" | "slicer", key: string): string => {
    const found = estimate.parts.flatMap(({ fields }) => {
      const counts = fields.filter((field) => field.for.some((why) => why.kind === kind && (kind === "slicer" ? keyOf(why.id) : why.id) === key));
      return counts.length > 0 ? [Math.max(...counts.map((field) => field.values))] : [];
    });
    if (found.length === 0) return "";
    return `Adds up to ${values(Math.max(...found))} to ${found.length === 1 ? "one part" : `${found.length} parts`} of the file.`;
  };
  const whose = (why: EstimatedPart["fields"][number]["for"][number]): string => {
    if (why.kind === "control") return controls.has(why.id) ? filterName(controls.get(why.id)!) : why.id;
    const item = items.get(why.id);
    return item ? (isSlicer(item) ? slicerName(item) : nameOf(item)) : why.id;
  };
  const made = ({ fields }: EstimatedPart): string =>
    fields
      .slice(0, SHOWN)
      .map((field) => {
        const others = field.for.some((why) => why.kind === "own") ? [] : [...new Set(field.for.map(whose))];
        return `${fieldName(field.field)}: ${values(field.values)}${others.length > 0 ? `, for ${others.join(" and ")}` : ""}.`;
      })
      .join(" ");

  const choices: Part[] = (spec.filters ?? []).map((control) => ({
    list: "filters",
    key: control.id,
    name: filterName(control),
    now: filterLabel(control, chosenIn(state, control), calendar) ?? "All",
    bytes: 0,
    more: false,
    note: adds("control", control.id),
  }));
  const slicers = spec.items.filter(isSlicer);
  for (const key of new Set(slicers.map(selectionKey))) {
    const [slicer] = slicers.filter((item) => selectionKey(item) === key) as [Item];
    const parts = estimate.parts.filter((part) => part.kind === "slicer" && keyOf(part.id) === key);
    choices.push({
      list: "slicers",
      key,
      name: slicerName(slicer),
      now: selectionLabel(slicer, selectedIn(spec, state, slicer), calendar) ?? "All",
      bytes: parts.reduce((sum, part) => sum + part.bytes, 0),
      more: parts.some((part) => part.more),
      note: adds("slicer", key),
    });
  }
  const tiles = estimate.parts
    .filter((part) => part.kind === "tile" && (part.bytes > 0 || part.still === "kept"))
    .map((part): Part => ({ list: "items", key: part.id, name: nameOf(items.get(part.id)!), bytes: part.bytes, more: part.more, note: made(part) }));
  return { choices, tiles };
}

// ---- an admin's decisions -------------------------------------------------------------------

/** True allows, false withholds, null leaves it to the person's role. */
export type Grant = boolean | null;

export interface ExportSettings {
  interactive: boolean;
  maxMb: number;
  /** EXPORT_MAX_MB, which counts until an admin chooses another. */
  defaultMaxMb: number;
  largestMaxMb: number;
  /** PDF and PNG files: FEATURE_STATIC_EXPORT. */
  static: boolean;
}

export interface ExportAccess extends ExportSettings {
  people: { id: string; displayName: string; email: string; role: Me["role"]; isActive: boolean; grant: Grant; may: boolean }[];
  groups: { id: string; name: string; grant: Grant }[];
}

const KEY = ["export-access"];

export const useExportAccess = () => useQuery({ queryKey: KEY, queryFn: () => apiGet<ExportAccess>("/api/export-access") });

export function useSetExportSettings() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (settings: { interactive?: boolean; maxMb?: number | null }) => apiPut<ExportSettings>("/api/export-access/settings", settings),
    onSuccess: () => client.invalidateQueries({ queryKey: KEY }),
  });
}

export function useSetExportGrant() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: { grantee: string; allowed: Grant }) => apiPut<{ grantee: string; allowed: Grant }>("/api/export-access/grants", body),
    onSuccess: () => client.invalidateQueries({ queryKey: KEY }),
  });
}
