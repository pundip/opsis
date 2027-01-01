// Phone layout, in the editor (ADR-043): a page as a phone shows it, to choose what is on
// it, in what order, and how high. All of that is in `phone` of each item. The places on
// wider screens are not touched.
import { type KeyboardEvent, type PointerEvent, type ReactNode, useEffect, useRef, useState } from "react";
import type { Item, Spec } from "../../lib/dashboard";
import { isArranged, movePhone, onPhone, resetPhone, rowsIn, setPhone } from "../../lib/phone";
import { slicerName } from "../../lib/slicers";
import { useCatalog } from "../../visuals/catalog";
import { Button } from "../ui";
import type { TileProps } from "./ItemFrame";
import { PhoneFilters } from "./PhoneFilters";
import { PhoneTile } from "./PhonePage";
import { itemName } from "./itemName";

export interface PhoneArranging {
  selected: string | null;
  onSelect: (id: string) => void;
  onSpec: (change: (spec: Spec) => Spec) => void;
  onDone: () => void;
}

type Shared = Omit<TileProps, "item" | "editing" | "inPanel">;

interface Props extends Shared, PhoneArranging {
  page?: string;
  empty: ReactNode;
}

const MOST_ROWS = 100;
/** How near the edge of the phone it starts to scroll, for what is dragged there. */
const EDGE = 48;

const SMALL = "grid h-7 min-w-7 place-items-center rounded px-1 hover:bg-zinc-200 touch:h-11 touch:min-w-10 disabled:opacity-30 dark:hover:bg-zinc-700";

function Tool({ label, disabled, onClick, children }: { label: string; disabled?: boolean; onClick: () => void; children: ReactNode }) {
  return (
    <button type="button" aria-label={label} title={label} disabled={disabled} className={SMALL} onClick={onClick}>
      {children}
    </button>
  );
}

