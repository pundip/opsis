// The lineage canvas (BUILD_BRIEF_V2 4.2): what reads what, from connections through
// datasets and transforms to the model's tables and dashboards. Loaded with its page.
import { Background, Controls, Handle, type Node, type NodeProps, Position, ReactFlow, ReactFlowProvider } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { memo, useMemo } from "react";
import { useNavigate } from "react-router-dom";
import { KIND_LABELS, NODE_HEIGHT, NODE_WIDTH, type Placed, linkOf, placeLineage } from "../../lib/lineageGraph";
import type { Lineage, LineageKind } from "../../lib/transforms";

const TONES: Record<LineageKind, string> = {
  connection: "border-zinc-400 bg-zinc-50 dark:bg-zinc-900",
  source: "border-sky-500 bg-sky-50 dark:bg-sky-950",
  transform: "border-violet-500 bg-violet-50 dark:bg-violet-950",
  table: "border-emerald-500 bg-emerald-50 dark:bg-emerald-950",
  dashboard: "border-amber-500 bg-amber-50 dark:bg-amber-950",
};

type LineageCard = Node<{ node: Placed }, "lineage">;

const Card = memo(function Card({ data }: NodeProps<LineageCard>) {
  const node = data.node;
  return (
    <div
      className={`rounded-md border-2 px-2 py-1 text-zinc-900 shadow-sm dark:text-zinc-100 ${TONES[node.kind]} ${node.kind === "source" || node.kind === "transform" ? (node.hasData ? "" : "border-dashed") : ""}`}
      style={{ width: NODE_WIDTH, height: NODE_HEIGHT }}
      aria-label={`${KIND_LABELS[node.kind]} ${node.name}`}
      title={`${KIND_LABELS[node.kind]} ${node.label}${node.hasData === false ? ": no data yet" : ""}`}
    >
      <Handle type="target" position={Position.Left} isConnectable={false} className="opacity-0" />
      <p className="text-[10px] tracking-wide text-zinc-500 uppercase">{KIND_LABELS[node.kind]}</p>
      <p className="truncate text-sm font-medium">{node.label}</p>
      <Handle type="source" position={Position.Right} isConnectable={false} className="opacity-0" />
    </div>
  );
});

const nodeTypes = { lineage: Card };

export default function LineageCanvas({ lineage, hidden }: { lineage: Lineage; hidden: Set<LineageKind> }) {
  const navigate = useNavigate();
  const { nodes, edges } = useMemo(() => {
    const placed = placeLineage(lineage, hidden);
    return {
      nodes: placed.nodes.map<LineageCard>((node) => ({
        id: node.id,
        type: "lineage",
        position: { x: node.x, y: node.y },
        data: { node },
        draggable: false,
        connectable: false,
      })),
      edges: placed.edges.map((edge) => ({ id: `${edge.from}->${edge.to}`, source: edge.from, target: edge.to, animated: false })),
    };
  }, [lineage, hidden]);
  return (
    <div className="h-[36rem] w-full">
      <ReactFlowProvider>
        <ReactFlow<LineageCard>
          nodes={nodes}
          edges={edges}
          nodeTypes={nodeTypes}
          fitView
          minZoom={0.2}
          nodesDraggable={false}
          nodesConnectable={false}
          elementsSelectable
          deleteKeyCode={null}
          proOptions={{ hideAttribution: true }}
          onNodeClick={(_event, node) => {
            const target = linkOf(node.data.node);
            if (target) navigate(target);
          }}
        >
          <Background />
          <Controls showInteractive={false} />
        </ReactFlow>
      </ReactFlowProvider>
    </div>
  );
}
