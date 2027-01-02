// Transforms, SQL Lab, the Table view and lineage (V3): types, data hooks, the agent's
// SQL stream, and the small pure helpers the pages share (tested in transforms.test.ts).
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiDelete, apiGet, apiPost, apiPut, errorOf, writeHeaders } from "./api";
import { type ColumnType, type Dataset, type EmptiedColumn, type Job, type TypeSuggestion, isActive } from "./data";
import { url } from "./runtime";

// ---- transforms ----------------------------------------------------------------------

export type QuickActionType =
  | "rename" | "change_type" | "hide" | "remove" | "split" | "trim" | "replace_values" | "fill_nulls";

export interface TransformStep {
  id: string;
  name: string;
  sql: string;
  /** A switched-off step is skipped: the next step's prev is the step before it. */
  enabled?: boolean;
  /** Set when a quick action wrote the step. Editing its SQL drops it. */
  action?: { type: QuickActionType; [key: string]: unknown };
}

export interface TransformDefinition {
  name: string;
  label?: string;
  description?: string;
  mode: "steps" | "query";
  steps?: TransformStep[];
  query?: string;
  build?: { timeoutSeconds?: number; memoryLimitMb?: number };
}

/** Why SQL did not run: a gate's refusal, a binder or parser error, a limit. */
export interface StepError {
  kind: string;
  title: string;
  message: string;
  line: number | null;
  column: number | null;
  /** The message cannot quote a value from a row. */
  dataFree: boolean;
  step?: number;
  stepId?: string;
  stepName?: string;
  sql?: string;
  /** The details are not shown to you: they could quote rows you may not see. */
  hidden?: boolean;
}

export interface VersionEntry {
  version: number;
  authorType: "user" | "agent" | "system";
  author: string | null;
  message: string | null;
  inputs: string[];
  createdAt: string;
}

export interface Transform extends Dataset {
  definition: TransformDefinition | null;
  version: number | null;
  versionEntry: VersionEntry | null;
  /** The version the data was built from, null before the first build. */
  builtVersion: number | null;
  builtInputs: Record<string, string | null>;
  /** Columns whose type the build changed so Parquet could hold them. */
  converted: string[];
  inputs: string[];
  /** Transforms that read this one. */
  readBy: string[];
  inheritanceWaived: boolean;
}

/** What happens after a save: the build queued, the step that does not bind, or the
 * inputs that have no data yet. */
export interface SaveNext {
  problem: StepError | null;
  waiting: string[];
  job: Job | null;
}

export type SavedTransform = Transform & { next: SaveNext };

export interface StepPreview {
  step?: { index: number; id: string; name: string };
  columns?: { name: string; type: ColumnType }[];
  rows?: unknown[][];
  rowCount?: number | null;
  truncated?: boolean;
  elapsedMs?: number;
  error: StepError | null;
  /** Your row-level security applied to the inputs. */
  rlsApplied?: boolean;
  rlsBypassed?: boolean;
  limit?: number;
}

export interface StepChange {
  step?: string;
  name?: string;
  change: "added" | "changed" | "removed" | "reordered";
  fields?: string[];
  field?: string;
  before?: string;
  after?: string;
  order?: string[];
}

export interface BuildFailure extends StepError {
  hidden?: boolean;
}

export const BUILD_JOB = "transform.build";

export const isTransform = (dataset: Pick<Dataset, "kind"> | undefined | null) => dataset?.kind === "transform";

export function useTransforms() {
  return useQuery({ queryKey: ["transforms"], queryFn: () => apiGet<Dataset[]>("/api/transforms") });
}

export function useTransform(id: string | null) {
  return useQuery({
    queryKey: ["transforms", id],
    queryFn: () => apiGet<Transform>(`/api/transforms/${id}`),
    enabled: Boolean(id),
    refetchInterval: (query) => (isActive(query.state.data?.lastJob) ? 1500 : false),
  });
}

