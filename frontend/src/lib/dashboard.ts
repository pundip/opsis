// Types and data hooks for dashboards.
import { keepPreviousData, queryOptions, useMutation, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { type Dispatch, type SetStateAction, useEffect, useRef } from "react";
import { CLIENT_ID, apiDelete, apiGet, apiPost, apiPut } from "./api";
import { type RelevantState, isSlicer, relevantState } from "./interactions";
import { url } from "./runtime";
import type { Field, Grain, ModelDetail, Problem, ResultColumn, SemanticQuery } from "./semantic";
import type { ThemeSpec } from "./theme";

export type Axis = "left" | "right";
export type Binding = string | { field: string; grain?: Grain; axis?: Axis };

export interface Position {
  x: number;
  y: number;
  w: number;
  h: number;
}

/** How a phone shows an item, where that is not left to Opsis (lib/phone.ts). */
export interface PhoneOptions {
  hidden?: boolean;
  /** Its place on the page, the lowest first, before every item that has none. */
  order?: number;
  /** Its height, in grid rows. */
  h?: number;
}

/** A tab at the bottom. Every item of a dashboard with pages is on one of them. */
export interface Page {
  id: string;
  title: string;
}

export type SlicerType = "list" | "dropdown" | "tiles" | "between" | "date" | "hierarchy";
export type DateMode = "between" | "relative" | "before" | "after";

/** What a slicer has in `slicer`. Its field, or a hierarchy's levels, are bound to the role `field`. */
export interface SlicerOptions {
  type: SlicerType;
  dateMode?: DateMode;
  multi?: boolean;
  selectAll?: boolean;
  search?: boolean;
  showClear?: boolean;
  orientation?: "horizontal" | "vertical";
  sort?: "asc" | "desc";
  default?: unknown;
  /** The pages it filters: its own (the default), all of them, or some. */
  scope?: "page" | "dashboard" | { pages: string[] };
  /** Slicers with the same name here share one selection. */
  syncGroup?: string;
}

export interface Item {
  id: string;
  visual: string;
  /** Of an imported visual: the version the item was made with. */
  visualVersion?: string;
  title?: string;
  page?: string;
  position: Position;
  phone?: PhoneOptions;
  dataset?: string;
  bindings?: Record<string, Binding[]>;
  filters?: SemanticQuery["filters"];
  segments?: string[];
  sort?: { field: string; dir?: "asc" | "desc" }[];
  limit?: number;
  config?: Record<string, unknown>;
  slicer?: SlicerOptions;
}

/** What an item does when something is selected in another one (Edit interactions). */
export type Reaction = "filter" | "highlight" | "none";

export type FilterType = "select" | "multiSelect" | "dateRange" | "search";

export interface FilterControl {
  id: string;
  type: FilterType;
  field: string;
  label?: string;
  default?: unknown;
  targets?: string[];
}

export interface Spec {
  specVersion: 2;
  title: string;
  description?: string;
  theme?: ThemeSpec;
  pages?: Page[];
  filters?: FilterControl[];
  layout: { columns: number; rowHeight: number };
  items: Item[];
  interactions?: {
    crossFilter?: boolean;
    /** By source item, then by the item that reacts. A pair that is missing filters. */
    matrix?: Record<string, Record<string, Reaction>>;
  };
}

export interface Role {
  kind: "dimension" | "measure" | "any";
  min: number;
  max: number;
  label?: string;
  types?: string[];
  /** Measures in this role may choose the left or right value axis. */
  axis?: boolean;
}

export interface Manifest {
  id: string;
  name: string;
  version: string;
  author?: string;
  description: string;
  roles: Record<string, Role>;
  configSchema: { type: "object"; properties?: Record<string, { default?: unknown }> };
  aiHints?: string;
  defaultSize?: { w: number; h: number };
  minSize?: { w: number; h: number };
  capabilities?: Capability[];
  /** Only an imported visual has this: where its page is, and its icon as a data address.
   * In an exported file the page itself is here. */
  package?: { enabled: boolean; frame: string; icon: string | null; page?: string };
}

/** What a visual can do: `resize` is asking for more height, which imported ones may. */
export type Capability = "crossFilter" | "highlight" | "drill" | "resize";

export const can = (manifest: Pick<Manifest, "capabilities"> | undefined, what: Capability): boolean =>
  manifest?.capabilities?.includes(what) ?? false;

export interface DashboardSummary {
  id: string;
  title: string;
  version: number;
  publishedVersion: number | null;
  hasUnpublishedChanges: boolean;
  ownerName: string | null;
  updatedAt: string;
  canEdit?: boolean;
  access?: "admin" | "owner" | "editor" | "viewer" | null;
}

export interface DashboardDetail extends DashboardSummary {
  source: "draft" | "published";
  spec: Spec;
  canEdit: boolean;
  canPublish: boolean;
  canShare: boolean;
  isOwner: boolean;
  access: "admin" | "owner" | "editor" | "viewer" | null;
  /** For people who may edit: filters and slicers that filter nothing. */
  warnings?: Problem[];
  /** The imported visuals it uses, each in the version it uses. */
  packages: Manifest[];
  /** As what this person may save it: an interactive file, and a PDF or PNG. */
  export: { interactive: boolean; static: boolean };
}

export interface DashboardVersion {
  version: number;
  authorType: string;
  authorName: string;
  message: string | null;
  createdAt: string;
  current: boolean;
  published: boolean;
}

export interface CrossFilter {
  field: string;
  values: (string | number | boolean)[];
  source: string;
  label: string;
}

/** What a viewer has chosen. It lives in the URL (lib/urlState.ts). */
export interface ViewState {
  filters: Record<string, unknown>;
  /** What is selected in each slicer, by sync group or slicer id (lib/slicers.ts). */
  slicers: Record<string, unknown>;
  cross: CrossFilter[];
  grains: Record<string, Grain>;
  page?: string;
}

export const EMPTY_STATE: ViewState = { filters: {}, slicers: {}, cross: [], grains: {} };

/** Takes the next state, or a function of the present one: two changes made close
 * together then both count. */
export type SetViewState = Dispatch<SetStateAction<ViewState>>;

export interface ItemData {
  itemId: string;
  empty?: boolean;
  columns: ResultColumn[];
  rows: unknown[][];
  rowCount: number;
  truncated: boolean;
  rlsBypassed: boolean;
  /** The columns of which a row has several values here, so that the parts add up to more
   * than the total. Left out when no row does. */
  overlap?: string[];
  comparison?: { mode: string; range: { from: string; to: string }; rows: unknown[][] };
  /** The selected part of the same columns, when the item highlights it (Edit interactions). */
  highlight?: { rows: unknown[][]; truncated: boolean };
  query?: SemanticQuery;
}

/** What a slicer offers: its values (below `path` in a hierarchy), or its lowest and highest. */
export interface SlicerOffer {
  kind: "values" | "bounds";
  values?: (string | number | boolean | null)[];
  truncated?: boolean;
  /** The server searched the values. Otherwise the browser does, by their labels. */
  searched?: boolean;
  min?: string | number | null;
  max?: string | number | null;
  label?: string | null;
  grain?: Grain;
  rlsBypassed?: boolean;
}

/** Who row-level security sees when an admin uses View as. */
export type ViewAs = { label: string } & ({ userId: string } | { role: string; attributes: Record<string, unknown> });

export interface FilterOptions {
  values: (string | number | boolean)[];
  truncated: boolean;
}

/** An exported file answers by itself, from the data in it (src/offline). */
export interface Offline {
  item(id: string, state: RelevantState): Promise<ItemData>;
  slicer(asked: SlicerRequest): Promise<SlicerOffer>;
  options(filterId: string): Promise<FilterOptions>;
  /** Whether a tile or a filter stays as it was when the file was made, by its id. A
   * slicer also by what its selection is kept under. */
  fixed(id: string): boolean;
}

export type DataSource =
  | { kind: "draft" | "published"; viewAs?: ViewAs | null }
  | { kind: "inline"; spec: Spec }
  // A public share link: the token is all the API needs.
  | { kind: "link"; token: string }
  | { kind: "file"; file: Offline };

/** Whether something cannot be changed here. Only an exported file has such things. */
export const isFixed = (source: DataSource, id: string): boolean => source.kind === "file" && source.file.fixed(id);

/** How long an answer is good for. What is in a file never changes. */
const freshFor = (source: DataSource, time: number) => (source.kind === "file" ? Infinity : time);

function viewAsBody(source: DataSource): Record<string, unknown> | undefined {
  if ((source.kind !== "draft" && source.kind !== "published") || !source.viewAs) return undefined;
  // The label is for the screen only; the API needs the rest.
  return "userId" in source.viewAs
    ? { userId: source.viewAs.userId }
    : { role: source.viewAs.role, attributes: source.viewAs.attributes };
}

export const bindingField = (binding: Binding) => (typeof binding === "string" ? binding : binding.field);
export const bindingGrain = (binding: Binding) => (typeof binding === "string" ? undefined : binding.grain);
export const bindingAxis = (binding: Binding): Axis => (typeof binding === "string" ? "left" : (binding.axis ?? "left"));

/** Fields bound to a role, in order. */
export function bound(item: Item, role: string): string[] {
  return (item.bindings?.[role] ?? []).map(bindingField);
}

/** The table a visual reads: the one it names, or else that of its measures, or of its
 * first field. The server works it out the same way for the usual case of one table. */
export function tableOf(item: Item, manifest: Manifest | undefined): string | undefined {
  if (item.dataset) return item.dataset;
  const roles = Object.keys(item.bindings ?? {});
  const measures = roles.filter((role) => manifest?.roles[role]?.kind === "measure");
  return [...measures, ...roles].flatMap((role) => bound(item, role))[0]?.split(".")[0];
}

export function newId(prefix: string, taken: Iterable<string>): string {
  const used = new Set(taken);
  for (let n = 1; ; n++) {
    const id = `${prefix}_${n}`;
    if (!used.has(id)) return id;
  }
}

/** Default config values declared in a manifest. */
export function defaultConfig(manifest: Manifest): Record<string, unknown> {
  const config: Record<string, unknown> = {};
  for (const [key, property] of Object.entries(manifest.configSchema.properties ?? {})) {
    if (property.default !== undefined) config[key] = property.default;
  }
  return config;
}

/** The parts of an item that change data. Layout and titles do not. */
function dataPart(item: Item): Partial<Item> {
  const rest: Partial<Item> = { ...item };
  delete rest.position;
  delete rest.phone;
  delete rest.title;
  return rest;
}

/** The parts of a spec that change an item's data, or what a slicer offers. */
function dataFingerprint(spec: Spec, item: Item): string {
  const comparison = (item.config as { comparison?: string } | undefined)?.comparison;
  const slicers = spec.items.filter((other) => isSlicer(other) && other.id !== item.id).map(dataPart);
  return JSON.stringify([{ ...dataPart(item), config: comparison }, spec.filters, slicers, spec.interactions]);
}

/** Every installed version of every imported visual, for the editor. */
export function useVisualPackages() {
  return useQuery({ queryKey: ["visuals", "packages"], queryFn: () => apiGet<Manifest[]>("/api/visuals/packages"), staleTime: 60_000 });
}

export function useSchemas() {
  return useQuery({
    queryKey: ["schemas"],
    queryFn: () => apiGet<Record<string, object>>("/api/schemas"),
    staleTime: Infinity,
  });
}

export function useDashboards() {
  return useQuery({ queryKey: ["dashboards"], queryFn: () => apiGet<DashboardSummary[]>("/api/dashboards") });
}

export function useDashboard(id: string) {
  return useQuery({
    queryKey: ["dashboards", id],
    queryFn: () => apiGet<DashboardDetail>(`/api/dashboards/${id}`),
  });
}

export function useCreateDashboard() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (title: string) => apiPost<DashboardDetail>("/api/dashboards", { title }),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["dashboards"] }),
  });
}

