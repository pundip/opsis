// The visuals this page knows: those built in, and the imported ones it was told of. An
// imported visual has versions side by side, and an item names the one it uses. Tested in
// catalog.test.ts.
import { createContext, useContext } from "react";
import type { Item, Manifest } from "../lib/dashboard";
import { manifests, visualList } from "./registry";

type Used = Pick<Item, "visual" | "visualVersion">;

export interface Catalog {
  /** The visual of an item. undefined when Opsis does not have it, or not in this version. */
  of: (item: Used) => Manifest | undefined;
  /** What to choose from: of an imported visual, its newest version that is switched on. */
  builtIn: Manifest[];
  imported: Manifest[];
  /** The installed versions of an imported visual, oldest first. */
  versions: (visual: string) => Manifest[];
}

const parts = (version: string) => version.split(".").map(Number);

/** Before (negative), the same, or after: 1.9.0 comes before 1.10.0. */
export function compareVersions(a: string, b: string): number {
  const [one, other] = [parts(a), parts(b)];
  return one.map((part, at) => part - (other[at] ?? 0)).find((difference) => difference !== 0) ?? 0;
}

export function catalogOf(packages: Manifest[]): Catalog {
  const byKey = new Map(packages.map((manifest) => [`${manifest.id}@${manifest.version}`, manifest]));
  const sorted = [...byKey.values()].sort((a, b) => compareVersions(a.version, b.version));
  const newest = new Map(sorted.filter((manifest) => manifest.package?.enabled).map((manifest) => [manifest.id, manifest]));
  return {
    of: ({ visual, visualVersion }) =>
      manifests[visual] ?? (visualVersion ? byKey.get(`${visual}@${visualVersion}`) : newest.get(visual)),
    builtIn: visualList,
    imported: [...newest.values()].sort((a, b) => a.name.localeCompare(b.name)),
    versions: (visual) => sorted.filter((manifest) => manifest.id === visual),
  };
}

export const CatalogContext = createContext<Catalog>(catalogOf([]));
export const useCatalog = (): Catalog => useContext(CatalogContext);

/** An item as another visual, or as another version of its own: with the fields and the
 * options that the new one has a place for. */
export function withVisual(item: Item, next: Manifest): Item {
  const known = next.configSchema.properties ?? {};
  const bindings = Object.fromEntries(Object.entries(item.bindings ?? {}).filter(([role]) => role in next.roles));
  const defaults = Object.fromEntries(
    Object.entries(known).flatMap(([name, option]) => (option.default === undefined ? [] : [[name, option.default]])),
  );
  const kept = item.visual === next.id ? Object.fromEntries(Object.entries(item.config ?? {}).filter(([name]) => name in known)) : {};
  const bound = new Set(Object.values(bindings).flat().map((binding) => (typeof binding === "string" ? binding : binding.field)));
  return {
    ...item,
    visual: next.id,
    visualVersion: next.package ? next.version : undefined,
    bindings,
    config: { ...defaults, ...kept },
    sort: item.visual === next.id ? item.sort?.filter((entry) => bound.has(entry.field)) : undefined,
  };
}