function useTransformSaved() {
  const client = useQueryClient();
  return (saved: Transform) => {
    client.setQueryData(["transforms", saved.id], saved);
    void client.invalidateQueries({ queryKey: ["transforms"] });
    void client.invalidateQueries({ queryKey: ["datasets"] });
    void client.invalidateQueries({ queryKey: ["jobs"] });
    void client.invalidateQueries({ queryKey: ["lineage"] });
  };
}

export function useSaveTransform(id: string | null) {
  const saved = useTransformSaved();
  return useMutation({
    mutationFn: (input: { definition: TransformDefinition; baseVersion: number | null; message?: string }) =>
      id
        ? apiPut<SavedTransform>(`/api/transforms/${id}`, {
            definition: input.definition,
            baseVersion: input.baseVersion ?? 0,
            message: input.message || undefined,
          })
        : apiPost<SavedTransform>("/api/transforms", { definition: input.definition, message: input.message || undefined }),
    onSuccess: saved,
  });
}

export function useBuildTransform(id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => apiPost<SaveNext>(`/api/transforms/${id}/build`),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["transforms", id] });
      void client.invalidateQueries({ queryKey: ["jobs"] });
    },
  });
}

export function useDeleteTransform() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => apiDelete(`/api/transforms/${id}`),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["transforms"] });
      void client.invalidateQueries({ queryKey: ["datasets"] });
      void client.invalidateQueries({ queryKey: ["lineage"] });
    },
  });
}

export function useTransformVersions(id: string | null, version: number | null) {
  return useQuery({
    queryKey: ["transforms", id, "versions", version],
    queryFn: () => apiGet<VersionEntry[]>(`/api/transforms/${id}/versions`),
    enabled: Boolean(id),
  });
}

export function useTransformDiff(id: string, from: number | null, to: number | null) {
  return useQuery({
    queryKey: ["transforms", id, "diff", from, to],
    queryFn: () => apiGet<{ from: number; to: number; changes: StepChange[] }>(`/api/transforms/${id}/diff?from=${from}&to=${to}`),
    enabled: from !== null && to !== null,
  });
}

export function useRestoreTransform(id: string) {
  const saved = useTransformSaved();
  return useMutation({
    mutationFn: (version: number) => apiPost<SavedTransform>(`/api/transforms/${id}/versions/${version}/restore`),
    onSuccess: saved,
  });
}

export function usePreviewStep() {
  return useMutation({
    mutationFn: (input: { definition: TransformDefinition; stepId: string | null }) =>
      apiPost<StepPreview>("/api/transforms/preview", { definition: input.definition, stepId: input.stepId }),
  });
}

export interface QuickAction {
  type: QuickActionType;
  [key: string]: unknown;
}

/** The step a quick action writes, as readable SQL over prev. */
export function quickStep(columns: { name: string; type: string }[], action: QuickAction, stepIds: string[]) {
  return apiPost<TransformStep>("/api/transforms/quick-step", { columns, action, stepIds });
}

export function useSetInheritance(id: string) {
  const saved = useTransformSaved();
  const client = useQueryClient();
  return useMutation({
    mutationFn: (waived: boolean) => apiPut<Transform>(`/api/transforms/${id}/inheritance`, { waived }),
    onSuccess: (found) => {
      saved(found);
      void client.invalidateQueries({ queryKey: ["dataset-access", id] });
    },
  });
}

// ---- SQL Lab -------------------------------------------------------------------------

export interface SchemaTable {
  name: string;
  label: string;
  kind: "source" | "transform";
  hasData: boolean;
  /** SQL can read what its loads brought, as raw.<name>. */
  raw?: boolean;
  /** SQL can read the versions that are kept, as history.<name>. */
  history?: boolean;
  columns: { name: string; type: string }[];
}

export interface HistoryEntry {
  id: string;
  sql: string;
  rowCount: number | null;
  elapsedMs: number | null;
  error: string | null;
  ranAt: string;
}

export function useSqlSchema(enabled = true) {
  return useQuery({ queryKey: ["sql-lab", "schema"], queryFn: () => apiGet<SchemaTable[]>("/api/sql-lab/schema"), enabled });
}

export function useSqlHistory() {
  return useQuery({ queryKey: ["sql-lab", "history"], queryFn: () => apiGet<HistoryEntry[]>("/api/sql-lab/history") });
}

