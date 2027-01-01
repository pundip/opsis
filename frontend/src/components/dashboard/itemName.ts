// What to call an item in a list of them, for example where a filter applies.
import { type Item, bindingField } from "../../lib/dashboard";
import { isSlicer } from "../../lib/interactions";
import { slicerName } from "../../lib/slicers";
import type { Catalog } from "../../visuals/catalog";

export function itemName(item: Item, catalog: Catalog): string {
  if (isSlicer(item)) return `${slicerName(item)} (slicer)`;
  if (item.title) return item.title;
  const fields = Object.values(item.bindings ?? {})
    .flat()
    .map((binding) => bindingField(binding).split(".")[1]?.replace(/_/g, " "));
  const name = catalog.of(item)?.name ?? item.visual;
  return `${name} (${fields.slice(0, 3).join(", ") || item.id})`;
}
