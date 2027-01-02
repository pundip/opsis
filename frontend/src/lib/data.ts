// Types and data hooks for connections, datasets and jobs.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiDelete, apiGet, apiPatch, apiPost, apiPut } from "./api";

export interface JsonSchemaProperty {
  type?: string;
  title?: string;
  description?: string;
  default?: unknown;
  enum?: string[];
  minimum?: number;
  maximum?: number;
  "x-secret"?: boolean;
  "x-upload"?: boolean;
  /** The value can also be read from a local file of this type (".json"), in the browser. */
  "x-file-text"?: string;
  /** Show the field only while other fields have these values, for example {"auth": "oauth"}. */
  "x-show-when"?: Record<string, unknown>;
  /** Labels for the values of an enum. */
  "x-enum-labels"?: Record<string, string>;
  /** Set elsewhere, and not shown in the form. */
  "x-hidden"?: boolean;
}

export interface ConfigSchema {
  type: "object";
  required?: string[];
  properties: Record<string, JsonSchemaProperty>;
}

export interface Connector {
  id: string;
  name: string;
  version: string;
  configSchema: ConfigSchema;
}

export interface TestResult {
  ok: boolean;
  message: string;
}

export interface Connection {
  id: string;
  name: string;
  connectorId: string;
  connectorName: string;
  config: Record<string, unknown>;
  secretFields: string[];
  secretsReadable: boolean;
  lastTest: (TestResult & { at: string }) | null;
  datasetCount: number;
  createdAt: string;
  /** A saved sign-in (Google Sheets through OAuth). Never contains the token. */
  auth?: AuthState | null;
}

export interface AuthState {
  method: "oauth" | "service_account";
  status: "connected" | "needs_reconnect" | "not_connected";
  account?: string | null;
  scopes?: string[];
  /** Whether the sign-in may list the account's spreadsheets (the Drive metadata scope). */
  canList?: boolean;
  connectedAt?: string;
  source?: "consent" | "token.json";
  error?: string;
  failedAt?: string;
  notifiedAt?: string;
}

/** A Google Sheets connection that signs in with the person's own Google account. */
export function usesGoogleAccount(connection: Connection): boolean {
  return connection.connectorId === "gsheets" && (connection.config.auth ?? "oauth") === "oauth";
}

export type ColumnType =
  | "string" | "integer" | "float" | "decimal" | "boolean" | "date" | "timestamp" | "json";

export interface Column {
  name: string;
  type: ColumnType;
  sourceType?: string | null;
}

export type RefreshMode = "full" | "append" | "merge";

export interface Stream {
  name: string;
  label: string;
  suggestedName: string;
  columns: Column[];
  primaryKey: string[];
  cursorCandidates: string[];
  supportedModes: RefreshMode[];
  rowCountEstimate: number | null;
}

export type JobStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled";

/** What a script's run did with one of its tables. */
export interface LoadedTable {
  table: string;
  dataset: string;
  datasetId: string;
  /** Rows that the script saved, and rows that the dataset has since. */
  given?: number;
  rowCount?: number;
  mode?: string;
  /** Left as it was: the run did not save this table, or nothing that is new. */
  note?: "missing" | "unchanged" | "deleted";
}

export interface Job {
  id: string;
  type: string;
  status: JobStatus;
  datasetId: string | null;
  /** A run of a Python script, which may fill several datasets. */
  scriptId?: string | null;
  script?: string | null;
  full: boolean;
  /** The table is made again from its raw data, without asking the source. */
  fromRaw?: boolean;
  attempts: number;
  error: string | null;
  result: {
    rowCount?: number;
    sizeBytes?: number;
    mode?: string;
    seconds?: number;
    /** A refresh's report: the whole of it on one job, only the count in lists. */
    dataQuality?: Partial<DataQuality>;
    /** A transform's build: the version built, and why it failed. */
    transformVersion?: number;
    failure?: import("./transforms").BuildFailure;
    /** A script's run: the datasets it filled. */
    tables?: LoadedTable[];
  } | null;
  /** The builds one change started share a chain: each runs after what it reads. */
  chainId?: string | null;
  createdAt: string;
  startedAt: string | null;
  finishedAt: string | null;
}

/** The types a column can be set to on the dataset page. */
export type OverrideType = "text" | "integer" | "decimal" | "date" | "datetime" | "boolean";

export interface ColumnOverride {
  type: OverrideType;
  /** strptime codes, for date and datetime: "%d/%m/%Y". */
  format?: string | null;
}

