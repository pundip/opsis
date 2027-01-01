// One dashboard tile: fetches the item's data and renders its visual.
import { Suspense, useMemo, useState } from "react";
import type { AppConfig } from "../../lib/config";
import {
  type DataSource,
  type Item,
  type SetViewState,
  type Spec,
  type ViewState,
  bindingGrain,
  useItemData,
} from "../../lib/dashboard";
import { withSelected } from "../../lib/highlight";
import { GRAIN_LABELS, type Grain } from "../../lib/semantic";
import type { ChartTheme } from "../../lib/theme";
import { manifests, renderers } from "../../visuals/registry";
import { RlsBadge, TileError, TileMessage } from "./Tile";

const CALENDAR_LADDER: Grain[] = ["year", "quarter", "month", "week", "day"];
const FISCAL_LADDER: Grain[] = ["fiscal_year", "fiscal_quarter", "fiscal_month", "week", "day"];
const CHARTS = new Set(["bar", "line", "area", "combo", "pie", "scatter"]);

/** What every tile of a dashboard receives: a visual here, a slicer in SlicerFrame. */
export interface TileProps {
  dashboardId: string;
  item: Item;
  spec: Spec;
  source: DataSource;
  state: ViewState;
  onState: SetViewState;
  theme: ChartTheme;
  calendar: AppConfig["calendar"];
  editing?: boolean;
}

export function ItemFrame({ dashboardId, item, spec, source, state, onState, theme, calendar, editing }: TileProps) {
  const manifest = manifests[item.visual];
  const [asTable, setAsTable] = useState(false);
  const data = useItemData(dashboardId, item, spec, source, state);
  const shown = useMemo(() => (asTable && data.data ? withSelected(data.data) : data.data), [asTable, data.data]);
  const Renderer = renderers[asTable ? "table" : item.visual];
  const config = item.config ?? {};

  const grainBinding = Object.values(item.bindings ?? {}).flat().find((b) => bindingGrain(b));
  const baseGrain = grainBinding ? bindingGrain(grainBinding) : undefined;
  const grain = state.grains[item.id] ?? baseGrain;
  const ladder = baseGrain?.startsWith("fiscal") ? FISCAL_LADDER : CALENDAR_LADDER;
  const canDrill = Boolean(baseGrain && manifest?.capabilities?.drillDown);

  const own = state.cross.find((c) => c.source === item.id);
  const crossEnabled = Boolean(spec.interactions?.crossFilter && manifest?.capabilities?.crossFilter);
  const select = (field: string, value: unknown, label: string) =>
    onState((now) => {
      const rest = now.cross.filter((c) => c.source !== item.id);
      const same = now.cross.some((c) => c.source === item.id && c.field === field && c.values[0] === value);
      return { ...now, cross: same ? rest : [...rest, { field, values: [value as string | number | boolean], source: item.id, label }] };
    });

  const measureTitle = data.data?.columns
    ?.filter((c) => c.role === "measure")
    .map((c) => c.label ?? c.name)
    .join(", ");
  const title = item.title ?? (item.visual === "text" ? "" : measureTitle || manifest?.name || item.visual);

  let body: React.ReactNode;
  if (!manifest || !Renderer) {
    body = <TileMessage tone="error">There is no visual called "{item.visual}".</TileMessage>;
  } else if (data.isError) {
    body = <TileError error={data.error} />;
  } else if (!shown) {
    body = <TileMessage>Loading...</TileMessage>;
  } else if (shown.empty && item.visual !== "text") {
    body = <TileMessage>{editing ? "Choose fields for this visual in the panel on the right." : "This visual has no fields yet."}</TileMessage>;
  } else if (!shown.empty && shown.rows.length === 0) {
    body = <TileMessage>No data for the current filters.</TileMessage>;
  } else {
    body = (
      <Suspense fallback={<TileMessage>Loading...</TileMessage>}>
        <Renderer
          data={shown}
          item={item}
          config={config}
          theme={theme}
          calendar={calendar}
          onSelect={crossEnabled ? select : undefined}
          selected={own}
        />
      </Suspense>
    );
  }

  return (
    <div className="flex h-full flex-col p-3" style={{ background: theme.surface, color: theme.ink }}>
      {(title || canDrill || data.data?.rlsBypassed) && (
        <div className="mb-1.5 flex min-h-5 items-center gap-2">
          <h3 className="mr-auto truncate text-sm font-medium" style={{ color: theme.inkSecondary }} title={title}>
            {title}
          </h3>
          {data.data?.rlsBypassed && <RlsBadge />}
          {data.isFetching && data.data && <span className="text-xs text-zinc-500">Updating</span>}
          {canDrill && grain && (
            <select
              aria-label="Group dates by"
              value={grain}
              onChange={(event) => {
                const next = event.target.value as Grain;
                onState((now) => ({ ...now, grains: { ...now.grains, [item.id]: next } }));
              }}
              className="rgl-no-drag rounded border bg-transparent px-1 py-0.5 text-xs"
              style={{ borderColor: theme.axis, color: theme.inkSecondary }}
            >
              {ladder.map((option) => (
                <option key={option} value={option}>
                  {GRAIN_LABELS[option]}
                </option>
              ))}
            </select>
          )}
          {CHARTS.has(item.visual) && data.data && !data.data.empty && (
            <button
              type="button"
              onClick={() => setAsTable(!asTable)}
              className="rgl-no-drag rounded border px-1.5 py-0.5 text-xs"
              style={{ borderColor: theme.axis, color: theme.inkSecondary }}
              title="Switch between the chart and a table of the same data"
            >
              {asTable ? "Chart" : "Table"}
            </button>
          )}
        </div>
      )}
      <div className="rgl-no-drag min-h-0 flex-1">{body}</div>
    </div>
  );
}