export function useRunSql() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (sql: string) => apiPost<StepPreview>("/api/sql-lab/run", { sql }),
    onSettled: () => void client.invalidateQueries({ queryKey: ["sql-lab", "history"] }),
  });
}

export function useForgetHistory() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: string | null) => apiDelete(id ? `/api/sql-lab/history/${id}` : "/api/sql-lab/history"),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["sql-lab", "history"] }),
  });
}

export function useSaveQueryAsTransform() {
  const saved = useTransformSaved();
  return useMutation({
    mutationFn: (input: { name: string; label?: string; sql: string }) =>
      apiPost<SavedTransform>("/api/sql-lab/save", { ...input, label: input.label || undefined }),
    onSuccess: saved,
  });
}

/** The tables to suggest while typing SQL: from SQL Lab's schema, or the datasets list. */
export function schemaFromDatasets(datasets: Dataset[]): SchemaTable[] {
  return datasets.map((dataset) => ({
    name: dataset.name,
    label: dataset.label,
    kind: dataset.kind === "transform" ? "transform" : "source",
    hasData: dataset.snapshot !== null,
    columns: (dataset.snapshot?.columns ?? []).map((column) => ({ name: column.name, type: column.type })),
  }));
}

// ---- the Table view ------------------------------------------------------------------

export type FilterOp = "eq" | "ne" | "contains" | "starts" | "gt" | "gte" | "lt" | "lte" | "null" | "notnull" | "in";

export interface RowFilter {
  column: string;
  op: FilterOp;
  value?: unknown;
  values?: unknown[];
}

export interface RowsQuery {
  sort: { column: string; desc: boolean }[];
  filters: RowFilter[];
  search: string;
}

export interface RowsPage {
  columns: { name: string; type: ColumnType }[];
  rows: unknown[][];
  offset: number;
  limit: number;
  rowCount: number;
  rlsApplied: boolean;
}

export const PAGE_ROWS = 200;

/** `version`: an earlier version of the table. */
export function rowsPage(datasetId: string, query: RowsQuery, page: number, version?: string) {
  return apiPost<RowsPage>(`/api/datasets/${datasetId}/rows`, {
    offset: page * PAGE_ROWS,
    limit: PAGE_ROWS,
    sort: query.sort,
    filters: query.filters,
    search: query.search || undefined,
    version,
  });
}

export interface ColumnProfile {
  column: string;
  type: ColumnType;
  rows: number;
  nulls: number;
  distinctValues: number;
  min: unknown;
  max: unknown;
  mostCommon: { value: unknown; rows: number }[];
  distribution: { from: unknown; to: unknown; rows: number }[];
  rlsApplied: boolean;
  dataQuality?: { emptied: EmptiedColumn[]; suggestions: TypeSuggestion[] };
}

export function useColumnProfile(datasetId: string, column: string | null, snapshotId: string | undefined) {
  return useQuery({
    queryKey: ["datasets", datasetId, "profile", column, snapshotId],
    queryFn: () => apiGet<ColumnProfile>(`/api/datasets/${datasetId}/profile/${encodeURIComponent(column ?? "")}`),
    enabled: column !== null,
    placeholderData: keepPreviousData,
    retry: false,
  });
}

const NUMERIC = new Set(["integer", "float", "decimal"]);
const ORDERED = new Set(["integer", "float", "decimal", "date", "timestamp"]);
const OPERATORS: [string, FilterOp][] = [
  [">=", "gte"],
  ["<=", "lte"],
  ["!=", "ne"],
  ["<>", "ne"],
  [">", "gt"],
  ["<", "lt"],
  ["=", "eq"],
];

export const isNumeric = (type: string | undefined) => NUMERIC.has(type ?? "");

/**
 * What a column's filter box means. Text: the value is contained in the column ("=x" is
 * exactly x, "^x" starts with x). Numbers and dates: "=", "!=", ">", ">=", "<" and "<="
 * before a value, or the value alone for equal. Any type: "empty" or "not empty".
 * Returns null for an empty box and a message for one that cannot be read.
 */
