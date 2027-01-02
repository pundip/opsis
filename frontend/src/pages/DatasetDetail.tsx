import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Link, Navigate, useNavigate, useParams } from "react-router-dom";
import { ColumnTypes, DataQualityCard, JobQuality } from "../components/DataQuality";
import { DatasetAccessPanel } from "../components/DatasetAccessPanel";
import { ScheduleCard } from "../components/ScheduleCard";
import { ColumnChangesCard } from "../components/dataset/ColumnChanges";
import { EditDataset } from "../components/dataset/EditDataset";
import { FilesCard } from "../components/dataset/Files";
import { OtherToolsCard } from "../components/dataset/OtherTools";
import { RawDataCard } from "../components/dataset/RawData";
import type { GridColumn } from "../components/table/DataGrid";
import { TableView } from "../components/table/TableView";
import type { AppConfig, Me } from "../lib/config";
import {
  type Job,
  isActive,
  useDataset,
  useDeleteDataset,
  useJobs,
  useRefreshDataset,
  useSnapshots,
} from "../lib/data";
import { formatBytes, formatDateTime, formatDuration, formatNumber, timeAgo } from "../lib/format";
import { type QuickAction, type TransformStep, quickStep } from "../lib/transforms";
import {
  Badge, Button, Card, Empty, ErrorNote, PageHeader, ROW, StatusBadge, TD, TH,
} from "../components/ui";

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <dt className="text-xs uppercase tracking-wide text-zinc-500">{label}</dt>
      <dd className="mt-0.5 text-sm font-medium">{children}</dd>
    </div>
  );
}

export function JobRow({ job, timezone, name }: { job: Job; timezone: string; name?: React.ReactNode }) {
  return (
    <tr className={ROW}>
      {name !== undefined && <td className={TD}>{name}</td>}
      <td className={TD}>
        <StatusBadge status={job.status} />
        {job.full && (
          <span className="ml-1 text-xs text-zinc-500">{job.scriptId ? "from the beginning" : "full rebuild"}</span>
        )}
        {job.fromRaw && <span className="ml-1 text-xs text-zinc-500">from raw data</span>}
      </td>
      <td className={TD}>
        <span title={timeAgo(job.createdAt)}>{formatDateTime(job.createdAt, timezone)}</span>
      </td>
      <td className={`${TD} tabular-nums`}>
        {job.result?.seconds !== undefined ? formatDuration(job.result.seconds) : ""}
      </td>
      <td className={`${TD} text-right tabular-nums`}>
        {job.result?.rowCount !== undefined ? formatNumber(job.result.rowCount) : ""}
        {job.result?.tables?.map((table) => (
          <span key={table.datasetId} className="block whitespace-nowrap">
            <span className="text-xs text-zinc-500">{table.dataset}</span>{" "}
            {table.rowCount !== undefined ? formatNumber(table.rowCount) : "as it was"}
          </span>
        ))}
        <JobQuality report={job.result?.dataQuality} />
      </td>
      <td className={`${TD} max-w-sm text-xs text-red-700 dark:text-red-400`}>{job.error}</td>
    </tr>
  );
}

