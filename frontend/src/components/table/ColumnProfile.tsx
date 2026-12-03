// One column of a dataset over the rows you may see: its type, empty values, distinct
// values, range, most common values, how its values are spread, and what the last
// refresh's data quality report says about it.
import { Suspense, lazy, useMemo } from "react";
import { formatCell, formatNumber } from "../../lib/format";
import { useChartTheme } from "../../lib/theme";
import { type ColumnProfile as Profile, useColumnProfile } from "../../lib/transforms";
import { ErrorNote } from "../ui";

// ECharts loads only when a profile draws a chart, so it stays out of the main bundle.
const EChart = lazy(() => import("../EChart").then((m) => ({ default: m.EChart })));

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <dt className="text-xs text-zinc-500">{label}</dt>
      <dd className="text-sm font-medium tabular-nums">{children}</dd>
    </div>
  );
}

function Distribution({ profile }: { profile: Profile }) {
  const theme = useChartTheme(undefined);
  const option = useMemo(
    () => ({
      animation: false,
      grid: { left: 36, right: 8, top: 8, bottom: 36 },
      tooltip: { trigger: "axis" },
      xAxis: {
        type: "category",
        data: profile.distribution.map((bin) => formatCell(bin.from, profile.type)),
        axisLabel: { color: theme.inkSecondary, fontSize: 10, rotate: 30 },
        axisLine: { lineStyle: { color: theme.axis } },
      },
      yAxis: {
        type: "value",
        axisLabel: { color: theme.inkSecondary, fontSize: 10 },
        splitLine: { lineStyle: { color: theme.grid } },
      },
      series: [{ type: "bar", name: "Rows", data: profile.distribution.map((bin) => bin.rows), itemStyle: { color: theme.palette[0] } }],
    }),
    [profile, theme],
  );
  if (profile.distribution.length === 0) return null;
  return (
    <div className="h-40">
      <Suspense fallback={null}>
        <EChart option={option} label={`How the values of ${profile.column} are spread`} />
      </Suspense>
    </div>
  );
}

export function ColumnProfile({ datasetId, column, snapshotId }: { datasetId: string; column: string; snapshotId?: string }) {
  const profile = useColumnProfile(datasetId, column, snapshotId);
  if (profile.isError) return <ErrorNote error={profile.error} />;
  const data = profile.data;
  if (!data || data.column !== column) return <p className="text-sm text-zinc-500">Looking at {column}...</p>;
  const share = (count: number) => (data.rows ? ` (${Math.round((count / data.rows) * 100)}%)` : "");
  const emptied = data.dataQuality?.emptied ?? [];
  const suggestions = data.dataQuality?.suggestions ?? [];
  return (
    <section aria-label={`Profile of ${column}`} className="space-y-3">
      <h3 className="text-sm font-semibold">
        {column} <span className="font-normal text-zinc-500">{data.type}</span>
      </h3>
      <dl className="grid grid-cols-2 gap-2">
        <Fact label="Rows">{formatNumber(data.rows)}</Fact>
        <Fact label="Empty (NULL)">
          {formatNumber(data.nulls)}
          {share(data.nulls)}
        </Fact>
        <Fact label="Distinct values">{formatNumber(data.distinctValues)}</Fact>
        <Fact label="Lowest">{data.min === null ? "none" : formatCell(data.min, data.type)}</Fact>
        <Fact label="Highest">{data.max === null ? "none" : formatCell(data.max, data.type)}</Fact>
      </dl>
      {data.rlsApplied && <p className="text-xs text-zinc-500">Row-level security applies to you: these are the rows you may see.</p>}
      <Distribution profile={data} />
      {data.mostCommon.length > 0 && (
        <table aria-label={`Most common values of ${column}`} className="w-full text-sm">
          <thead>
            <tr>
              <th className="text-left text-xs font-medium text-zinc-500">Most common</th>
              <th className="text-right text-xs font-medium text-zinc-500">Rows</th>
            </tr>
          </thead>
          <tbody>
            {data.mostCommon.map((item, index) => (
              <tr key={index}>
                <td className="max-w-40 truncate py-0.5">
                  {item.value === null ? <span className="text-zinc-400 italic">null</span> : formatCell(item.value, data.type)}
                </td>
                <td className="py-0.5 text-right tabular-nums">{formatNumber(item.rows)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {(emptied.length > 0 || suggestions.length > 0) && (
        <div className="rounded-md border border-amber-300 bg-amber-50 p-2 text-xs dark:border-amber-900 dark:bg-amber-950">
          <p className="font-medium">Data quality, from the last refresh</p>
          {emptied.map((item) => (
            <p key={item.column}>
              {formatNumber(item.count)} values were stored as empty (NULL) because they did not fit {item.type}
              {item.reasons.length > 0 && `: ${item.reasons.map((r) => r.reason).join(", ")}`}.
            </p>
          ))}
          {suggestions.map((item) => (
            <p key={item.column}>
              It looks like {item.type}
              {item.format ? ` written ${item.format}` : ""}: Change type can make it one.
            </p>
          ))}
        </div>
      )}
    </section>
  );
}
