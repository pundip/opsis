import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ApiError } from "../lib/api";
import {
  type Connection,
  type Dataset,
  type RefreshMode,
  type Stream,
  isActive,
  useConnections,
  useCreateDataset,
  useDatasets,
  useKeepRawData,
  useRefreshDataset,
  useStreams,
} from "../lib/data";
import { useConfig } from "../lib/config";
import { suggestedKeep } from "../lib/datasets";
import { formatNumber, timeAgo } from "../lib/format";
import { DeletedField, MODE_LABELS } from "../components/dataset/EditDataset";
import { KeepField } from "../components/dataset/RawData";
import {
  Badge, Button, Card, Empty, ErrorNote, Field, Input, PageHeader, ROW, Select, StatusBadge, TD, TH,
} from "../components/ui";

function NewDataset({ connections, onDone }: { connections: Connection[]; onDone: () => void }) {
  const navigate = useNavigate();
  const [connectionId, setConnectionId] = useState(connections[0]?.id ?? "");
  const streams = useStreams(connectionId || null);
  const [streamName, setStreamName] = useState("");
  const [name, setName] = useState("");
  const [label, setLabel] = useState("");
  const [mode, setMode] = useState<RefreshMode>("full");
  const [cursor, setCursor] = useState("");
  const [removeDeleted, setRemoveDeleted] = useState(false);
  const [keep, setKeep] = useState<number | null>(null); // null: as suggested
  const create = useCreateDataset();
  const stream = streams.data?.find((s) => s.name === streamName);
  // A date table is made up by Opsis itself: there is no raw data of it.
  const hasRawData = connections.find((c) => c.id === connectionId)?.connectorId !== "date";
  const details = create.error instanceof ApiError ? create.error.details : [];
  const problem = (path: string) => details.find((d) => d.path === path)?.message;

  function pick(next: Stream | undefined) {
    setStreamName(next?.name ?? "");
    setName(next?.suggestedName ?? "");
    setLabel(next?.label ?? "");
    setMode("full");
    setCursor(next?.cursorCandidates[0] ?? "");
    create.reset();
  }

  return (
    <Card className="mb-5 p-4">
      <h2 className="mb-4 text-base font-semibold">New dataset</h2>
      <form
        className="grid max-w-xl gap-4"
        onSubmit={(event) => {
          event.preventDefault();
          create.mutate(
            {
              name,
              label,
              connectionId,
              stream: streamName,
              refreshMode: mode,
              cursorField: mode === "full" ? null : cursor,
              primaryKey: [],
              ...(mode === "merge" && removeDeleted && { removeDeleted }),
              ...(keep !== null && hasRawData && { rawKeep: keep }),
            },
            { onSuccess: (dataset) => navigate(`/datasets/${dataset.id}`) },
          );
        }}
      >
        <Field label="Connection" htmlFor="ds-connection">
          <Select
            id="ds-connection"
            value={connectionId}
            onChange={(event) => {
              setConnectionId(event.target.value);
              pick(undefined);
            }}
          >
            {connections.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name} ({c.connectorName})
              </option>
            ))}
          </Select>
        </Field>
        <ErrorNote error={streams.error} />
        <Field
          label="Table"
          htmlFor="ds-stream"
          required
          hint={streams.isFetching ? "Reading the list of tables..." : undefined}
        >
          <Select
            id="ds-stream"
            value={streamName}
            required
            disabled={!streams.data}
            onChange={(e) => pick(streams.data?.find((s) => s.name === e.target.value))}
          >
            <option value="">Choose a table</option>
            {streams.data?.map((s) => (
              <option key={s.name} value={s.name}>
                {s.label}
                {s.rowCountEstimate !== null ? ` (about ${formatNumber(s.rowCountEstimate)} rows)` : ""}
              </option>
            ))}
          </Select>
        </Field>
        {stream && (
          <>
            <p className="text-xs text-zinc-500">
              {stream.columns.length} columns: {stream.columns.map((c) => c.name).join(", ")}
            </p>
            <Field
              label="Dataset name"
              htmlFor="ds-name"
              required
              error={problem("/name")}
              hint="Used in queries. Lower-case letters, digits and underscores."
            >
              <Input
                id="ds-name"
                value={name}
                required
                pattern="[a-z_][a-z0-9_]{0,62}"
                onChange={(e) => setName(e.target.value)}
              />
            </Field>
            <Field label="Display name" htmlFor="ds-label">
              <Input id="ds-label" value={label} onChange={(e) => setLabel(e.target.value)} />
            </Field>
            <Field label="Refresh mode" htmlFor="ds-mode" error={problem("/refreshMode")}>
              <Select id="ds-mode" value={mode} onChange={(e) => setMode(e.target.value as RefreshMode)}>
                {stream.supportedModes.map((m) => (
                  <option key={m} value={m}>
                    {MODE_LABELS[m]}
                  </option>
                ))}
              </Select>
            </Field>
            {mode !== "full" && (
              <Field
                label="Cursor column"
                htmlFor="ds-cursor"
                error={problem("/cursorField")}
                hint={
                  mode === "merge"
                    ? `A column that increases whenever a row changes. Rows are matched on ${stream.primaryKey.join(", ")}.`
                    : "A column that only increases, such as an id or a created date."
                }
              >
                <Select id="ds-cursor" value={cursor} onChange={(e) => setCursor(e.target.value)}>
                  {stream.cursorCandidates.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </Select>
              </Field>
            )}
            {mode === "merge" && <DeletedField id="ds-deleted" checked={removeDeleted} onChange={setRemoveDeleted} />}
            {hasRawData && (
              <KeepField
                id="ds-raw"
                mode={mode}
                value={keep ?? suggestedKeep(mode)}
                onChange={setKeep}
                hint="What each load brought, as the source gave it. From it the table can be made again with other column types, without asking the source. It takes disk space."
              />
            )}
          </>
        )}
        <ErrorNote error={details.length ? null : create.error} />
        <div className="flex gap-2">
          <Button type="submit" variant="primary" busy={create.isPending} disabled={!stream}>
            Create and refresh
          </Button>
          <Button variant="ghost" onClick={onDone}>
            Cancel
          </Button>
        </div>
      </form>
    </Card>
  );
}

