// A page of a dashboard on a phone (ADR-043): what filters it in a row at the top, and its
// visuals one under another, at full width. lib/phone.ts says which, in what order, and how
// high. The editor's Phone layout shows the same page with tools on its tiles.
import { type ReactNode, useContext } from "react";
import type { Item } from "../../lib/dashboard";
import { onPhone, phoneHeight } from "../../lib/phone";
import { Printed } from "../../lib/printed";
import { ItemFrame, type TileProps } from "./ItemFrame";
import { PhoneFilters } from "./PhoneFilters";
import { Caption, Captions } from "./Tile";

interface Props extends Omit<TileProps, "item" | "editing" | "inPanel"> {
  page?: string;
  /** What to say when it shows nothing. */
  empty: ReactNode;
}

/** A tile is never higher than the screen, so that it can be seen whole, on its side too.
 * Where it is printed there is no screen. */
const FITS = "max(15rem, 100svh - 7rem)";

export function PhoneTile({ item, ...shared }: TileProps) {
  const height = phoneHeight(item, shared.spec.layout.rowHeight);
  const asHigh = useContext(Printed) || item.phone?.h !== undefined;
  return (
    <div
      data-item={item.id}
      className={`overflow-hidden rounded-lg border border-zinc-200 dark:border-zinc-800 ${height === undefined ? "grid min-h-22" : ""}`}
      style={height === undefined ? undefined : { height: asHigh ? height : `min(${height}px, ${FITS})` }}
    >
      <ItemFrame {...shared} item={item} view="phone" />
    </div>
  );
}

export function PhoneTiles({ items, ...shared }: Omit<Props, "page" | "empty"> & { items: Item[] }) {
  const captionOf = useContext(Captions);
  return (
    <div className="flex flex-col gap-3">
      {items.map((item) => {
        const caption = captionOf(item);
        const tile = <PhoneTile key={item.id} {...shared} item={item} />;
        if (!caption) return tile;
        return (
          <div key={item.id}>
            {tile}
            <Caption>{caption}</Caption>
          </div>
        );
      })}
    </div>
  );
}

export function PhonePage({ page, empty, ...shared }: Props) {
  const { slicers, tiles } = onPhone(shared.spec, page);
  return (
    <>
      <PhoneFilters {...shared} page={page} slicers={slicers} />
      {tiles.length === 0 ? empty : <PhoneTiles {...shared} items={tiles} />}
    </>
  );
}