export function parseFilter(text: string, column: string, type: string): RowFilter | { error: string } | null {
  const raw = text.trim();
  if (!raw) return null;
  const lower = raw.toLowerCase();
  if (lower === "empty" || lower === "null") return { column, op: "null" };
  if (lower === "not empty" || lower === "not null" || lower === "!empty") return { column, op: "notnull" };
  const found = OPERATORS.find(([symbol]) => raw.startsWith(symbol));
  const op = found?.[1];
  const value = found ? raw.slice(found[0].length).trim() : raw;
  if (type === "boolean") {
    const truth = ["true", "yes", "1"].includes(value.toLowerCase())
      ? true
      : ["false", "no", "0"].includes(value.toLowerCase())
        ? false
        : null;
    if (truth === null) return { error: "Type true or false." };
    return { column, op: op === "ne" ? "ne" : "eq", value: truth };
  }
  if (ORDERED.has(type)) {
    if (!value) return { error: "Type a value after the comparison." };
    if (NUMERIC.has(type) && !Number.isFinite(Number(value))) return { error: "Type a number, for example >100." };
    return { column, op: op ?? "eq", value: NUMERIC.has(type) ? Number(value) : value };
  }
  if (raw.startsWith("^")) return raw.length > 1 ? { column, op: "starts", value: raw.slice(1) } : null;
  if (op === "eq" || op === "ne") return { column, op, value };
  return { column, op: "contains", value: raw };
}

// ---- lineage -------------------------------------------------------------------------

export type LineageKind = "connection" | "source" | "transform" | "table" | "dashboard";

/** What each kind of node is called. Here, not beside the layout, so that the Lineage
 * page does not bring dagre into the main bundle. */
export const KIND_LABELS: Record<LineageKind, string> = {
  connection: "Connection",
  source: "Dataset",
  transform: "Transform",
  table: "Model table",
  dashboard: "Dashboard",
};

export interface LineageNode {
  id: string;
  kind: LineageKind;
  name: string;
  label: string;
  datasetId?: string;
  dashboardId?: string;
  hasData?: boolean;
  connectorId?: string;
}

export interface Lineage {
  nodes: LineageNode[];
  edges: { from: string; to: string }[];
}

export function useLineage() {
  return useQuery({ queryKey: ["lineage"], queryFn: () => apiGet<Lineage>("/api/lineage") });
}

export interface LineageOf {
  name: string;
  kind: string;
  reads: string[];
  readBy: string[];
  dashboards: { id: string; title: string }[];
}

export function useLineageOf(name: string | null) {
  return useQuery({
    queryKey: ["lineage", name],
    queryFn: () => apiGet<LineageOf>(`/api/lineage/${encodeURIComponent(name ?? "")}`),
    enabled: Boolean(name),
  });
}

// ---- the agent writes, fixes and explains SQL ------------------------------------------

export interface AgentTry {
  tool: "try_sql";
  ok: boolean;
  sql: string;
  error: { title?: string; message?: string; line?: number; column?: number } | null;
  ms: number;
}

export interface AgentDone {
  outcome: string;
  proposal: { sql: string; explanation: string } | null;
  answer: string | null;
  preview: StepPreview | null;
  tries: number;
  message: string | null;
}

export interface AgentAsk {
  where: "sql_lab" | "transform";
  request: string;
  sql?: string;
  error?: { message: string; line: number | null; column: number | null } | null;
  explain?: boolean;
  definition?: TransformDefinition;
  stepId?: string;
}