/** Datasets from before raw data existed keep none: an offer to switch it on for them all. */
function RawDataOffer({ datasets }: { datasets: Dataset[] }) {
  const keepAll = useKeepRawData();
  const could = datasets.filter((d) => d.kind !== "transform" && d.connectorId !== "date");
  const without = could.filter((d) => d.rawKeep === 0).length;
  if (without === 0) return <ErrorNote error={keepAll.error} />;
  return (
    <div className="mt-3 text-sm text-zinc-600 dark:text-zinc-400">
      Raw data is kept for {could.length - without} of {could.length} dataset{could.length === 1 ? "" : "s"}.{" "}
      <button
        type="button"
        className="text-brand underline disabled:opacity-50"
        disabled={keepAll.isPending}
        onClick={() => {
          const question = `Keep raw data for ${without === 1 ? "the dataset that keeps" : `the ${without} datasets that keep`} none? It is what each load brought, as the source gave it, so that a table can be made again without asking the source. It starts with the next full load, and each load kept takes about as much disk space as the table.`;
          if (window.confirm(question)) keepAll.mutate();
        }}
      >
        Keep it for all
      </button>
      <ErrorNote error={keepAll.error} />
    </div>
  );
}

export function Datasets() {
  const datasets = useDatasets();
  const connections = useConnections();
  const refresh = useRefreshDataset();
  const [creating, setCreating] = useState(false);
  const hasConnections = (connections.data?.length ?? 0) > 0;
  const sqlLab = useConfig().data?.features.sqlLab ?? false;
  const navigate = useNavigate();

  return (
    <div className="mx-auto max-w-5xl">
      <PageHeader
        title="Datasets"
        description="Tables pulled from your connections into local storage, and transforms built from them in SQL. Dashboards read these copies, never the source."
        actions={
          <>
            <Link to="/lineage" className="self-center text-sm text-brand underline">
              Lineage
            </Link>
            {sqlLab && (
              <Link to="/sql-lab" className="self-center text-sm text-brand underline">
                SQL Lab
              </Link>
            )}
            <Button disabled={!datasets.data?.length} onClick={() => navigate("/transforms/new")}>
              New transform
            </Button>
            {!creating && (
              <Button variant="primary" disabled={!hasConnections} onClick={() => setCreating(true)}>
                New dataset
              </Button>
            )}
          </>
        }
      />
      {creating && connections.data && (
        <NewDataset connections={connections.data} onDone={() => setCreating(false)} />
      )}
      <ErrorNote error={datasets.error ?? refresh.error} />
      <Card>
        {datasets.data?.length === 0 ? (
          <Empty>
            {hasConnections ? (
              "No datasets yet. Create one from a table in a connection."
            ) : (
              <>
                No datasets yet. <Link to="/connections" className="text-brand underline">Add a connection</Link> first.
              </>
            )}
          </Empty>
        ) : (
          <table className="w-full">
            <thead>
              <tr>
                <th className={TH}>Dataset</th>
                <th className={TH}>Source</th>
                <th className={TH}>Mode</th>
                <th className={`${TH} text-right`}>Rows</th>
                <th className={TH}>Last refresh</th>
                <th className={TH}>
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {datasets.data?.map((dataset) => (
                <tr key={dataset.id} className={ROW}>
                  <td className={TD}>
                    <Link
                      to={dataset.kind === "transform" ? `/transforms/${dataset.id}` : `/datasets/${dataset.id}`}
                      className="font-medium text-brand underline"
                    >
                      {dataset.label}
                    </Link>
                    <span className="block font-mono text-xs text-zinc-500">{dataset.name}</span>
                  </td>
                  <td className={TD}>
                    {dataset.kind === "transform" ? (
                      <>
                        <Badge>Transform</Badge>
                        <span className="block text-xs text-zinc-500">version {dataset.transformVersion}</span>
                      </>
                    ) : (
                      <>
                        {dataset.connectionName}
                        <span className="block text-xs text-zinc-500">{dataset.stream}</span>
                      </>
                    )}
                  </td>
                  <td className={TD}>{dataset.kind === "transform" ? "built" : dataset.refreshMode}</td>
                  <td className={`${TD} text-right tabular-nums`}>
                    {dataset.snapshot ? formatNumber(dataset.snapshot.rowCount) : ""}
                  </td>
                  <td className={TD}>
                    {dataset.lastJob && <StatusBadge status={dataset.lastJob.status} />}{" "}
                    {dataset.snapshot && (
                      <span className="text-xs text-zinc-500">
                        data from {timeAgo(dataset.snapshot.createdAt)}
                      </span>
                    )}
                    {dataset.lastJob?.status === "failed" && (
                      <span className="mt-1 block max-w-xs text-xs text-red-700 dark:text-red-400">
                        {dataset.lastJob.error}
                      </span>
                    )}
                  </td>
                  <td className={`${TD} text-right`}>
                    <Button
                      variant="ghost"
                      busy={isActive(dataset.lastJob)}
                      onClick={() => refresh.mutate({ id: dataset.id })}
                    >
                      {dataset.kind === "transform" ? "Build" : "Refresh"}
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
      <RawDataOffer datasets={datasets.data ?? []} />
    </div>
  );
}