export function useDeleteDashboard() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => apiDelete(`/api/dashboards/${id}`),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["dashboards"] }),
  });
}

function useDashboardMutation<Input>(id: string, run: (input: Input) => Promise<DashboardDetail>) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: run,
    onSuccess: (saved) => {
      client.setQueryData(["dashboards", id], saved);
      void client.invalidateQueries({ queryKey: ["dashboards"], exact: true });
      void client.invalidateQueries({ queryKey: ["dashboard-versions", id] });
      void client.invalidateQueries({ queryKey: ["item-data", id] });
      void client.invalidateQueries({ queryKey: ["slicer-options", id] });
    },
  });
}

export const useSaveDashboard = (id: string) =>
  useDashboardMutation(id, (input: { spec: Spec; baseVersion: number; message?: string }) =>
    apiPut<DashboardDetail>(`/api/dashboards/${id}`, input),
  );

export const usePublishDashboard = (id: string) =>
  useDashboardMutation(id, (publish: boolean) =>
    apiPost<DashboardDetail>(`/api/dashboards/${id}/${publish ? "publish" : "unpublish"}`),
  );

export const useRestoreDashboard = (id: string) =>
  useDashboardMutation(id, (version: number) =>
    apiPost<DashboardDetail>(`/api/dashboards/${id}/versions/${version}/restore`),
  );