/** Ask the agent about SQL and report its tries and its answer. Nothing is saved. */
export async function askAboutSql(
  body: AgentAsk,
  onTry: (step: AgentTry) => void,
  signal?: AbortSignal,
): Promise<AgentDone | null> {
  const response = await fetch(url("/api/assistant/sql"), {
    method: "POST",
    headers: { Accept: "text/event-stream", "Content-Type": "application/json", ...writeHeaders() },
    body: JSON.stringify(body),
    credentials: "same-origin",
    signal,
  });
  if (!response.ok || !response.body) throw await errorOf(response);
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  let done: AgentDone | null = null;
  for (;;) {
    const { value, done: ended } = await reader.read();
    if (ended) break;
    buffer += value.replace(/\r\n/g, "\n");
    let end = buffer.indexOf("\n\n");
    while (end >= 0) {
      const event = sseEvent(buffer.slice(0, end));
      buffer = buffer.slice(end + 2);
      if (event?.event === "step") onTry(event.data as AgentTry);
      if (event?.event === "done") done = event.data as AgentDone;
      end = buffer.indexOf("\n\n");
    }
  }
  return done;
}

/** One server-sent event from the text between two blank lines (comments skipped). */
export function sseEvent(chunk: string): { event: string; data: unknown } | null {
  let event = "message";
  const data: string[] = [];
  for (const line of chunk.split("\n")) {
    if (line.startsWith(":")) continue;
    if (line.startsWith("event:")) event = line.slice(6).trim();
    else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
  }
  if (data.length === 0) return null;
  return { event, data: JSON.parse(data.join("\n")) };
}

// ---- steps -----------------------------------------------------------------------------

const STEP_ID = /^[a-z][a-z0-9_]{0,39}$/;
export const IDENTIFIER = /^[a-z_][a-z0-9_]{0,62}$/;

/** A step id not yet taken, from a hint such as an action's type (as the server makes them). */
export function newStepId(existing: Iterable<string>, base: string): string {
  const taken = new Set(existing);
  let stem = base.toLowerCase().replace(/[^a-z0-9_]+/g, "_").replace(/^_+|_+$/g, "") || "step";
  if (!/^[a-z]/.test(stem)) stem = `s_${stem}`;
  stem = stem.slice(0, 36);
  let candidate = stem;
  for (let n = 2; taken.has(candidate); n += 1) candidate = `${stem}_${n}`;
  return STEP_ID.test(candidate) ? candidate : `step_${taken.size + 1}`;
}

/** The steps of a definition; one query is shown as one step called "query". */
export function stepsOf(definition: TransformDefinition): TransformStep[] {
  if (definition.mode === "query") return [{ id: "query", name: "Query", sql: definition.query ?? "" }];
  return definition.steps ?? [];
}

/** The definition with its steps replaced (one query mode keeps one query). */
export function withSteps(definition: TransformDefinition, steps: TransformStep[]): TransformDefinition {
  if (definition.mode === "query") return { ...definition, query: steps[0]?.sql ?? "" };
  return { ...definition, steps };
}

/** Steps mode with the query as its first step, so steps can be added after it. */
export function asSteps(definition: TransformDefinition): TransformDefinition {
  if (definition.mode !== "query") return definition;
  const rest = { ...definition };
  delete rest.query;
  return { ...rest, mode: "steps", steps: [{ id: "source", name: "Query", sql: definition.query ?? "" }] };
}

/** One step moved up (-1) or down (+1). */
export function moveStep(steps: TransformStep[], index: number, delta: -1 | 1): TransformStep[] {
  const target = index + delta;
  if (target < 0 || target >= steps.length) return steps;
  const next = [...steps];
  const [moved] = next.splice(index, 1);
  next.splice(target, 0, moved!);
  return next;
}

/** `step` put after the step with id `after` (at the end when there is none). */
export function insertAfter(steps: TransformStep[], after: string | null, step: TransformStep): TransformStep[] {
  const index = after === null ? -1 : steps.findIndex((s) => s.id === after);
  if (index < 0) return [...steps, step];
  return [...steps.slice(0, index + 1), step, ...steps.slice(index + 1)];
}

/** Which step a problem's JSON pointer is about: "/steps/2/sql" is step 2. */
export function stepOfPath(path: string | undefined): number | null {
  const match = /^\/steps\/(\d+)(\/|$)/.exec(path ?? "");
  return match ? Number(match[1]) : null;
}

// ---- SQL autocomplete -------------------------------------------------------------------

