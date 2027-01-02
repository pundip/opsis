// The workspace model (V2): one model for the workspace, with its tables, the
// relationships between them and the Model view's layout. Types and data hooks.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiGet, apiPatch, apiPost, apiPut } from "./api";
import type { ModelWarning, Problem } from "./semantic";

export interface RelationshipEnd {
  table: string;
  columns: string[];
}

/** `from` is the many side and `to` the one side. In a many-to-many relationship both repeat,
 * and filters on `to` filter `from`. */
export interface Relationship {
  from: RelationshipEnd;
  to: RelationshipEnd;
  cardinality?: "many_to_one" | "one_to_one" | "many_to_many";
  crossFilter?: "single" | "both";
  securityFilter?: "single" | "both";
  active?: boolean;
  joinType?: "left" | "inner";
  description?: string;
}

/** A relationship with every setting written out (the description stays optional). */
export type FullRelationship = Required<Omit<Relationship, "description">> & { description?: string };

export const DATA_CATEGORIES = [
  "date",
  "currency",
  "postcode",
  "country",
  "state",
  "city",
  "address",
  "latitude",
  "longitude",
  "url",
  "email",
] as const;

export interface DimensionEntry {
  column?: string;
  expr?: string;
  type?: "string" | "number" | "boolean" | "time";
  label?: string;
  description?: string;
  hidden?: boolean;
  format?: string;
  dataCategory?: (typeof DATA_CATEGORIES)[number];
  [key: string]: unknown;
}

export interface MeasureEntry {
  agg?: "sum" | "count" | "count_distinct" | "avg" | "min" | "max";
  column?: string;
  expr?: string;
  filter?: string;
  format?: string;
  label?: string;
  description?: string;
  hidden?: boolean;
  relationship?: string;
  [key: string]: unknown;
}

export interface TableEntry {
  source?: { dataset: string };
  label?: string;
  description?: string;
  hidden?: boolean;
  dateTable?: { column: string };
  dimensions?: Record<string, DimensionEntry>;
  measures?: Record<string, MeasureEntry>;
  [key: string]: unknown;
}

export interface WorkspaceDocument {
  modelVersion: 2;
  label?: string;
  description?: string;
  tables: Record<string, TableEntry>;
  relationships: Record<string, Relationship>;
}

export interface TableInfo {
  name: string;
  datasetId?: string;
  label: string;
  hasData: boolean;
  restricted: boolean;
  primaryKey: string[];
  columns: { name: string; type: string }[];
  rowCount: number | null;
  generated: boolean;
  /** A source dataset's table, or a transform's. */
  kind?: "source" | "transform";
  /** A transform's table: each rule of what it reads, carried onto its columns or why not (R3, R4). */
  inheritance?: InheritanceNote[];
}

export interface InheritanceNote {
  input: string;
  rule: string;
  roles: string[];
  /** The table whose own rule it is (it may reach the input through a relationship). */
  via: string | null;
  /** One mapping of the rule's columns to the table's for each time the input is read. */
  carriedTo: Record<string, string>[] | null;
  reason: string | null;
  /** Rules of this table (by index) that take its place and count. */
  replacedBy: number[];
  /** Rules of this table that replaced it before the input's rules changed: confirm them again. */
  staleReplacements: number[];
}

/** A row-level security rule as the model stores it. */
export interface RlsEntry {
  filter: string;
  /** Empty: viewers and editors. */
  applies_to_roles?: string[];
  replaces?: { table: string; rulesHash?: string };
}

export interface ReplacementCheck {
  table: string;
  replaces: string;
  people: {
    who: string;
    fromInputs?: number;
    withReplacement?: number;
    notFromInputs?: number;
    more?: boolean;
    error?: string;
  }[];
  /** Who would see rows of the transform they cannot see in what it reads. */
  wider: string[];
  /** People with attributes past the most that are checked. */
  peopleNotChecked: number;
}

/** Whether a rule that replaces an input's rules would show anyone more than they may see. */
export function useReplacementCheck() {
  return useMutation({
    mutationFn: (input: { table: string; rule: RlsEntry }) =>
      apiPost<ReplacementCheck>("/api/model/replacement-check", input),
  });
}

