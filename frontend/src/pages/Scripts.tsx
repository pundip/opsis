// Python scripts as sources (FEATURE_SCRIPTS), for admins: what each fills, when it runs,
// and how its last run went.
import { Link, useNavigate } from "react-router-dom";
import { Button, Card, Empty, ErrorNote, PageHeader, ROW, StatusBadge, TD, TH } from "../components/ui";
import type { AppConfig } from "../lib/config";
import { timeAgo } from "../lib/format";
import { formatRun } from "../lib/operations";
import { useScripts } from "../lib/scripts";

export function Scripts({ config }: { config: AppConfig }) {
  const scripts = useScripts();
  const navigate = useNavigate();
  return (
    <div className="mx-auto max-w-5xl">
      <PageHeader
        title="Scripts"
        description="Python that gets data from anywhere: an API, a website, another system. Each table that a script saves can be a dataset."
        actions={
          <Button variant="primary" onClick={() => navigate("/scripts/new")}>
            New script
          </Button>
        }
      />
      <ErrorNote error={scripts.error} />
      {scripts.isSuccess && (
        <Card>
          {scripts.data.length === 0 ? (
            <Empty>No scripts yet. A new one starts from an example that you can change.</Empty>
          ) : (
            <table className="w-full">
              <thead>
                <tr>
                  <th className={TH}>Script</th>
                  <th className={TH}>Fills</th>
                  {config.features.scheduledRefresh && <th className={TH}>Next run</th>}
                  <th className={TH}>Last run</th>
                </tr>
              </thead>
              <tbody>
                {scripts.data.map((script) => (
                  <tr key={script.id} className={ROW}>
                    <td className={TD}>
                      <Link to={`/scripts/${script.id}`} className="font-medium text-brand underline">
                        {script.name}
                      </Link>
                    </td>
                    <td className={TD}>
                      {script.datasets.length === 0 && <span className="text-zinc-500">No dataset yet</span>}
                      {script.datasets.map((dataset) => (
                        <Link key={dataset.id} to={`/datasets/${dataset.id}`} className="mr-2 text-brand underline">
                          {dataset.label}
                        </Link>
                      ))}
                    </td>
                    {config.features.scheduledRefresh && (
                      <td className={TD}>
                        {script.schedule ? formatRun(script.schedule.nextRunAt, script.schedule.timezone) : "Not scheduled"}
                      </td>
                    )}
                    <td className={TD}>
                      {script.lastRun ? (
                        <>
                          <StatusBadge status={script.lastRun.status} />{" "}
                          <span className="text-xs text-zinc-500">{timeAgo(script.lastRun.createdAt)}</span>
                        </>
                      ) : (
                        "Not yet"
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      )}
    </div>
  );
}