const KEYWORDS = [
  "SELECT", "FROM", "WHERE", "GROUP BY", "ORDER BY", "HAVING", "LIMIT", "JOIN", "LEFT JOIN",
  "INNER JOIN", "ON", "AS", "AND", "OR", "NOT", "IN", "IS NULL", "IS NOT NULL", "DISTINCT",
  "CASE", "WHEN", "THEN", "ELSE", "END", "WITH", "UNION ALL", "COUNT(*)", "SUM", "AVG", "MIN",
  "MAX", "COALESCE", "CAST", "TRY_CAST", "EXCLUDE", "REPLACE", "RENAME",
];

/** Names given to tables in the SQL: `FROM gifts g` and `JOIN a_codes AS c`. Raw data goes by
 * its table's name: `FROM raw.gifts` is `gifts` too. */
export function sqlAliases(sql: string, tables: Iterable<string>): Map<string, string> {
  const known = new Set(tables);
  const found = new Map<string, string>();
  // A word that follows a table without being its alias, such as the next JOIN: the
  // alias part must not take it, or the table after it would be missed.
  const reserved = "on|where|join|left|right|inner|outer|full|cross|group|order|limit|union|using|natural|having|window|qualify|semi|anti|positional|asof";
  const pattern = new RegExp(
    `\\b(?:from|join)\\s+(?:(?:raw|history)\\.)?("?)([a-z_][a-z0-9_]*)\\1(?:\\s+(?:as\\s+)?(?!(?:${reserved})\\b)("?)([a-z_][a-z0-9_]*)\\3)?`,
    "gi",
  );
  for (const match of sql.matchAll(pattern)) {
    const table = match[2]!.toLowerCase();
    if (!known.has(table) && table !== "prev") continue;
    found.set(table, table);
    const alias = match[4];
    if (alias) found.set(alias.toLowerCase(), table);
  }
  return found;
}

export interface Suggestion {
  label: string;
  kind: "table" | "column" | "keyword";
  detail: string;
  insert: string;
}

const quoteName = (name: string) => (IDENTIFIER.test(name) ? name : `"${name.replaceAll('"', '""')}"`);

/** What the rows of raw.gifts and history.gifts are. */
const KEPT = { raw: "as its source gave it", history: "as it was on each day" };

/**
 * What to offer at the cursor. After "alias." the columns of that table, and after "raw." or
 * "history." the datasets that keep that. Otherwise the tables, the columns of the tables the SQL reads
 * (and of `prev`), and SQL keywords.
 */
export function suggestionsAt(
  before: string,
  sql: string,
  schema: SchemaTable[],
  prevColumns: { name: string; type: string }[] = [],
): Suggestion[] {
  const byName = new Map(schema.map((table) => [table.name, table]));
  const columnsOf = (table: string) =>
    table === "prev" ? prevColumns : (byName.get(table)?.columns ?? []);
  const aliases = sqlAliases(sql, byName.keys());
  const dotted = /([a-z_][a-z0-9_]*)\.\w*$/i.exec(before);
  for (const kind of ["raw", "history"] as const) {
    if (dotted?.[1]!.toLowerCase() === kind && !byName.has(kind) && !aliases.has(kind)) {
      return schema
        .filter((table) => table[kind])
        .map((table) => ({ label: table.name, kind: "table", detail: `${table.label}, ${KEPT[kind]}`, insert: table.name }));
    }
  }
  if (dotted) {
    const table = aliases.get(dotted[1]!.toLowerCase()) ?? dotted[1]!.toLowerCase();
    return columnsOf(table).map((column) => ({
      label: column.name,
      kind: "column",
      detail: `${table}.${column.name} ${column.type}`,
      insert: quoteName(column.name),
    }));
  }
  const tables: Suggestion[] = schema.map((table) => ({
    label: table.name,
    kind: "table",
    detail: `${table.kind === "transform" ? "Transform" : "Dataset"}: ${table.label}`,
    insert: table.name,
  }));
  for (const kind of ["raw", "history"] as const) {
    for (const table of schema.filter((found) => found[kind])) {
      const name = `${kind}.${table.name}`;
      tables.push({ label: name, kind: "table", detail: `${table.label}, ${KEPT[kind]}`, insert: name });
    }
  }
  if (prevColumns.length) tables.push({ label: "prev", kind: "table", detail: "The step before", insert: "prev" });
  const read = new Set(aliases.values());
  const columns: Suggestion[] = [];
  const seen = new Set<string>();
  for (const table of read) {
    for (const column of columnsOf(table)) {
      const key = `${table}.${column.name}`;
      if (seen.has(key)) continue;
      seen.add(key);
      columns.push({ label: column.name, kind: "column", detail: `${key} ${column.type}`, insert: quoteName(column.name) });
    }
  }
  const keywords: Suggestion[] = KEYWORDS.map((word) => ({ label: word, kind: "keyword", detail: "SQL", insert: word }));
  return [...columns, ...tables, ...keywords];
}

