// A slicer on the canvas (ADR-041), and in a sheet on a phone (ADR-043): what its field
// offers, and what is selected in it. Like the charts, it is drawn in the dashboard's
// colours and not in the app's.
import type { ReactNode } from "react";
import { useContext, useRef } from "react";
import { isFixed, useSlicerOffer } from "../../lib/dashboard";
import { RestMayLoad, useNear } from "../../lib/loadOrder";
import { levelsOf, selectedIn, selectionLabel, slicerName, withSelection } from "../../lib/slicers";
import { Sheet } from "../Sheet";
import { Button } from "../ui";
import type { TileProps } from "./ItemFrame";
import { Dropdown, Tiles, ValueList } from "./slicer/choices";
import { BetweenNumbers, DateRange } from "./slicer/ranges";
import type { SlicerProps } from "./slicer/shared";
import { KeptAsItWas, Loading, RlsBadge, TileError, TileMessage } from "./Tile";

function Body({ slicer, inSheet }: { slicer: SlicerProps; inSheet?: boolean }) {
  switch (slicer.item.slicer?.type) {
    case "dropdown":
      // A sheet has the room for the list that a dropdown folds away.
      return inSheet ? <ValueList slicer={slicer} /> : <Dropdown slicer={slicer} />;
    case "tiles":
      return <Tiles slicer={slicer} />;
    case "between":
      return <BetweenNumbers slicer={slicer} />;
    case "date":
      return <DateRange slicer={slicer} />;
    default:
      return <ValueList slicer={slicer} />;
  }
}

function useSlicer(props: TileProps, { load, inSheet }: { load: boolean; inSheet?: boolean }) {
  const { dashboardId, item, spec, source, state, onState, calendar, editing } = props;
  const type = item.slicer?.type;
  const bound = levelsOf(item).length > 0;
  const fixed = isFixed(source, item.id);
  const offer = useSlicerOffer(dashboardId, item, spec, source, state, { enabled: bound && load });
  const selected = selectedIn(spec, state, item);
  const name = slicerName(item, offer.data?.label);
  const inWords = selectionLabel(item, selected, calendar);
  const select = (next: unknown) => onState((now) => withSelection(spec, now, item, next));

  let body: ReactNode;
  if (!bound) {
    body = <TileMessage>{editing ? "Choose a field for this slicer in the panel on the right." : "This slicer has no field yet."}</TileMessage>;
  } else if (offer.isError) {
    body = <TileError error={offer.error} />;
  } else if (fixed) {
    body = <KeptAsItWas chosen={inWords} />;
  } else if (offer.data?.kind !== (type === "between" || type === "date" ? "bounds" : "values")) {
    body = <Loading />; // or what the slicer offered before its type was changed
  } else {
    // A field or a type chosen in the editor starts afresh: nothing half typed stays.
    const key = JSON.stringify([type, item.slicer?.dateMode, item.bindings]);
    body = <Body key={key} slicer={{ ...props, name, offer: offer.data, selected, select }} inSheet={inSheet} />;
  }
  return {
    name,
    body,
    bypassed: offer.data?.rlsBypassed === true,
    chosen: inWords !== null,
    /** Absent where the slicer has no Clear. */
    clear: item.slicer?.showClear === false || fixed ? undefined : () => select(null),
  };
}

export function SlicerFrame(props: TileProps) {
  const { theme } = props;
  const box = useRef<HTMLDivElement>(null);
  const near = useNear(box);
  const rest = useContext(RestMayLoad);
  const { name, body, bypassed, chosen, clear } = useSlicer(props, { load: near || rest });
  return (
    <div ref={box} className="flex h-full flex-col p-3" style={{ background: theme.surface, color: theme.ink }}>
      <div className="mb-1.5 flex min-h-5 items-center gap-2">
        <h3 className="mr-auto truncate text-sm font-medium touch:line-clamp-2 touch:whitespace-normal" style={{ color: theme.inkSecondary }} title={name}>
          {name}
        </h3>
        {bypassed && <RlsBadge />}
        {clear && (
          <button
            type="button"
            aria-label={`Clear ${name}`}
            className="rgl-no-drag rounded border px-1.5 py-0.5 text-xs print:hidden touch:-my-2.5 touch:min-h-10 touch:px-3"
            // Its place is kept, so nothing moves when something is selected.
            style={{ borderColor: theme.axis, color: theme.inkSecondary, visibility: chosen ? "visible" : "hidden" }}
            onClick={clear}
          >
            Clear
          </button>
        )}
      </div>
      <div className="rgl-no-drag min-h-0 flex-1 overflow-auto">{body}</div>
    </div>
  );
}

/** What a tap on a slicer opens on a phone. */
export function SlicerSheet({ onClose, ...props }: TileProps & { onClose: () => void }) {
  const { name, body, bypassed, chosen, clear } = useSlicer(props, { load: true, inSheet: true });
  return (
    <Sheet
      title={name}
      theme={props.theme}
      onClose={onClose}
      action={
        clear && (
          <Button className="min-h-11" disabled={!chosen} onClick={clear}>
            Clear
          </Button>
        )
      }
    >
      {bypassed && (
        <p className="pb-2">
          <RlsBadge />
        </p>
      )}
      {body}
    </Sheet>
  );
}