/** Values a refresh stored as NULL in one column because they did not fit its type. */
export interface EmptiedColumn {
  column: string;
  type: ColumnType;
  sourceType: string | null;
  count: number;
  reasons: { reason: string; count: number }[];
  /** Up to five raw values as the source holds them. */
  samples: string[];
  /** True when the samples are not shown to you (row-level security). */
  samplesHidden?: boolean;
}

export interface TypeSuggestion {
  column: string;
  type: OverrideType;
  format: string | null;
  /** How many values were looked at. */
  checked: number;
  /** Values such as 0000-00-00 that would become NULL. */
  invalidDates?: number;
  /** Values such as "n/a" that would become NULL. */
  emptyWords?: number;
  note?: string;
}

/** What one refresh changed (opsis.connectors.convert). */
export interface DataQuality {
  invalidDates: "null" | "text" | "fail";
  emptied: EmptiedColumn[];
  emptiedValues: number;
  /** Date columns read as text, by the connection's choice. */
  textDates: string[];
  overrides: Record<string, ColumnOverride>;
  suggestions: TypeSuggestion[];
  /** The source's own type of each column: "varchar(20)", "datetime". */
  sourceTypes?: Record<string, string>;
}

export interface Snapshot {
  id: string;
  rowCount: number;
  sizeBytes: number;
  mode: RefreshMode | "rebuilt";
  columns: Column[];
  /** Values the refresh stored as NULL because they did not fit their column. */
  emptiedValues?: number;
  /** The whole report, on the dataset's current snapshot. Null for old snapshots. */
  report?: DataQuality | null;
  createdAt: string;
  current: boolean;
}

/** One load's rows, as the source gave them. */
export interface RawLoad {
  id: string;
  createdAt: string;
  /** It replaced the table. Otherwise it belongs to the full load before it. */
  starts: boolean;
  rowCount: number;
  /** Rows that the source had deleted by then. */
  goneRows: number;
  sizeBytes: number;
  /** Whether the table would be made from it. */
  used: boolean;
}

/** The raw data that a dataset keeps. */
export interface RawData {
  /** How many of the newest full loads, with what was added since: 0 none, -1 all. */
  keep: number;
  suggested: number;
  canRebuild: boolean;
  /** What SQL calls the rows: raw.gifts. Null when there are none that SQL can read. */
  sqlName: string | null;
  sizeBytes: number;
  count: number;
  /** The newest ten. */
  loads: RawLoad[];
}

/** The files that a file connection's tables are made of. */
export interface DatasetFiles {
  items: { name: string; sizeBytes: number | null; addedAt: string | null }[];
  /** Whether a column says which file a row came from. */
  named: boolean;
}

/** What one load found out about the source's columns. */
export interface ColumnChange {
  at: string;
  new: string[];
  gone: string[];
  types: { name: string; from: string; to: string }[];
}

export interface ColumnChanges {
  /** Columns that the source does not have any more. `kept`: the table still has it, with the
   * values of the rows that came before. */
  missing: (ColumnUses & { column: string; kept: boolean })[];
  /** The newest first. */
  log: ColumnChange[];
}

export interface Dataset {
  /** With FEATURE_SCHEDULED_REFRESH: the refresh schedule, or null for none. */
  schedule?: import("./operations").Schedule | null;
  id: string;
  name: string;
  label: string;
  /** A source dataset pulled from a connection, or a transform built in SQL from others. */
  kind?: "source" | "transform";
  transformVersion?: number | null;
  connectionId: string | null;
  connectionName: string | null;
  connectorId: string | null;
  stream: string;
  refreshMode: RefreshMode;
  cursorField: string | null;
  primaryKey: string[];
  columns: string[] | null;
  /** A merge also removes the rows that the source deleted. */
  removeDeleted: boolean;
  /** Column types chosen by hand, applied on every refresh. */
  columnOverrides?: Record<string, ColumnOverride>;
  rawKeep: number;
  /** On the dataset's own page. Not for a transform. */
  raw?: RawData;
  /** On the page of a dataset that is made from files. */
  files?: DatasetFiles;
  /** On the dataset's own page, once something changed. */
  columnChanges?: ColumnChanges | null;
  restricted?: boolean;
  /** The dataset's owner: the person who created it. */
  createdBy?: string | null;
  snapshot: Snapshot | null;
  lastJob: Job | null;
  createdAt: string;
}

export interface Preview {
  snapshotId: string;
  columns: Column[];
  rows: unknown[][];
  // Null when row-level security applies: the total would reveal how much is hidden.
  rowCount: number | null;
  limit: number;
  rlsApplied?: boolean;
}

export const isActive = (job: Job | null | undefined) =>
  job?.status === "queued" || job?.status === "running";

// Poll quickly while something is running, slowly otherwise.
const FAST = 1500;