// ---- jobs ------------------------------------------------------------------------------

/** Jobs grouped by the chain of builds they belong to, in the order the newest of each
 * group was listed. A job of no chain is a group of its own. */
export function chainsOf(jobs: Job[]): { chainId: string | null; jobs: Job[] }[] {
  const groups: { chainId: string | null; jobs: Job[] }[] = [];
  const index = new Map<string, number>();
  for (const job of jobs) {
    const chain = job.chainId ?? null;
    if (chain === null) {
      groups.push({ chainId: null, jobs: [job] });
      continue;
    }
    const at = index.get(chain);
    if (at === undefined) {
      index.set(chain, groups.length);
      groups.push({ chainId: chain, jobs: [job] });
    } else {
      groups[at]!.jobs.push(job);
    }
  }
  return groups;
}

/** A build's failure, from its job's result. */
export function failureOf(job: Job | null | undefined): BuildFailure | null {
  const failure = (job?.result as { failure?: BuildFailure } | null | undefined)?.failure;
  return job?.status === "failed" && failure ? failure : null;
}

// ---- rows already here (SQL Lab results, previews) ---------------------------------------

function compare(a: unknown, b: unknown, type: string): number {
  if (a === null || a === undefined) return b === null || b === undefined ? 0 : 1; // empty last
  if (b === null || b === undefined) return -1;
  if (isNumeric(type)) return Number(a) - Number(b);
  return String(a).localeCompare(String(b));
}

function keeps(value: unknown, filter: RowFilter, type: string): boolean {
  if (filter.op === "null") return value === null || value === undefined;
  if (filter.op === "notnull") return value !== null && value !== undefined;
  if (value === null || value === undefined) return false;
  const text = String(value).toLowerCase();
  const wanted = filter.value;
  switch (filter.op) {
    case "contains":
      return text.includes(String(wanted).toLowerCase());
    case "starts":
      return text.startsWith(String(wanted).toLowerCase());
    case "eq":
      return isNumeric(type) ? Number(value) === Number(wanted) : text === String(wanted).toLowerCase();
    case "ne":
      return isNumeric(type) ? Number(value) !== Number(wanted) : text !== String(wanted).toLowerCase();
    default: {
      const order = compare(value, wanted, type);
      return filter.op === "gt" ? order > 0 : filter.op === "gte" ? order >= 0 : filter.op === "lt" ? order < 0 : order <= 0;
    }
  }
}

/** Rows sorted and filtered here, as the Table view does on the server. */
export function applyLocal(
  rows: unknown[][],
  columns: { name: string; type: string }[],
  sort: { column: string; desc: boolean } | null,
  filters: RowFilter[],
): unknown[][] {
  const index = new Map(columns.map((column, i) => [column.name, i]));
  const kept = rows.filter((row) =>
    filters.every((filter) => {
      const at = index.get(filter.column);
      return at === undefined || keeps(row[at], filter, columns[at]!.type);
    }),
  );
  if (!sort) return kept;
  const at = index.get(sort.column);
  if (at === undefined) return kept;
  const type = columns[at]!.type;
  return [...kept].sort((a, b) => {
    const order = compare(a[at], b[at], type);
    // Empty values stay last either way.
    if (a[at] === null || a[at] === undefined || b[at] === null || b[at] === undefined) return order;
    return sort.desc ? -order : order;
  });
}