export function DatasetDetail({ config, me }: { config: AppConfig; me: Me }) {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const client = useQueryClient();
  const dataset = useDataset(id);
  const snapshotId = dataset.data?.snapshot?.id;
  const snapshots = useSnapshots(id, snapshotId);
  const jobs = useJobs(id);
  const refresh = useRefreshDataset();
  const remove = useDeleteDataset();
  const [editing, setEditing] = useState(false);
  const timezone = config.calendar.timezone;
  const lastStatus = dataset.data?.lastJob?.status;

  // When a refresh finishes, reload the job history too.
  useEffect(() => {
    void client.invalidateQueries({ queryKey: ["jobs", id] });
  }, [client, id, lastStatus]);

  if (dataset.isPending) return <p className="text-sm text-zinc-500">Loading...</p>;
  if (dataset.isError) {
    return (
      <div className="mx-auto max-w-5xl">
        <ErrorNote error={dataset.error} />
        <Link to="/datasets" className="mt-3 inline-block text-sm text-brand underline">
          Back to datasets
        </Link>
      </div>
    );
  }
  const data = dataset.data;
  // A transform has a page of its own.
  if (data.kind === "transform") return <Navigate to={`/transforms/${id}`} replace />;
  const busy = isActive(data.lastJob);
  const script = data.connectorId === "script";
  const mayOpenScript = config.features.scripts && me.permissions.includes("scripts:manage");
  const scriptName = mayOpenScript ? (
    <Link to={`/scripts/${data.connectionId ?? ""}`} className="text-brand underline">
      {data.connectionName}
    </Link>
  ) : (
    data.connectionName
  );

  /** A quick action starts a transform of this dataset: its rows, then the action. */
  async function startTransform(action: QuickAction, columns: GridColumn[]) {
    const source: TransformStep = { id: "source", name: "Source", sql: `SELECT *\nFROM ${data.name}` };
    const made = await quickStep(columns, action, [source.id]);
    navigate("/transforms/new", {
      state: {
        definition: {
          name: `${data.name}_clean`.slice(0, 63),
          label: `${data.label} (cleaned)`.slice(0, 200),
          mode: "steps",
          steps: [source, made],
        },
      },
    });
  }

  return (
    <div className="mx-auto max-w-6xl">
      <p className="mb-2 text-sm">
        <Link to="/datasets" className="text-brand underline">
          Datasets
        </Link>
        <span className="text-zinc-500"> / {data.name}</span>
      </p>
      <PageHeader
        title={data.label}
        description={
          <>
            <span className="font-mono">{data.name}</span> from {script ? <>the script {scriptName}</> : data.connectionName},{" "}
            {data.stream}
          </>
        }
        actions={
          <>
            <Button variant="primary" busy={busy} onClick={() => refresh.mutate({ id })}>
              {busy ? "Refreshing" : "Refresh now"}
            </Button>
            {data.refreshMode !== "full" && (
              <Button
                disabled={busy}
                title={
                  script
                    ? "Run the script from the beginning, and replace every table that it fills"
                    : "Reload every row from the source and reset the cursor"
                }
                onClick={() => refresh.mutate({ id, full: true })}
              >
                Full rebuild
              </Button>
            )}
            {!editing && (
              <Button disabled={busy} title={busy ? "It is refreshing now" : undefined} onClick={() => setEditing(true)}>
                Edit
              </Button>
            )}
            <Button
              variant="danger"
              onClick={() => {
                if (window.confirm(`Delete the dataset "${data.label}" and its stored data?`)) {
                  remove.mutate(id, { onSuccess: () => navigate("/datasets") });
                }
              }}
            >
              Delete
            </Button>
          </>
        }
      />
      <ErrorNote error={refresh.error ?? remove.error} />
      {editing && <EditDataset dataset={data} onDone={() => setEditing(false)} />}
      {config.authMode !== "none" && (me.permissions.includes("settings:manage") || data.createdBy === me.id) && (
        <DatasetAccessPanel datasetId={id} />
      )}
      {script && (
        <p className="mb-5 text-sm text-zinc-600 dark:text-zinc-400">
          The script {scriptName} fills this dataset. A refresh runs it, together with every other dataset that it
          fills, and its schedule is the script's.
        </p>
      )}
      {config.features.scheduledRefresh && !script && (
        <ScheduleCard key={data.schedule?.cron ?? "none"} id={id} schedule={data.schedule} />
      )}

      <Card className="mb-5 p-4">
        <dl className="grid grid-cols-2 gap-4 md:grid-cols-5">
          <Fact label="Status">
            {data.lastJob ? <StatusBadge status={data.lastJob.status} /> : "Never refreshed"}
          </Fact>
          <Fact label="Rows">{data.snapshot ? formatNumber(data.snapshot.rowCount) : "None"}</Fact>
          <Fact label="Stored size">
            {data.snapshot ? formatBytes(data.snapshot.sizeBytes) : "None"}
          </Fact>
          <Fact label="Data as of">
            {data.snapshot ? (
              <span title={formatDateTime(data.snapshot.createdAt, timezone)}>
                {timeAgo(data.snapshot.createdAt)}
              </span>
            ) : (
              "No data yet"
            )}
          </Fact>
          <Fact label="Refresh mode">
            {data.refreshMode}
            {data.cursorField && (
              <span className="block text-xs font-normal text-zinc-500">
                cursor: {data.cursorField}
                {data.primaryKey.length > 0 && `, key: ${data.primaryKey.join(", ")}`}
              </span>
            )}
          </Fact>
        </dl>
        {data.lastJob?.status === "failed" && (
          <p role="alert" className="mt-4 text-sm text-red-700 dark:text-red-400">
            The last refresh failed: {data.lastJob.error}
            {data.snapshot && " The data below is from the last successful refresh."}
          </p>
        )}
      </Card>

      {data.columnChanges && <ColumnChangesCard changes={data.columnChanges} timezone={timezone} />}
      <DataQualityCard report={data.snapshot?.report} />

      <h2 className="mb-2 text-base font-semibold">Table view</h2>
      <Card className="mb-5">
        {!data.snapshot ? (
          <Empty>{busy ? "The first refresh is running." : "No data yet. Run a refresh."}</Empty>
        ) : (
          <TableView
            datasetId={id}
            snapshotId={data.snapshot.id}
            label={`Rows of ${data.name}`}
            quickActionHint="Each starts a transform of this dataset with the step, which you can edit before you save it. The dataset itself does not change."
            onQuickAction={startTransform}
          />
        )}
      </Card>

      {data.files && (
        <FilesCard
          dataset={data}
          files={data.files}
          mayChange={me.permissions.includes("connections:manage")}
          maxUploadMb={config.maxUploadMb}
          timezone={timezone}
        />
      )}

      {config.features.tableApi && data.snapshot && (
        <OtherToolsCard name={data.name} snapshotId={data.snapshot.id} config={config} />
      )}

      <ColumnTypes dataset={data} />

      {data.connectorId !== "date" && <RawDataCard dataset={data} timezone={timezone} />}

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-5">
        <div className="lg:col-span-3">
          <h2 className="mb-2 text-base font-semibold">Refresh history</h2>
          <Card>
            {jobs.data?.length ? (
              <div className="overflow-x-auto">
                <table className="w-full">
                  <thead>
                    <tr>
                      <th className={TH}>Status</th>
                      <th className={TH}>Requested</th>
                      <th className={TH}>Took</th>
                      <th className={`${TH} text-right`}>Rows</th>
                      <th className={TH}>Error</th>
                    </tr>
                  </thead>
                  <tbody>
                    {jobs.data.map((job) => (
                      <JobRow key={job.id} job={job} timezone={timezone} />
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <Empty>No refreshes yet.</Empty>
            )}
          </Card>
        </div>
        <div className="lg:col-span-2">
          <h2 className="mb-2 text-base font-semibold">Snapshots kept</h2>
          <Card>
            {snapshots.data?.length ? (
              <table className="w-full">
                <thead>
                  <tr>
                    <th className={TH}>Created</th>
                    <th className={`${TH} text-right`}>Rows</th>
                    <th className={`${TH} text-right`}>Size</th>
                  </tr>
                </thead>
                <tbody>
                  {snapshots.data.map((snapshot) => (
                    <tr key={snapshot.id} className={ROW}>
                      <td className={TD}>
                        {formatDateTime(snapshot.createdAt, timezone)}{" "}
                        {snapshot.current && <Badge tone="good">Current</Badge>}
                        <span className="block text-xs text-zinc-500">
                          {snapshot.mode === "rebuilt" ? "from raw data" : snapshot.mode}
                        </span>
                      </td>
                      <td className={`${TD} text-right tabular-nums`}>
                        {formatNumber(snapshot.rowCount)}
                      </td>
                      <td className={`${TD} text-right tabular-nums`}>
                        {formatBytes(snapshot.sizeBytes)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <Empty>None yet.</Empty>
            )}
          </Card>
        </div>
      </div>
    </div>
  );
}
