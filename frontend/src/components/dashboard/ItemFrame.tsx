// One dashboard tile: fetches the item's data and renders its visual. On a phone, and on
// any screen that is touched, it can also be opened full screen (ADR-043).
import { Suspense, lazy, useContext, useEffect, useId, useMemo, useRef, useState } from "react";
import type { AppConfig } from "../../lib/config";
import {
  type DataSource,
  type Item,
  type SetViewState,
  type Spec,
  type ViewState,
  bindingGrain,
  can,
  isFixed,
  useItemData,
} from "../../lib/dashboard";
import { onSpread } from "../../lib/fingers";
import { withSelected } from "../../lib/highlight";
import { RestMayLoad, useNear } from "../../lib/loadOrder";
import { useTouch } from "../../lib/screen";
import { GRAIN_LABELS, type Grain } from "../../lib/semantic";
import type { ChartTheme } from "../../lib/theme";
import { useCatalog } from "../../visuals/catalog";
import { renderers } from "../../visuals/registry";
import type { Selection } from "../../visuals/sandbox/messages";
import { Modal } from "../Sheet";
import { CloseIcon, ExpandIcon } from "../icons";
import { Caption, Captions, Loading, OverlapBadge, RlsBadge, TileError, TileMessage } from "./Tile";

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

interface FrameProps extends TileProps {
  /** On a phone the title opens the tile full screen, and what else it has is there. */
  view?: "phone" | "full";
  /** Full screen: the id its title gets, and what closes it. */
  heading?: string;
  onClose?: () => void;
}