export interface Position {
  x: number;
  y: number;
}

export interface Placement extends Position {
  collapsed?: boolean;
}

export interface Layout {
  tables?: Record<string, Placement>;
  zoom?: number;
}

export interface WorkspaceModel {
  version: number;
  document: WorkspaceDocument;
  yaml: string;
  layout: Layout;
  tables: TableInfo[];
  problems: Problem[];
  warnings: ModelWarning[];
  updatedAt: string | null;
}

export interface PatchOp {
  op: "add" | "remove" | "replace";
  path: string;
  value?: unknown;
}

export interface KeySide {
  table: string;
  columns: string[];
  rows: number;
  emptyKeys: number;
  distinctKeys: number;
  unique: boolean;
}

export interface KeyCheck {
  id: string;
  relationship: FullRelationship;
  swapped: boolean;
  confidence: number;
  evidence: string[];
  warnings: { code: string; message: string }[];
  keys: { from: KeySide; to: KeySide };
  overlap: { sampled: number; matched: number; share: number } | null;
  inactiveBecause?: string;
  note: string;
}

export interface Proposal {
  id: string;
  relationship: FullRelationship;
  confidence: number;
  evidence: string[];
  inactiveBecause?: string;
}

export interface Suggestions {
  proposals: Proposal[];
  pairsChecked: number;
  note: string;
}

export interface DateTableResult {
  dataset: { id: string; name: string; label: string };
  connection: { id: string; name: string };
  table: string;
  start: string;
  end: string;
  rows: number | null;
  version: number;
  proposals: Proposal[];
  note: string;
}

export interface Validation {
  valid: boolean;
  problems: Problem[];
  existing: Problem[];
  warnings: ModelWarning[];
}

export interface VersionEntry {
  version: number;
  authorType: "user" | "agent" | "system";
  authorName: string;
  message: string | null;
  createdAt: string;
  current: boolean;
}

export interface VersionDiff {
  from: number;
  to: number;
  tables: string[];
  relationships: string[];
  ops: PatchOp[];
}

export const MODEL_KEY = ["workspace-model"] as const;

/** Every view of the model reads the stored model: after a change they read it again. */
function useSaved() {
  const client = useQueryClient();
  return (saved: WorkspaceModel) => {
    client.setQueryData(MODEL_KEY, saved);
    void client.invalidateQueries({ queryKey: ["models"] });
    void client.invalidateQueries({ queryKey: ["model-versions"] });
    void client.invalidateQueries({ queryKey: ["workspace-model-versions"] });
  };
}

export function useWorkspaceModel() {
  return useQuery({ queryKey: MODEL_KEY, queryFn: () => apiGet<WorkspaceModel>("/api/model") });
}

export function usePatchModel() {
  const saved = useSaved();
  return useMutation({
    mutationFn: (input: { ops: PatchOp[]; baseVersion: number; message?: string }) =>
      apiPatch<WorkspaceModel>("/api/model", input),
    onSuccess: saved,
  });
}

export function usePutModel() {
  const saved = useSaved();
  return useMutation({
    mutationFn: (input: { yaml: string; baseVersion: number; message?: string }) =>
      apiPut<WorkspaceModel>("/api/model", input),
    onSuccess: saved,
  });
}

export function useValidateModel() {
  return useMutation({
    mutationFn: (input: { yaml?: string; ops?: PatchOp[]; baseVersion?: number }) =>
      apiPost<Validation>("/api/model/validate", input),
  });
}

export function useSaveLayout() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (layout: Layout) => apiPut<{ layout: Layout }>("/api/model/layout", { layout }),
    onSuccess: (result) =>
      client.setQueryData<WorkspaceModel>(MODEL_KEY, (old) => old && { ...old, layout: result.layout }),
  });
}

export function useModelVersions(enabled: boolean) {
  return useQuery({
    queryKey: ["workspace-model-versions"],
    queryFn: () => apiGet<VersionEntry[]>("/api/model/versions"),
    enabled,
  });
}

