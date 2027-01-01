// An imported visual as a tile of a dashboard: the item's rows in the shape the visual
// gets, and what it asks for as the same selections and drill levels that the built-in
// visuals make.
import { useEffect, useMemo, useRef } from "react";
import { displayValue } from "../../lib/chartOptions";
import type { AppConfig } from "../../lib/config";
import { type CrossFilter, type Item, type ItemData, type Manifest, can } from "../../lib/dashboard";
import type { Grain } from "../../lib/semantic";
import type { ChartTheme } from "../../lib/theme";
import { fullConfig, missingRoles, selectable, visualData } from "../../visuals/sandbox/data";
import type { Selection } from "../../visuals/sandbox/messages";
import SandboxedVisual from "../../visuals/sandbox/SandboxedVisual";
import { TileMessage } from "./Tile";

interface Props {
  manifest: Manifest;
  item: Item;
  title: string;
  data: ItemData;
  /** The rows are still those of what the item was before its last change. */
  outdated: boolean;
  theme: ChartTheme;
  calendar: AppConfig["calendar"];
  /** Absent when the dashboard has cross-filtering off. */
  onSelect?: (selection: Selection | null, label: string) => void;
  selected?: CrossFilter;
  /** The periods its date can be grouped by. None when it is not grouped. */
  grains: Grain[];
  onDrill: (grain: Grain) => void;
  covered: boolean;
}

const LABELLED = 3;

export default function ImportedVisual(props: Props) {
  const { manifest, item, title, data, outdated, theme, calendar, onSelect, selected, grains, onDrill, covered } = props;
  const { bindings } = item;
  const made = useMemo(() => visualData(manifest, { bindings }, data), [manifest, bindings, data]);
  // A field that was just added has no rows yet: what was there stays until it has. The
  // visual is never given less than its manifest asks for.
  const last = useRef(made);
  useEffect(() => {
    if (!outdated) last.current = made;
  });
  const shown = outdated && missingRoles(manifest, made).length > 0 ? last.current : made;
  const missing = missingRoles(manifest, shown);
  if (missing.length > 0) return <TileMessage>{`This visual also needs: ${missing.join(", ")}.`}</TileMessage>;

  const select = (selection: Selection | null) => {
    if (!selection) return onSelect?.(null, "");
    const column = data.columns.find((entry) => entry.name === selection.field);
    const named = selection.values.slice(0, LABELLED).map((value) => displayValue(value, column, calendar));
    const more = selection.values.length - named.length;
    onSelect?.(selection, `${named.join(", ")}${more > 0 ? ` and ${more} more` : ""}`);
  };
  return (
    <SandboxedVisual
      manifest={manifest}
      title={title}
      data={shown}
      config={fullConfig(manifest, item.config)}
      theme={theme}
      calendar={calendar}
      selection={selected ? { field: selected.field, values: selected.values } : null}
      allowed={{
        select: !can(manifest, "crossFilter")
          ? '"crossFilter" is not in the capabilities of the manifest.'
          : onSelect
            ? selectable(data.columns ?? [])
            : "the dashboard has selecting a value in a visual switched off.",
        drill: !can(manifest, "drill")
          ? '"drill" is not in the capabilities of the manifest.'
          : grains.length > 0
            ? grains
            : "no date is grouped by period.",
        resize: can(manifest, "resize"),
      }}
      onSelect={select}
      onDrill={(grain) => onDrill(grain as Grain)}
      covered={covered}
    />
  );
}