export function useConnectors() {
  return useQuery({
    queryKey: ["connectors"],
    queryFn: () => apiGet<Connector[]>("/api/connectors"),
    staleTime: Infinity,
  });
}

export function useConnections() {
  return useQuery({
    queryKey: ["connections"],
    queryFn: () => apiGet<Connection[]>("/api/connections"),
  });
}

export function useStreams(connectionId: string | null) {
  return useQuery({
    queryKey: ["streams", connectionId],
    queryFn: () => apiGet<Stream[]>(`/api/connections/${connectionId}/streams`),
    enabled: connectionId !== null,
    retry: false,
    staleTime: 60_000,
  });
}

export function useDatasets() {
  return useQuery({
    queryKey: ["datasets"],
    queryFn: () => apiGet<Dataset[]>("/api/datasets"),
    refetchInterval: (query) => (query.state.data?.some((d) => isActive(d.lastJob)) ? FAST : false),
  });
}

export function useDataset(id: string) {
  return useQuery({
    queryKey: ["datasets", id],
    queryFn: () => apiGet<Dataset>(`/api/datasets/${id}`),
    refetchInterval: (query) => (isActive(query.state.data?.lastJob) ? FAST : false),
  });
}

export function usePreview(id: string, snapshotId: string | undefined) {
  return useQuery({
    queryKey: ["datasets", id, "preview", snapshotId],
    queryFn: () => apiGet<Preview>(`/api/datasets/${id}/preview?limit=100`),
    enabled: snapshotId !== undefined,
  });
}

export function useSnapshots(id: string, snapshotId: string | undefined) {
  return useQuery({
    queryKey: ["datasets", id, "snapshots", snapshotId],
    queryFn: () => apiGet<Snapshot[]>(`/api/datasets/${id}/snapshots`),
  });
}

/** One job, looked at again every moment while it is queued or running. */
export function useJob(id: string | null | undefined) {
  return useQuery({
    queryKey: ["jobs", "one", id],
    queryFn: () => apiGet<Job>(`/api/jobs/${id}`),
    enabled: Boolean(id),
    refetchInterval: (query) => (query.state.data === undefined || isActive(query.state.data) ? FAST : false),
  });
}

export function useJobs(datasetId?: string) {
  return useQuery({
    queryKey: ["jobs", datasetId ?? "all"],
    queryFn: () =>
      apiGet<Job[]>(datasetId ? `/api/jobs?datasetId=${datasetId}&limit=20` : "/api/jobs?limit=100"),
    refetchInterval: (query) => (query.state.data?.some(isActive) ? FAST : 15_000),
  });
}

export interface ConnectionInput {
  name: string;
  connectorId: string;
  config: Record<string, unknown>;
}

export function useSaveConnection(id: string | null) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (input: ConnectionInput) =>
      id
        ? apiPatch<Connection>(`/api/connections/${id}`, { name: input.name, config: input.config })
        : apiPost<Connection>("/api/connections", input),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["connections"] });
      void client.invalidateQueries({ queryKey: ["streams"] });
    },
  });
}

export function useTestSettings() {
  return useMutation({
    mutationFn: (input: ConnectionInput & { connectionId: string | null }) =>
      apiPost<TestResult>("/api/connections/test", input),
  });
}

export function useTestConnection() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => apiPost<TestResult>(`/api/connections/${id}/test`),
    onSettled: () => void client.invalidateQueries({ queryKey: ["connections"] }),
  });
}

// ---- Google Sheets: the person's own Google account ------------------------------------

export interface GoogleStart {
  authUrl: string;
  /** direct: Google comes back to Opsis; paste: copy the address from the address bar. */
  mode: "direct" | "paste";
  redirectUri: string;
}

export interface Spreadsheet {
  id: string;
  name: string;
  modifiedTime: string | null;
  owner: string | null;
}

export const useGoogleStart = () =>
  useMutation({
    mutationFn: (id: string) => apiPost<GoogleStart>(`/api/connections/${id}/google/start`),
  });

export function useGoogleFinish() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (url: string) =>
      apiPost<{ connectionId: string; auth: AuthState }>("/api/connections/google/finish", { url }),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["connections"] }),
  });
}

export function useGoogleToken(id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (token: string) =>
      apiPost<{ connectionId: string; auth: AuthState }>(`/api/connections/${id}/google/token`, { token }),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["connections"] }),
  });
}

export function useSpreadsheets(id: string, search: string, enabled: boolean) {
  return useQuery({
    queryKey: ["spreadsheets", id, search],
    queryFn: () =>
      apiGet<{ spreadsheets: Spreadsheet[] }>(
        `/api/connections/${id}/google/spreadsheets${search ? `?q=${encodeURIComponent(search)}` : ""}`,
      ),
    enabled,
    retry: false,
  });
}