export function useModelDiff(first: number, second: number | null) {
  return useQuery({
    queryKey: ["workspace-model-diff", first, second],
    queryFn: () => apiGet<VersionDiff>(`/api/model/diff?first=${first}&second=${second}`),
    enabled: second !== null,
  });
}

export function useRestoreVersion() {
  const saved = useSaved();
  return useMutation({
    mutationFn: (version: number) => apiPost<WorkspaceModel>(`/api/model/versions/${version}/restore`),
    onSuccess: saved,
  });
}

export function useKeyCheck() {
  return useMutation({
    mutationFn: (pair: { from: RelationshipEnd; to: RelationshipEnd }) =>
      apiPost<KeyCheck>("/api/model/key-check", pair),
  });
}

export function useSuggestions() {
  return useMutation({
    mutationFn: (tables?: string[]) => apiPost<Suggestions>("/api/model/suggestions", { tables }),
  });
}

export function useGenerateDateTable() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (input: { name?: string; label?: string; start?: string }) =>
      apiPost<DateTableResult>("/api/model/date-table", input),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: MODEL_KEY });
      void client.invalidateQueries({ queryKey: ["models"] });
      void client.invalidateQueries({ queryKey: ["datasets"] });
      void client.invalidateQueries({ queryKey: ["connections"] });
      void client.invalidateQueries({ queryKey: ["workspace-model-versions"] });
    },
  });
}

/** A JSON Pointer token: "~" and "/" escaped (RFC 6901). */
export function pointer(...parts: string[]): string {
  return parts.map((part) => `/${part.replaceAll("~", "~0").replaceAll("/", "~1")}`).join("");
}

/** A relationship with every property written out, as the server stores it. */
export function complete(rel: Relationship): FullRelationship {
  return {
    ...rel,
    from: rel.from,
    to: rel.to,
    cardinality: rel.cardinality ?? "many_to_one",
    crossFilter: rel.crossFilter ?? "single",
    securityFilter: rel.securityFilter ?? "single",
    active: rel.active ?? true,
    joinType: rel.joinType ?? "left",
  };
}

export const CARDINALITIES: Record<FullRelationship["cardinality"], string> = {
  many_to_one: "many to one",
  one_to_one: "one to one",
  many_to_many: "many to many",
};

export function describeRelationship(rel: Relationship): string {
  return `${rel.from.table} (${rel.from.columns.join(", ")}) to ${rel.to.table} (${rel.to.columns.join(", ")})`;
}

// ---- changes the assistant proposes (agreed at the V2 review) -------------------------

/** A model change the assistant proposed. Nothing changes until the person applies
 * it; it is then saved as a model version authored by the assistant. */
export interface ModelProposal {
  id: string;
  status: "pending" | "applied" | "discarded";
  summary: string;
  baseVersion: number;
  modelVersion: number;
  appliedVersion: number | null;
  createdAt: string | null;
  decidedAt: string | null;
  problems: Problem[];
  warnings: ModelWarning[];
  canApply: boolean;
  changes: { tables: string[]; relationships: string[]; ops: PatchOp[] };
}

export function useModelProposal(id: string) {
  return useQuery({
    queryKey: ["model-proposal", id],
    queryFn: () => apiGet<ModelProposal>(`/api/model/proposals/${encodeURIComponent(id)}`),
  });
}

export function useDecideProposal(id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (decision: "apply" | "discard") =>
      apiPost<ModelProposal>(`/api/model/proposals/${encodeURIComponent(id)}/${decision}`),
    onSuccess: (proposal) => {
      client.setQueryData(["model-proposal", id], proposal);
      if (proposal.status === "applied") {
        void client.invalidateQueries({ queryKey: MODEL_KEY });
        void client.invalidateQueries({ queryKey: ["models"] });
        void client.invalidateQueries({ queryKey: ["model-versions"] });
        void client.invalidateQueries({ queryKey: ["workspace-model-versions"] });
      }
    },
    // A refusal (someone saved the same place first) shows the proposal as it is now.
    onError: () => void client.invalidateQueries({ queryKey: ["model-proposal", id] }),
  });
}
