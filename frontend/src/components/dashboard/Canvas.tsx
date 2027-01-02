// The grid of one page. Read-only when viewing; draggable and resizable when editing.
import { type ReactNode, useContext, useLayoutEffect, useState } from "react";
import ReactGridLayout, { type Layout, useContainerWidth } from "react-grid-layout";
import "react-grid-layout/css/styles.css";
import type { Item, Position } from "../../lib/dashboard";
import { isSlicer } from "../../lib/interactions";
import { GAP } from "../../lib/phone";
import { useCatalog } from "../../visuals/catalog";
import { ItemFrame, type TileProps } from "./ItemFrame";
import { SlicerFrame } from "./SlicerFrame";
import { Caption, Captions } from "./Tile";

const SLICER_MIN = { w: 2, h: 2 };

export interface CanvasEditing {
  selected: string | null;
  onSelect: (id: string) => void;
  onLayout: (positions: Record<string, Position>) => void;
  /** What goes on top of a tile while interactions are edited. Nothing moves then. */
  above?: (item: Item) => ReactNode;
}

interface Props extends Omit<TileProps, "item" | "editing" | "inPanel"> {
  /** The items of the page shown. `spec` has those of every page. */
  items: Item[];
  editing?: CanvasEditing;
}

export function Canvas({ items, editing, ...shared }: Props) {
  const { spec } = shared;
  const catalog = useCatalog();
  // Measured first. Otherwise the grid is drawn 1,280 px wide, and then slides into place.
  const { width, containerRef, mounted } = useContainerWidth({ measureBeforeMount: true });
  const movable = Boolean(editing && !editing.above);
  // What is said under a tile goes between it and the next one. The highest of these decides
  // how far the rows are apart, and they are made so that no tile is lower for it.
  const captionOf = useContext(Captions);
  const [under, setUnder] = useState(0);
  useLayoutEffect(() => {
    const captions = containerRef.current?.querySelectorAll<HTMLElement>("[data-caption]") ?? [];
    setUnder(Math.max(0, ...[...captions].map((caption) => caption.offsetHeight)));
  }, [captionOf, containerRef, items, mounted, width]);
  const lowest = Math.min(...items.map((item) => item.position.h));
  const grid = { rowHeight: spec.layout.rowHeight + (under > 0 ? under / lowest - under : 0), margin: [GAP, GAP + under] as const };
  const layout: Layout = items.map((item) => {
    const min = isSlicer(item) ? SLICER_MIN : catalog.of(item)?.minSize;
    return { i: item.id, ...item.position, minW: min?.w ?? 1, minH: min?.h ?? 1 };
  });

  const changed = (next: Layout) => {
    if (!editing) return;
    const positions: Record<string, Position> = {};
    let moved = false;
    for (const entry of next) {
      const before = items.find((item) => item.id === entry.i)?.position;
      if (!before) continue;
      positions[entry.i] = { x: entry.x, y: entry.y, w: entry.w, h: entry.h };
      if (before.x !== entry.x || before.y !== entry.y || before.w !== entry.w || before.h !== entry.h) moved = true;
    }
    if (moved) editing.onLayout(positions);
  };

  return (
    <div ref={containerRef} className={movable ? "opsis-canvas-editing" : undefined} style={under > 0 ? { paddingBottom: under } : undefined}>
      {mounted && (
        <ReactGridLayout
          width={width}
          layout={layout}
          gridConfig={{ cols: spec.layout.columns, ...grid, containerPadding: [0, 0] }}
          dragConfig={{ enabled: movable, cancel: ".rgl-no-drag" }}
          resizeConfig={{ enabled: movable }}
          // Only a finished drag or resize is an edit. The grid also reports
          // its own compaction (after a removal or an undo), and recording
          // that would bury the real step in the undo history.
          onDragStop={changed}
          onResizeStop={changed}
        >
          {items.map((item) => {
            const selected = editing?.selected === item.id;
            const Frame = isSlicer(item) ? SlicerFrame : ItemFrame;
            const look = `flex flex-col overflow-hidden rounded-lg border ${selected ? "border-brand ring-2 ring-brand/40" : "border-zinc-200 dark:border-zinc-800"} ${movable ? "cursor-move" : ""}`;
            const caption = captionOf(item);
            if (caption) {
              return (
                <div key={item.id} data-item={item.id}>
                  <div className={`h-full ${look}`}>
                    <div className="min-h-0 flex-1">
                      <Frame {...shared} item={item} />
                    </div>
                  </div>
                  <Caption>{caption}</Caption>
                </div>
              );
            }
            return (
              <div key={item.id} data-item={item.id} className={`scroll-my-16 ${look}`}>
                {editing?.above?.(item)}
                {/* The grid library owns the outer element's mouse handlers, so
                    selection lives on this inner one. Enter or Space selects too. */}
                <div
                  className="min-h-0 flex-1"
                  role={editing ? "button" : undefined}
                  aria-pressed={editing ? selected : undefined}
                  aria-label={editing ? `Select ${isSlicer(item) ? "slicer" : "visual"} ${item.title ?? item.id}` : undefined}
                  tabIndex={editing ? 0 : undefined}
                  // Not while capturing: that would redraw a slicer's checkbox as it was
                  // before its own handler heard of the click.
                  onClick={editing ? () => editing.onSelect(item.id) : undefined}
                  onKeyDown={
                    editing
                      ? (event) => {
                          if (event.target === event.currentTarget && (event.key === "Enter" || event.key === " ")) {
                            event.preventDefault();
                            editing.onSelect(item.id);
                          }
                        }
                      : undefined
                  }
                >
                  <Frame {...shared} item={item} editing={Boolean(editing)} inPanel={selected} />
                </div>
              </div>
            );
          })}
        </ReactGridLayout>
      )}
    </div>
  );
}