export function PhoneLayout({ page, empty, selected, onSelect, onSpec, onDone, ...shared }: Props) {
  const { spec } = shared;
  const catalog = useCatalog();
  const { slicers, tiles, hidden } = onPhone(spec, page);
  const move = (item: Item, to: number) => onSpec((now) => movePhone(now, page, item.id, to));
  const show = (item: Item, shown: boolean) => onSpec((now) => setPhone(now, item.id, { hidden: !shown }));
  const name = (item: Item) => itemName(item, catalog);

  // A tile is dragged by its bar. It stays where it is, and a line says where it would go.
  const screen = useRef<HTMLDivElement>(null);
  const finger = useRef(0);
  const [moving, setMoving] = useState<{ from: number; to: number } | null>(null);
  const dragging = moving !== null;
  const follow = () =>
    setMoving((now) => {
      if (!now) return now;
      const middles = [...screen.current!.querySelectorAll("[data-arranged]")].map((tile) => {
        const { top, height } = tile.getBoundingClientRect();
        return top + height / 2;
      });
      const above = middles.filter((middle) => middle < finger.current).length;
      const to = above > now.from ? above - 1 : above;
      return to === now.to ? now : { ...now, to };
    });
  useEffect(() => {
    if (!dragging) return;
    const timer = setInterval(() => {
      const { top, bottom } = screen.current!.getBoundingClientRect();
      const by = finger.current < top + EDGE ? -12 : finger.current > bottom - EDGE ? 12 : 0;
      if (by === 0) return;
      screen.current!.scrollBy(0, by);
      follow();
    }, 16);
    return () => clearInterval(timer);
  }, [dragging]);
  const grip = (from: number) => ({
    onPointerDown: (event: PointerEvent) => {
      if (event.button !== 0) return;
      event.currentTarget.setPointerCapture(event.pointerId);
      finger.current = event.clientY;
      setMoving({ from, to: from });
    },
    onPointerMove: (event: PointerEvent) => {
      finger.current = event.clientY;
      follow();
    },
    onPointerUp: () => {
      if (moving && moving.to !== moving.from) move(tiles[moving.from]!, moving.to);
      setMoving(null);
    },
    onPointerCancel: () => setMoving(null),
    onKeyDown: (event: KeyboardEvent) => {
      if (event.key === "Escape") setMoving(null);
    },
  });

  return (
    <div className="space-y-4">
      <div role="status" className="flex flex-wrap items-center gap-2 rounded-md border border-sky-300 bg-sky-50 px-3 py-2 text-sm dark:border-sky-900 dark:bg-sky-950/50">
        <span className="mr-auto max-w-prose">
          What a phone shows of this page. Drag a visual by its bar to move it, and by its lower edge to change its height. Wider screens keep their own layout.
        </span>
        <Button disabled={!isArranged(spec, page)} title="Everything, in the order it is read, as high as it is here" onClick={() => onSpec((now) => resetPhone(now, page))}>
          Back to automatic
        </Button>
        <Button onClick={onDone}>Done</Button>
      </div>
      <div className="flex flex-wrap items-start justify-center gap-6">
        <section aria-label="This page on a phone" className="w-[398px] max-w-full overflow-hidden rounded-3xl border-4 border-zinc-300 bg-zinc-50 dark:border-zinc-700 dark:bg-zinc-950">
          <div ref={screen} className="h-[clamp(26rem,100vh-23rem,48rem)] overflow-y-auto [scrollbar-width:thin]">
            <div className="p-3">
              {/* To look at: its buttons would open over the whole window. */}
              <div inert className="contents">
                <PhoneFilters {...shared} page={page} slicers={slicers} />
              </div>
              {tiles.length === 0 && empty}
              <ol className="flex flex-col gap-3">
                {tiles.map((item, index) => (
                  <li key={item.id} data-arranged className={`relative ${moving?.from === index ? "opacity-50" : ""}`}>
                    {moving && moving.to === index && moving.from !== index && (
                      <div aria-hidden className={`absolute inset-x-0 z-10 h-1 rounded-full bg-brand ${moving.to < moving.from ? "-top-2" : "-bottom-2"}`} />
                    )}
                    <Arranged
                      {...shared}
                      item={item}
                      name={name(item)}
                      least={catalog.of(item)?.minSize?.h ?? 1}
                      selected={selected === item.id}
                      onSelect={() => onSelect(item.id)}
                      onHeight={(h) => onSpec((now) => setPhone(now, item.id, { h }))}
                      grip={grip(index)}
                      dragging={dragging}
                    >
                      <Tool label={`Move ${name(item)} up`} disabled={index === 0} onClick={() => move(item, index - 1)}>
                        ↑
                      </Tool>
                      <Tool label={`Move ${name(item)} down`} disabled={index === tiles.length - 1} onClick={() => move(item, index + 1)}>
                        ↓
                      </Tool>
                      <Tool label={`Hide ${name(item)} on phones`} onClick={() => show(item, false)}>
                        Hide
                      </Tool>
                    </Arranged>
                  </li>
                ))}
              </ol>
            </div>
          </div>
        </section>
        {slicers.length + hidden.length > 0 && (
          <div className="w-72 space-y-5 text-sm">
            {slicers.length > 0 && (
              <ItemList title="Slicers" hint="Buttons at the top of the page, which stay in sight.">
                {slicers.map((item, index) => (
                  <Entry key={item.id} name={slicerName(item)} onSelect={() => onSelect(item.id)}>
                    <Tool label={`Move ${name(item)} up`} disabled={index === 0} onClick={() => move(item, index - 1)}>
                      ↑
                    </Tool>
                    <Tool label={`Move ${name(item)} down`} disabled={index === slicers.length - 1} onClick={() => move(item, index + 1)}>
                      ↓
                    </Tool>
                    <Tool label={`Hide ${name(item)} on phones`} onClick={() => show(item, false)}>
                      Hide
                    </Tool>
                  </Entry>
                ))}
              </ItemList>
            )}
            {hidden.length > 0 && (
              <ItemList title="Not on phones" hint="What a hidden slicer selects still filters the page, and the phone says so.">
                {hidden.map((item) => (
                  <Entry key={item.id} name={name(item)} onSelect={() => onSelect(item.id)}>
                    <Tool label={`Show ${name(item)} on phones`} onClick={() => show(item, true)}>
                      Show
                    </Tool>
                  </Entry>
                ))}
              </ItemList>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

interface ArrangedProps extends Shared {
  item: Item;
  name: string;
  /** The fewest rows that its visual can be drawn in. */
  least: number;
  selected: boolean;
  onSelect: () => void;
  onHeight: (rows: number) => void;
  /** What its bar listens to. */
  grip: object;
  dragging: boolean;
  children: ReactNode;
}

/** A tile of the phone, with a bar over it and an edge under it to take it by. */
function Arranged({ item, name, least, selected, onSelect, onHeight, grip, dragging, children, ...shared }: ArrangedProps) {
  const { rowHeight } = shared.spec.layout;
  const box = useRef<HTMLDivElement>(null);
  const rows = (pixels: number) => Math.min(MOST_ROWS, Math.max(least, rowsIn(pixels, rowHeight)));
  // While its edge is pulled it shows the height, which is one change once it is let go.
  const pull = useRef<{ y: number; height: number } | null>(null);
  const [pulled, setPulled] = useState<number | null>(null);
  const step = (by: number) => onHeight(Math.min(MOST_ROWS, Math.max(least, rowsIn(box.current!.offsetHeight, rowHeight) + by)));
  const letGo = () => {
    if (pull.current && pulled !== null) onHeight(pulled);
    pull.current = null;
    setPulled(null);
  };
  return (
    <>
      <div role="group" aria-label={`${name}, on a phone`} className="mb-1 flex items-center rounded-md bg-zinc-200/60 text-xs text-zinc-700 dark:bg-zinc-800 dark:text-zinc-300">
        <button
          type="button"
          title="Drag to move"
          className={`mr-auto flex min-w-0 touch-none items-center gap-1.5 self-stretch pl-2 text-left ${dragging ? "cursor-grabbing" : "cursor-grab"}`}
          onClick={onSelect}
          {...grip}
        >
          <span aria-hidden>⠿</span>
          <span className="truncate">{name}</span>
        </button>
        <Tool label={`Make ${name} shorter`} onClick={() => step(-1)}>
          −
        </Tool>
        <Tool label={`Make ${name} taller`} onClick={() => step(1)}>
          +
        </Tool>
        {children}
      </div>
      <div ref={box} className={`rounded-lg ${selected ? "ring-2 ring-brand/60" : ""}`} onClick={onSelect}>
        <div inert>
          <PhoneTile {...shared} item={pulled === null ? item : { ...item, phone: { ...item.phone, h: pulled } }} editing />
        </div>
      </div>
      <div
        aria-hidden
        title="Drag to change the height"
        className="mx-auto mt-0.5 h-2 w-24 cursor-ns-resize touch-none rounded-full bg-zinc-300 touch:h-5 dark:bg-zinc-700"
        onPointerDown={(event) => {
          if (event.button !== 0) return;
          event.currentTarget.setPointerCapture(event.pointerId);
          pull.current = { y: event.clientY, height: box.current!.offsetHeight };
        }}
        onPointerMove={(event) => {
          if (pull.current) setPulled(rows(pull.current.height + event.clientY - pull.current.y));
        }}
        onPointerUp={letGo}
        onPointerCancel={() => {
          pull.current = null;
          setPulled(null);
        }}
      />
    </>
  );
}

function ItemList({ title, hint, children }: { title: string; hint: string; children: ReactNode }) {
  return (
    <section aria-label={title}>
      <h3 className="font-medium">{title}</h3>
      <p className="mb-1.5 text-xs text-zinc-500">{hint}</p>
      <ol className="divide-y divide-zinc-200 rounded-md border border-zinc-200 bg-white dark:divide-zinc-800 dark:border-zinc-800 dark:bg-zinc-900">{children}</ol>
    </section>
  );
}

function Entry({ name, onSelect, children }: { name: string; onSelect: () => void; children: ReactNode }) {
  return (
    <li className="flex items-center px-1 py-0.5 text-xs">
      <button type="button" className="mr-auto min-h-7 min-w-0 truncate px-1.5 text-left text-sm touch:min-h-11" onClick={onSelect}>
        {name}
      </button>
      {children}
    </li>
  );
}
