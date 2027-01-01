// A slicer on the canvas (ADR-041): what its field offers, and what is selected in it.
// Like the charts, it is drawn in the dashboard's colours and not in the app's.
import type { ReactNode } from "react";
import { useSlicerOffer } from "../../lib/dashboard";
import { levelsOf, selectedIn, selectionLabel, slicerName, withSelection } from "../../lib/slicers";
import type { TileProps } from "./ItemFrame";
import { Dropdown, Tiles, ValueList } from "./slicer/choices";
import { BetweenNumbers, DateRange } from "./slicer/ranges";
import type { SlicerProps } from "./slicer/shared";
import { RlsBadge, TileError, TileMessage } from "./Tile";

function Body({ slicer }: { slicer: SlicerProps }) {
  switch (slicer.item.slicer?.type) {
    case "dropdown":
      return <Dropdown slicer={slicer} />;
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

export function SlicerFrame(props: TileProps) {
  const { dashboardId, item, spec, source, state, onState, theme, calendar, editing } = props;
  const type = item.slicer?.type;
  const bound = levelsOf(item).length > 0;
  const offer = useSlicerOffer(dashboardId, item, spec, source, state, { enabled: bound });
  const selected = selectedIn(spec, state, item);
  const name = slicerName(item, offer.data?.label);
  const select = (next: unknown) => onState((now) => withSelection(spec, now, item, next));

  let body: ReactNode;
  if (!bound) {
    body = <TileMessage>{editing ? "Choose a field for this slicer in the panel on the right." : "This slicer has no field yet."}</TileMessage>;
  } else if (offer.isError) {
    body = <TileError error={offer.error} />;
  } else if (offer.data?.kind !== (type === "between" || type === "date" ? "bounds" : "values")) {
    body = <TileMessage>Loading...</TileMessage>; // or what the slicer offered before its type was changed
  } else {
    // A field or a type chosen in the editor starts afresh: nothing half typed stays.
    const key = JSON.stringify([type, item.slicer?.dateMode, item.bindings]);
    body = <Body key={key} slicer={{ ...props, name, offer: offer.data, selected, select }} />;
  }

  return (
    <div className="flex h-full flex-col p-3" style={{ background: theme.surface, color: theme.ink }}>
      <div className="mb-1.5 flex min-h-5 items-center gap-2">
        <h3 className="mr-auto truncate text-sm font-medium" style={{ color: theme.inkSecondary }} title={name}>
          {name}
        </h3>
        {offer.data?.rlsBypassed && <RlsBadge />}
        {item.slicer?.showClear !== false && (
          <button
            type="button"
            aria-label={`Clear ${name}`}
            className="rgl-no-drag rounded border px-1.5 py-0.5 text-xs"
            // Its place is kept, so nothing moves when something is selected.
            style={{ borderColor: theme.axis, color: theme.inkSecondary, visibility: selectionLabel(item, selected, calendar) === null ? "hidden" : "visible" }}
            onClick={() => select(null)}
          >
            Clear
          </button>
        )}
      </div>
      <div className="rgl-no-drag min-h-0 flex-1 overflow-auto">{body}</div>
    </div>
  );
}