export function ItemFrame({ view, heading, onClose, ...props }: FrameProps) {
  const { dashboardId, item, spec, source, state, onState, theme, calendar, editing, inPanel } = props;
  const manifest = useCatalog().of(item);
  const needsData = Object.keys(manifest?.roles ?? {}).length > 0;
  const fixed = isFixed(source, item.id);
  const caption = useContext(Captions)(item);
  const [asTable, setAsTable] = useState(false);
  const [open, setOpen] = useState(false);
  const touch = useTouch();
  const box = useRef<HTMLDivElement>(null);
  const near = useNear(box);
  const rest = useContext(RestMayLoad);
  const data = useItemData(dashboardId, item, spec, source, state, { enabled: near || rest || view === "full" });
  // A phone has little memory for pictures, so what it draws one of, it draws once it is near.
  const [seen, setSeen] = useState(view !== "phone");
  if (near && !seen) setSeen(true);
  const shown = useMemo(() => (asTable && data.data ? withSelected(data.data) : data.data), [asTable, data.data]);
  const Renderer = renderers[asTable ? "table" : item.visual];
  const config = item.config ?? {};

  const grainBinding = Object.values(item.bindings ?? {}).flat().find((b) => bindingGrain(b));
  const baseGrain = grainBinding ? bindingGrain(grainBinding) : undefined;
  const grain = state.grains[item.id] ?? baseGrain;
  const ladder = baseGrain?.startsWith("fiscal") ? FISCAL_LADDER : CALENDAR_LADDER;
  const canDrill = Boolean(baseGrain && can(manifest, "drill") && !fixed);

  const drill = (next: Grain) => onState((now) => ({ ...now, grains: { ...now.grains, [item.id]: next } }));

  const own = state.cross.find((c) => c.source === item.id);
  const crossEnabled = Boolean(spec.interactions?.crossFilter && can(manifest, "crossFilter") && !fixed);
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

  const hasPicture = CHARTS.has(item.visual) || Boolean(manifest?.package?.enabled);
  const hasRows = Boolean(shown && !shown.empty && shown.rows.length > 0 && !data.isError);
  const canOpen = (view === "phone" || (touch && view !== "full")) && !editing && hasRows && (hasPicture || item.visual === "table");
  useEffect(() => {
    if (canOpen) return onSpread(box.current!, () => setOpen(true));
  }, [canOpen]);

  let body: React.ReactNode;
  if (!manifest || !(Renderer || manifest.package)) {
    body = <TileMessage tone="error">{missingVisual(item)}</TileMessage>;
  } else if (manifest.package && !manifest.package.enabled) {
    body = <TileMessage>An admin has switched this visual off ({manifest.name} {manifest.version}).</TileMessage>;
  } else if (data.isError) {
    body = <TileError error={data.error} />;
  } else if (!shown || (hasPicture && !seen)) {
    body = <Loading />;
  } else if (shown.empty && needsData) {
    body = <TileMessage>{editing ? "Choose fields for this visual in the panel on the right." : "This visual has no fields yet."}</TileMessage>;
  } else if (!shown.empty && shown.rows.length === 0) {
    body = <TileMessage>No data for the current filters.</TileMessage>;
  } else if (!Renderer) {
    body = (
      <Suspense fallback={<Loading />}>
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
      <Suspense fallback={<Loading />}>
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

  const colours = { borderColor: theme.axis, color: theme.inkSecondary };
  const control = (sides: string) =>
    `rgl-no-drag rounded border text-xs print:hidden ${view === "full" ? "min-h-11 px-3" : `${sides} py-0.5 touch:min-h-10 touch:px-2.5`}`;
  const badges = (data.data?.rlsBypassed || data.data?.overlap) && (
    <>
      {data.data.rlsBypassed && <RlsBadge />}
      <OverlapBadge data={data.data} />
    </>
  );
  const updating = data.isFetching && data.data && <span className="text-xs text-zinc-500">Updating</span>;
  const controls = (
    <>
      {canDrill && grain && (
        <select
          aria-label="Group dates by"
          value={grain}
          onChange={(event) => drill(event.target.value as Grain)}
          className={`${control("px-1")} bg-transparent`}
          style={{ ...colours, colorScheme: theme.mode }}
        >
          {ladder.map((option) => (
            <option key={option} value={option}>
              {GRAIN_LABELS[option]}
            </option>
          ))}
        </select>
      )}
      {hasPicture && data.data && !data.data.empty && (
        <button
          type="button"
          onClick={() => setAsTable(!asTable)}
          className={control("px-1.5")}
          style={colours}
          title="Switch between the chart and a table of the same data"
        >
          {asTable ? "Chart" : "Table"}
        </button>
      )}
    </>
  );

  let header: React.ReactNode;
  if (view === "full") {
    header = (
      <div className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-1">
        <h2 id={heading} className="min-w-0 flex-1 basis-40 text-base font-medium break-words" style={{ color: theme.inkSecondary }}>
          {title}
        </h2>
        <div className="order-3 flex w-full flex-wrap items-center gap-2 sm:order-none sm:w-auto">
          {controls}
          {own && (
            <button type="button" className={control("px-1.5")} style={colours} onClick={() => selectAll(null, "")}>
              Filtering by {own.label} <span aria-hidden>×</span>
            </button>
          )}
          {badges}
          {updating}
        </div>
        <button type="button" aria-label="Close full screen" className="-mr-2 grid size-11 shrink-0 place-items-center self-start" onClick={onClose}>
          <CloseIcon />
        </button>
      </div>
    );
  } else if (view === "phone") {
    header = (title || badges) && (
      <div className={`flex min-h-5 items-center gap-2 ${canOpen ? "mb-4" : "mb-1"}`}>
        <h3 className="mr-auto min-w-0 flex-1 text-sm font-medium" style={{ color: theme.inkSecondary }}>
          {canOpen ? (
            <button
              type="button"
              aria-label={`${title}: full screen`}
              aria-haspopup="dialog"
              // Its place to tap is larger than its text, by as much above as below.
              className="-my-3 flex min-h-11 w-full items-center gap-2 py-3 text-left"
              onClick={() => setOpen(true)}
            >
              <span className="mr-auto line-clamp-3 print:line-clamp-none">{title}</span>
              {updating}
              <span className="print:hidden">
                <ExpandIcon />
              </span>
            </button>
          ) : (
            <span className="line-clamp-3 print:line-clamp-none">{title}</span>
          )}
        </h3>
        {badges}
      </div>
    );
  } else {
    header = (title || canDrill || badges) && (
      <div className="mb-1.5 flex min-h-5 items-center gap-2">
        <h3
          className="mr-auto truncate text-sm font-medium print:overflow-visible print:whitespace-normal touch:line-clamp-2 touch:whitespace-normal"
          style={{ color: theme.inkSecondary }}
          title={title}
        >
          {title}
        </h3>
        {badges}
        {updating}
        {controls}
        {canOpen && (
          <button
            type="button"
            aria-label={`${title}: full screen`}
            aria-haspopup="dialog"
            className="rgl-no-drag -my-1 -mr-2 grid size-10 shrink-0 place-items-center print:hidden"
            style={{ color: theme.inkSecondary }}
            onClick={() => setOpen(true)}
          >
            <ExpandIcon />
          </button>
        )}
      </div>
    );
  }

  return (
    <div ref={box} className="flex h-full flex-col p-3" style={{ background: theme.surface, color: theme.ink }}>
      {header}
      {/* Two fingers open it, and do not zoom the page. */}
      <div className={`rgl-no-drag min-h-0 flex-1 ${canOpen ? "[touch-action:pan-x_pan-y]" : ""}`}>{body}</div>
      {view === "full" && caption && <Caption>{caption}</Caption>}
      {open && <FullScreen {...props} onClose={() => setOpen(false)} />}
    </div>
  );
}

/** The same tile over the whole screen. It starts as the chart, whatever the tile shows. */
function FullScreen(props: TileProps & { onClose: () => void }) {
  const heading = useId();
  return (
    <Modal labelledBy={heading} onClose={props.onClose} className="opsis-full">
      <ItemFrame {...props} view="full" heading={heading} />
    </Modal>
  );
}
