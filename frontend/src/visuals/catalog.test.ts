import { describe, expect, it } from "vitest";
import type { Item, Manifest } from "../lib/dashboard";
import { catalogOf, compareVersions, withVisual } from "./catalog";

const made = (version: string, extra: Partial<Manifest> = {}, enabled = true): Manifest => ({
  id: "acme_dots",
  name: "Dots",
  version,
  author: "Acme",
  description: "Dots.",
  roles: { x: { kind: "dimension", min: 1, max: 1 }, size: { kind: "measure", min: 0, max: 1 } },
  configSchema: { type: "object", properties: { colour: { default: "#111111" }, round: { default: true } } },
  package: { enabled, frame: `/visual-frames/acme_dots/${version}?v=1`, icon: null },
  ...extra,
});
const item: Item = { id: "v", visual: "acme_dots", visualVersion: "1.9.0", title: "T", position: { x: 1, y: 2, w: 3, h: 4 } };

describe("catalogOf", () => {
  const catalog = catalogOf([made("1.10.0"), made("2.0.0", {}, false), made("1.9.0"), { ...made("1.0.0"), id: "acme_arcs", name: "Arcs" }]);

  it("finds the visual of an item, in its own version", () => {
    expect(catalog.of(item)?.version).toBe("1.9.0");
    expect(catalog.of({ visual: "acme_dots" })?.version).toBe("1.10.0"); // the newest that is on
    expect(catalog.of({ visual: "acme_dots", visualVersion: "2.0.0" })?.package?.enabled).toBe(false);
    expect(catalog.of({ visual: "acme_dots", visualVersion: "3.0.0" })).toBeUndefined();
    expect(catalog.of({ visual: "nope" })).toBeUndefined();
    expect(catalog.of({ visual: "bar" })?.author).toBe("Opsis");
  });

  it("offers each once, and lists the versions", () => {
    expect(catalog.imported.map(({ name, version }) => `${name} ${version}`)).toEqual(["Arcs 1.0.0", "Dots 1.10.0"]);
    expect(catalog.builtIn.every((manifest) => !manifest.package)).toBe(true);
    expect(catalog.versions("acme_dots").map(({ version }) => version)).toEqual(["1.9.0", "1.10.0", "2.0.0"]);
  });

  it("compares versions by their numbers", () => {
    expect(["1.10.0", "1.9.9", "0.10.10", "1.9.0"].sort(compareVersions)).toEqual(["0.10.10", "1.9.0", "1.9.9", "1.10.0"]);
    expect(compareVersions("1.2.3", "1.2.3")).toBe(0);
  });
});

describe("withVisual", () => {
  const bound: Item = { ...item, bindings: { x: ["a.b"], y: ["a.c"] }, config: { colour: "#222222", old: 1 }, sort: [{ field: "a.b" }, { field: "a.c" }] };

  it("keeps what fits in another version of the same visual", () => {
    expect(withVisual(bound, made("2.0.0"))).toEqual({
      ...bound,
      visualVersion: "2.0.0",
      bindings: { x: ["a.b"] },
      config: { colour: "#222222", round: true },
      sort: [{ field: "a.b" }],
    });
  });

  it("starts the options again with another visual", () => {
    const bar = catalogOf([]).of({ visual: "bar" })!;
    const next = withVisual({ ...bound, bindings: { category: ["a.b"], x: ["a.c"] } }, bar);
    expect(next).toMatchObject({ visual: "bar", bindings: { category: ["a.b"] }, title: "T" });
    expect(next.visualVersion).toBeUndefined();
    expect(next.sort).toBeUndefined();
    expect(next.config).not.toHaveProperty("colour");
    expect(JSON.stringify(next)).not.toContain("visualVersion");
  });
});