export function useDeleteConnection() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => apiDelete(`/api/connections/${id}`),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["connections"] }),
  });
}

export interface DatasetInput {
  name: string;
  label: string;
  connectionId: string;
  stream: string;
  refreshMode: RefreshMode;
  cursorField: string | null;
  primaryKey: string[];
  /** Of a merge: rows that the source deleted go here too. */
  removeDeleted?: boolean;
  /** Left out: as much raw data as the server suggests. */
  rawKeep?: number;
}

export function useCreateDataset() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (input: DatasetInput) => apiPost<Dataset>("/api/datasets", input),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["datasets"] });
      void client.invalidateQueries({ queryKey: ["connections"] });
    },
  });
}

export function useRefreshDataset() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, full }: { id: string; full?: boolean }) =>
      apiPost<Job>(`/api/datasets/${id}/refresh`, { full: full ?? false }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["datasets"] });
      void client.invalidateQueries({ queryKey: ["jobs"] });
    },
  });
}

/** What is to change about a dataset. What is left out stays. */
export interface DatasetChange {
  label?: string;
  stream?: string;
  refreshMode?: RefreshMode;
  cursorField?: string | null;
  primaryKey?: string[];
  columns?: string[] | null;
  removeDeleted?: boolean;
  rawKeep?: number;
}

export interface ColumnUses {
  uses: { kind: "measure" | "rule" | "relationship" | "transform" | "dashboard"; name: string; id?: string }[];
  /** How many more there are that you may not see. */
  hidden: number;
}

/** What a change would do, asked before it is made. */
export interface ChangePlan {
  changes: (keyof DatasetChange)[];
  /** The load that it needs: of every row from the source, or a run of the script. */
  load: "none" | "full" | "script";
  columnsGone: ({ column: string } & ColumnUses)[];
  columnsNew: string[];
  /** Bytes of raw data that go at once, and the transforms that read them. */
  rawDeleted: number;
  rawUsedBy: ColumnUses | null;
  rawKeep: number;
  canRebuild: boolean;
}

export const usePlanChange = (id: string) =>
  useMutation({
    mutationFn: (change: DatasetChange) => apiPost<ChangePlan>(`/api/datasets/${id}/plan`, change),
  });

/** Change a dataset's settings. What needs every row again queues that load. */
export function useChangeDataset(id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (change: DatasetChange) =>
      apiPatch<Dataset & { job: Job | null }>(`/api/datasets/${id}`, change),
    onSuccess: (saved) => {
      client.setQueryData(["datasets", id], saved);
      void client.invalidateQueries({ queryKey: ["datasets"] });
      void client.invalidateQueries({ queryKey: ["jobs"] });
      void client.invalidateQueries({ queryKey: ["connections"] });
    },
  });
}

/** Add files to a table that is made from files, or take some away. */
export function useChangeFiles(connectionId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async ({ upload = [], ...change }: { upload?: File[]; remove?: string[]; named?: boolean }) => {
      const add: string[] = [];
      for (const file of upload) {
        const body = new FormData();
        body.append("file", file);
        add.push((await apiPost<{ file: string }>("/api/uploads", body)).file);
      }
      return apiPost<DatasetFiles & { jobs: Job[] }>(`/api/connections/${connectionId}/files`, { ...change, add });
    },
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["datasets"] });
      void client.invalidateQueries({ queryKey: ["jobs"] });
      void client.invalidateQueries({ queryKey: ["connections"] });
    },
  });
}

/** Make a dataset's table again from its raw data. */
export function useRebuildDataset(id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => apiPost<Job>(`/api/datasets/${id}/rebuild`),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["datasets"] });
      void client.invalidateQueries({ queryKey: ["jobs"] });
    },
  });
}

/** Raw data for every dataset that keeps none, as new ones do. */
export function useKeepRawData() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => apiPost<{ changed: number }>("/api/datasets/raw-data"),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["datasets"] }),
  });
}

/** Save the column types chosen by hand; the dataset is rebuilt with them. */
export function useColumnTypes(id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (overrides: Record<string, ColumnOverride | null>) =>
      apiPut<Dataset & { job: Job | null }>(`/api/datasets/${id}/columns`, { overrides }),
    onSuccess: (saved) => {
      client.setQueryData(["datasets", id], saved);
      void client.invalidateQueries({ queryKey: ["datasets"] });
      void client.invalidateQueries({ queryKey: ["jobs"] });
    },
  });
}

export function useDeleteDataset() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => apiDelete(`/api/datasets/${id}`),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["datasets"] });
      void client.invalidateQueries({ queryKey: ["connections"] });
    },
  });
}
