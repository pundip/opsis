// One dashboard tile: fetches the item's data and renders its visual.
import { Suspense, lazy, useMemo, useState } from "react";
import type { AppConfig } from "../../lib/config";
import {
  type DataSource,
  type Item,
  type SetViewState,
  type Spec,
  type ViewState,
  bindingGrain,
  can,
  useItemData,
} from "../../lib/dashboard";
import { withSelected } from "../../lib/highlight";
import { GRAIN_LABELS, type Grain } from "../../lib/semantic";
import type { ChartTheme } from "../../lib/theme";
import { useCatalog } from "../../visuals/catalog";
import { renderers } from "../../visuals/registry";
import type { Selection } from "../../visuals/sandbox/messages";
import { RlsBadge, TileError, TileMessage } from "./Tile";

const ImportedVisual = lazy(() => import("./ImportedVisual"));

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
  /** In the editor: whether the panel shows this item. */
  inPanel?: boolean;
}

/** Why an item has no visual. */
export const missingVisual = ({ visual, visualVersion }: Item): string =>
  visualVersion
    ? `Version ${visualVersion} of the visual "${visual}" is not installed. An admin can import it again.`
    : `There is no visual called "${visual}".`;

export function ItemFrame({ dashboardId, item, spec, source, state, onState, theme, calendar, editing, inPanel }: TileProps) {
  const manifest = useCatalog().of(item);
  const needsData = Object.keys(manifest?.roles ?? {}).length > 0;
  const [asTable, setAsTable] = useState(false);
  const data = useItemData(dashboardId, item, spec, source, state);
  const shown = useMemo(() => (asTable && data.data ? withSelected(data.data) : data.data), [asTable, data.data]);
  const Renderer = renderers[asTable ? "table" : item.visual];
  const config = item.config ?? {};

  const grainBinding = Object.values(item.bindings ?? {}).flat().find((b) => bindingGrain(b));
  const baseGrain = grainBinding ? bindingGrain(grainBinding) : undefined;
  const grain = state.grains[item.id] ?? baseGrain;
  const ladder = baseGrain?.startsWith("fiscal") ? FISCAL_LADDER : CALENDAR_LADDER;
  const canDrill = Boolean(baseGrain && can(manifest, "drill"));

  const drill = (next: Grain) => onState((now) => ({ ...now, grains: { ...now.grains, [item.id]: next } }));

  const own = state.cross.find((c) => c.source === item.id);
  const crossEnabled = Boolean(spec.interactions?.crossFilter && can(manifest, "crossFilter"));
  const select = (field: string, value: unknown, label: string) =>
    onState((now) => {
      const rest = now.cross.filter((c) => c.source !== item.id);
      const same = now.cross.some((c) => c.source === item.id && c.field === field && c.values[0] === value);
      return { ...now, cross: same ? rest : [...rest, { field, values: [value as string | number | boolean], source: item.id, label }] };
    });
  const selectAll = (selection: Selection | null, label: string) =>
    onState((now) => {
      const rest = now.cross.filter((c) => c.source !== item.id);
      return { ...now, cross: selection ? [...rest, { ...selection, source: item.id, label }] : rest };
    });

  const measureTitle = data.data?.columns
    ?.filter((c) => c.role === "measure")
    .map((c) => c.label ?? c.name)
    .join(", ");
  // What an imported visual shows is more than its measures, such as open, high, low and close.
  const name = manifest?.package ? manifest.name : measureTitle || manifest?.name || item.visual;
  const title = item.title ?? (item.visual === "text" ? "" : name);

  let body: React.ReactNode;
  if (!manifest || !(Renderer || manifest.package)) {
    body = <TileMessage tone="error">{missingVisual(item)}</TileMessage>;
  } else if (manifest.package && !manifest.package.enabled) {
    body = <TileMessage>An admin has switched this visual off ({manifest.name} {manifest.version}).</TileMessage>;
  } else if (data.isError) {
    body = <TileError error={data.error} />;
  } else if (!shown) {
    body = <TileMessage>Loading...</TileMessage>;
  } else if (shown.empty && needsData) {
    body = <TileMessage>{editing ? "Choose fields for this visual in the panel on the right." : "This visual has no fields yet."}</TileMessage>;
  } else if (!shown.empty && shown.rows.length === 0) {
    body = <TileMessage>No data for the current filters.</TileMessage>;
  } else if (!Renderer) {
    body = (
      <Suspense fallback={<TileMessage>Loading...</TileMessage>}>
        <ImportedVisual
          manifest={manifest}
          item={item}
          title={title || manifest.name}
          data={shown}
          outdated={data.isPlaceholderData}
          theme={theme}
          calendar={calendar}
          onSelect={crossEnabled || !can(manifest, "crossFilter") ? selectAll : undefined}
          selected={own}
          grains={canDrill ? ladder : []}
          onDrill={drill}
          covered={Boolean(editing && !inPanel)}
        />
      </Suspense>
    );
  } else {
    body = (
      <Suspense fallback={<TileMessage>Loading...</TileMessage>}>
        <Renderer
          data={shown}
          item={item}
          // The options are the visual's own, and mean nothing to the table.
          config={asTable ? {} : config}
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
              onChange={(event) => drill(event.target.value as Grain)}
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
          {(CHARTS.has(item.visual) || manifest?.package?.enabled) && data.data && !data.data.empty && (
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
