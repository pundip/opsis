import { Fragment } from "react";
import { Link } from "react-router-dom";
import type { AppConfig, Me } from "../lib/config";
import { type Dataset, type Job, useDatasets, useJobs } from "../lib/data";
import { SCRIPT_JOB } from "../lib/scripts";
import { BUILD_JOB, chainsOf } from "../lib/transforms";
import { Card, Empty, ErrorNote, PageHeader, TH } from "../components/ui";
import { JobRow } from "./DatasetDetail";

function Name({ job, dataset, scripts }: { job: Job; dataset: Dataset | undefined; scripts: boolean }) {
  if (job.type === SCRIPT_JOB) {
    return (
      <>
        <span className="text-xs text-zinc-500">Run of </span>
        {scripts ? (
          <Link to={`/scripts/${job.scriptId ?? ""}`} className="text-brand underline">
            {job.script}
          </Link>
        ) : (
          job.script
        )}
      </>
    );
  }
  const kind = job.type === BUILD_JOB ? "Build" : "Refresh";
  if (!dataset) return <span className="text-zinc-500">{kind} of a deleted dataset</span>;
  return (
    <>
      <span className="text-xs text-zinc-500">{kind} of </span>
      <Link
        to={dataset.kind === "transform" ? `/transforms/${dataset.id}` : `/datasets/${dataset.id}`}
        className="text-brand underline"
      >
        {dataset.label}
      </Link>
    </>
  );
}

/** What started a chain of builds. */
function started(job: Job, dataset: Dataset | undefined): string {
  if (job.type === SCRIPT_JOB) return `run of the script ${job.script ?? ""}`;
  return `${job.type === BUILD_JOB ? "build" : "refresh"} of ${dataset?.label ?? "a deleted dataset"}`;
}

export function Jobs({ config, me }: { config: AppConfig; me: Me }) {
  const jobs = useJobs();
  const datasets = useDatasets();
  const byId = new Map(datasets.data?.map((d) => [d.id, d]));
  const scripts = config.features.scripts && me.permissions.includes("scripts:manage");
  const dataset = (job: Job) => (job.datasetId ? byId.get(job.datasetId) : undefined);

  return (
    <div className="mx-auto max-w-5xl">
      <PageHeader
        title="Jobs"
        description={`Background work, newest first. Jobs run ${
          config.jobRunner === "inline" ? "inside the app" : "in the worker container"
        }, one at a time${config.features.scripts ? ", and scripts beside them" : ""}. A change to a dataset or transform builds the transforms that read it, each after what it reads: those builds are shown together as a chain.`}
      />
      <ErrorNote error={jobs.error} />
      <Card>
        {jobs.data?.length ? (
          <div className="overflow-x-auto">
            <table className="w-full">
              <thead>
                <tr>
                  <th className={TH}>Dataset</th>
                  <th className={TH}>Status</th>
                  <th className={TH}>Requested</th>
                  <th className={TH}>Took</th>
                  <th className={`${TH} text-right`}>Rows</th>
                  <th className={TH}>Error</th>
                </tr>
              </thead>
              <tbody>
                {chainsOf(jobs.data).map((group) => {
                  if (group.chainId === null || group.jobs.length === 1) {
                    const job = group.jobs[0]!;
                    return <JobRow key={job.id} job={job} timezone={config.calendar.timezone} name={<Name job={job} dataset={dataset(job)} scripts={scripts} />} />;
                  }
                  // Listed newest first: the chain started with the oldest.
                  const ordered = [...group.jobs].reverse();
                  const first = ordered[0]!;
                  return (
                    <Fragment key={group.chainId}>
                      <tr className="border-t border-zinc-200 bg-zinc-50 dark:border-zinc-800 dark:bg-zinc-900" aria-label={`Chain of ${ordered.length} jobs`}>
                        <td colSpan={6} className="px-3 py-1.5 text-xs text-zinc-600 dark:text-zinc-400">
                          A chain of {ordered.length} jobs, started by the {started(first, dataset(first))}. Each ran after
                          what it reads.
                        </td>
                      </tr>
                      {ordered.map((job, index) => (
                        <JobRow
                          key={job.id}
                          job={job}
                          timezone={config.calendar.timezone}
                          name={
                            <span className="flex items-center gap-1">
                              <span className="text-xs text-zinc-400 tabular-nums" aria-hidden>
                                {index + 1}.
                              </span>
                              <span>
                                <Name job={job} dataset={dataset(job)} scripts={scripts} />
                              </span>
                            </span>
                          }
                        />
                      ))}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <Empty>No jobs have run yet.</Empty>
        )}
      </Card>
    </div>
  );
}