/** A change to a dashboard made somewhere else: another tab, another person, or the assistant. */
export interface DashboardEvent {
  kind: "hello" | "version_created" | "published";
  version: number;
  publishedVersion?: number | null;
  authorType?: "user" | "agent" | "system";
  authorName?: string;
  message?: string | null;
}

/**
 * Listen to a dashboard's live event stream while the editor is open.
 * Events caused by this tab are dropped. The browser reconnects by itself, and
 * the first event after each connect ("hello") carries the current version so
 * nothing is missed in between.
 */
export function useDashboardEvents(id: string, onEvent: (event: DashboardEvent) => void): void {
  const handler = useRef(onEvent);
  useEffect(() => {
    handler.current = onEvent;
  });
  useEffect(() => {
    if (typeof EventSource === "undefined") return;
    const source = new EventSource(url(`/api/dashboards/${id}/events`));
    const listen = (kind: DashboardEvent["kind"]) =>
      source.addEventListener(kind, (message) => {
        try {
          const data = JSON.parse((message as MessageEvent<string>).data) as DashboardEvent & { clientId?: string | null };
          if (data.clientId && data.clientId === CLIENT_ID) return;
          handler.current({ ...data, kind });
        } catch {
          // A malformed event is ignored; the next one corrects the state.
        }
      });
    listen("hello");
    listen("version_created");
    listen("published");
    return () => source.close();
  }, [id]);
}

