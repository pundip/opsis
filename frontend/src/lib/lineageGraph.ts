// Where the lineage view draws each node: sources on the left, then datasets,
// transforms in the order they read each other, the model's tables, and dashboards on
// the right (dagre, left to right).
import { Graph, layout as dagreLayout } from "@dagrejs/dagre";
import type { Lineage, LineageKind, LineageNode } from "./transforms";

export { KIND_LABELS } from "./transforms";

export const NODE_WIDTH = 190;
export const NODE_HEIGHT = 52;

export interface Placed extends LineageNode {
  x: number;
  y: number;
}

/** The nodes with their places, and only the edges whose ends are both shown. */
export function placeLineage(lineage: Lineage, hidden: Set<LineageKind> = new Set()): { nodes: Placed[]; edges: { from: string; to: string }[] } {
  const shown = lineage.nodes.filter((node) => !hidden.has(node.kind));
  const ids = new Set(shown.map((node) => node.id));
  const edges = lineage.edges.filter((edge) => ids.has(edge.from) && ids.has(edge.to));
  const graph = new Graph();
  graph.setGraph({ rankdir: "LR", nodesep: 18, ranksep: 70, marginx: 10, marginy: 10 });
  graph.setDefaultEdgeLabel(() => ({}));
  for (const node of shown) graph.setNode(node.id, { width: NODE_WIDTH, height: NODE_HEIGHT });
  for (const edge of edges) graph.setEdge(edge.from, edge.to);
  dagreLayout(graph);
  return {
    nodes: shown.map((node) => {
      const centre = graph.node(node.id);
      return { ...node, x: Math.round(centre.x - NODE_WIDTH / 2), y: Math.round(centre.y - NODE_HEIGHT / 2) };
    }),
    edges,
  };
}

/** Where a node's page is, if it has one. */
export function linkOf(node: LineageNode): string | null {
  if (node.kind === "transform" && node.datasetId) return `/transforms/${node.datasetId}`;
  if (node.kind === "source" && node.datasetId) return `/datasets/${node.datasetId}`;
  if (node.kind === "dashboard" && node.dashboardId) return `/dashboards/${node.dashboardId}`;
  if (node.kind === "table") return "/model";
  if (node.kind === "connection") return "/connections";
  return null;
}