export function useDashboardVersions(id: string) {
  return useQuery({
    queryKey: ["dashboard-versions", id],
    queryFn: () => apiGet<DashboardVersion[]>(`/api/dashboards/${id}/versions`),
  });
}

export function useDashboardVersion(id: string, version: number | null) {
  return useQuery({
    queryKey: ["dashboard-versions", id, version],
    queryFn: () => apiGet<{ version: number; spec: Spec; packages: Manifest[] }>(`/api/dashboards/${id}/versions/${version}`),
    enabled: version !== null,
    staleTime: Infinity,
  });
}

export function useValidateSpec() {
  return useMutation({
    mutationFn: (spec: unknown) =>
      apiPost<{
        valid: boolean;
        problems: Problem[];
        warnings: Problem[];
        /** The same dashboard in the current format: what to save. */
        spec: Spec | null;
      }>("/api/dashboards/validate", { spec }),
  });
}

/** How each item reacts to a selection in another: what Edit interactions says, or
 * "unrelated" when the model relates the source's field to nothing the item shows. */
export type Effects = Record<string, Record<string, Reaction | "unrelated">>;

export function useEffects(spec: Spec, enabled: boolean) {
  return useQuery({
    queryKey: ["dashboard-effects", JSON.stringify([spec.items.map(dataPart), spec.interactions])],
    queryFn: () => apiPost<{ effects: Effects }>("/api/dashboards/interactions", { spec }),
    enabled,
    placeholderData: keepPreviousData,
    retry: false,
    staleTime: 30_000,
  });
}

export function useItemData(dashboardId: string, item: Item, spec: Spec, source: DataSource, state: ViewState, { enabled = true } = {}) {
  const relevant = relevantState(spec, item, state);
  const key = source.kind === "inline" ? dataFingerprint(spec, item) : source.kind;
  const viewAs = viewAsBody(source);
  return useQuery({
    queryKey: ["item-data", dashboardId, item.id, key, JSON.stringify(relevant), JSON.stringify(viewAs ?? null)],
    queryFn: () => {
      if (source.kind === "file") return source.file.item(item.id, relevant);
      if (source.kind === "link") return apiPost<ItemData>(`/api/public/links/${source.token}/data`, { itemId: item.id, state: relevant });
      return apiPost<ItemData>(`/api/dashboards/${dashboardId}/data`, {
        itemId: item.id,
        source: source.kind,
        spec: source.kind === "inline" ? source.spec : undefined,
        state: relevant,
        viewAs,
      });
    },
    enabled,
    placeholderData: keepPreviousData,
    retry: false,
    staleTime: freshFor(source, 30_000),
  });
}

export function useFilterOptions(dashboardId: string, filter: FilterControl, source: DataSource, enabled: boolean) {
  return useQuery({
    queryKey: ["filter-options", dashboardId, filter.id, filter.field, source.kind, JSON.stringify(viewAsBody(source) ?? null)],
    queryFn: () => {
      if (source.kind === "file") return source.file.options(filter.id);
      if (source.kind === "link") return apiPost<FilterOptions>(`/api/public/links/${source.token}/filter-options`, { filterId: filter.id });
      return apiPost<FilterOptions>(`/api/dashboards/${dashboardId}/filter-options`, {
        filterId: filter.id,
        source: source.kind,
        spec: source.kind === "inline" ? source.spec : undefined,
        viewAs: viewAsBody(source),
      });
    },
    enabled,
    retry: false,
    staleTime: freshFor(source, 60_000),
  });
}

interface OfferRequest {
  /** A value of each level above, for a hierarchy. */
  path?: unknown[];
  search?: string;
}
export interface SlicerRequest {
  slicerId: string;
  path: unknown[];
  search?: string;
  state: RelevantState;
}

/** The request for what a slicer offers, narrowed by the filter bar and the other slicers. */
export function slicerOffer(
  dashboardId: string,
  item: Item,
  spec: Spec,
  source: DataSource,
  state: ViewState,
  { path = [], search = "" }: OfferRequest = {},
) {
  const key = source.kind === "inline" ? dataFingerprint(spec, item) : source.kind;
  const viewAs = viewAsBody(source);
  const asked: SlicerRequest = { slicerId: item.id, path, search: search || undefined, state: relevantState(spec, item, state) };
  return queryOptions({
    queryKey: ["slicer-options", dashboardId, item.id, key, JSON.stringify(asked), JSON.stringify(viewAs ?? null)],
    queryFn: () => {
      if (source.kind === "file") return source.file.slicer(asked);
      if (source.kind === "link") return apiPost<SlicerOffer>(`/api/public/links/${source.token}/slicer-options`, asked);
      return apiPost<SlicerOffer>(`/api/dashboards/${dashboardId}/slicer-options`, {
        ...asked,
        source: source.kind,
        spec: source.kind === "inline" ? source.spec : undefined,
        viewAs,
      });
    },
    retry: false,
    staleTime: freshFor(source, 30_000),
  });
}

export function useSlicerOffer(
  dashboardId: string,
  item: Item,
  spec: Spec,
  source: DataSource,
  state: ViewState,
  { enabled = true, ...request }: OfferRequest & { enabled?: boolean } = {},
) {
  return useQuery({ ...slicerOffer(dashboardId, item, spec, source, state, request), enabled, placeholderData: keepPreviousData });
}

/** Model fields for several datasets at once (the editor's field pickers). */
export function useFieldsFor(datasets: string[]): Record<string, Field[]> {
  const results = useQueries({
    queries: datasets.map((dataset) => ({
      queryKey: ["models", dataset],
      queryFn: () => apiGet<ModelDetail>(`/api/models/${dataset}`),
      staleTime: 60_000,
    })),
  });
  const fields: Record<string, Field[]> = {};
  datasets.forEach((dataset, index) => {
    fields[dataset] = results[index]?.data?.fields ?? [];
  });
  return fields;
}
