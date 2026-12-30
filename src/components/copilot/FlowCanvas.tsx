import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import ELK, { type ElkExtendedEdge, type ElkNode, type ElkPoint } from 'elkjs/lib/elk-api.js';
import elkWorkerUrl from 'elkjs/lib/elk-worker.min.js?url';
import {
  Background,
  BaseEdge,
  Controls,
  Handle,
  MarkerType,
  Position,
  ReactFlow,
  type Edge,
  type EdgeProps,
  type Node,
  type NodeProps,
  type ReactFlowInstance,
} from '@xyflow/react';
import { Check } from 'lucide-react';
import { useFoliaStore } from '../../stores/useFoliaStore';

export interface FlowNode {
  id: string;
  label: string;
  sublabel?: string;
  /** Monospaced annotation, e.g. a tensor shape. */
  mono?: string;
  emphasis?: boolean;
  done?: boolean;
  clickable?: boolean;
  title?: string;
}

export interface FlowEdge {
  id: string;
  source: string;
  target: string;
  label?: string;
}

type CardData = FlowNode & { active: boolean; horizontal: boolean } & Record<string, unknown>;
type CardNode = Node<CardData, 'card'>;

/** Stacked layouts have width to spare, so wider cards keep them short and the text larger once fitted. */
const NODE_WIDTH = { stacked: 300, sideways: 232 };
/** Layout runs in a worker: it stays out of the bundle and never blocks the interface. */
const elk = new ELK({ workerUrl: elkWorkerUrl });

function nodeHeight(n: FlowNode, width: number): number {
  const lines = (text: string, charWidth: number) =>
    Math.min(3, Math.ceil((text.length * charWidth) / (width - 26)));
  return 20 + lines(n.label, 8) * 19 + (n.sublabel ? lines(n.sublabel, 6.9) * 17 + 2 : 0) + (n.mono ? 19 : 0);
}

const Card: React.FC<NodeProps<CardNode>> = ({ data }) => (
  <div
    data-tip={data.title}
    className={`flex h-full flex-col justify-center rounded-lg border px-3 text-left transition-[border-color,background-color,box-shadow] duration-200 ${
      data.active || data.emphasis
        ? 'border-accent bg-accent-soft shadow-[0_0_0_1px_var(--accent)]'
        : 'border-line-strong bg-elevated'
    } ${data.clickable ? 'cursor-pointer hover:border-accent' : 'cursor-default'}`}
  >
    <Handle type="target" position={data.horizontal ? Position.Left : Position.Top} />
    <div className="flex items-start gap-1.5 text-[15px] font-medium leading-[19px] text-ink">
      <span className="line-clamp-3 min-w-0 flex-1">{data.label}</span>
      {data.done && <Check className="mt-0.5 size-3.5 shrink-0 text-ok" />}
    </div>
    {data.sublabel && <div className="mt-0.5 line-clamp-3 text-[13.5px] leading-[17px] text-ink-2">{data.sublabel}</div>}
    {data.mono && <div className="mt-0.5 truncate font-mono text-[12.5px] leading-[17px] text-accent">{data.mono}</div>}
    <Handle type="source" position={data.horizontal ? Position.Right : Position.Bottom} />
  </div>
);

interface Route {
  points: ElkPoint[];
  label?: ElkPoint;
}

type RoutedEdge = Edge<Route & Record<string, unknown>, 'routed'>;

const CORNER = 8;

/** Orthogonal polyline with softened corners. */
function roundedPath(points: ElkPoint[]): string {
  const toward = (from: ElkPoint, to: ElkPoint) => {
    const length = Math.hypot(to.x - from.x, to.y - from.y) || 1;
    const k = Math.min(CORNER, length / 2) / length;
    return `${from.x + (to.x - from.x) * k} ${from.y + (to.y - from.y) * k}`;
  };
  return points
    .map((p, i) => {
      if (i === 0) return `M ${p.x} ${p.y}`;
      const next = points[i + 1];
      return next ? `L ${toward(p, points[i - 1])} Q ${p.x} ${p.y} ${toward(p, next)}` : `L ${p.x} ${p.y}`;
    })
    .join(' ');
}

/** Draws the route ELK planned, which never crosses a node; React Flow's own edge paths can. */
const Routed: React.FC<EdgeProps<RoutedEdge>> = ({
  id,
  data,
  label,
  style,
  markerEnd,
  sourceX,
  sourceY,
  targetX,
  targetY,
  labelStyle,
  labelBgStyle,
  labelBgPadding,
}) => {
  const points = data?.points.length
    ? data.points
    : [
        { x: sourceX, y: sourceY },
        { x: targetX, y: targetY },
      ];
  const middle = {
    x: (points[0].x + points[points.length - 1].x) / 2,
    y: (points[0].y + points[points.length - 1].y) / 2,
  };
  const at = data?.label || middle;
  return (
    <BaseEdge
      id={id}
      path={roundedPath(points)}
      markerEnd={markerEnd}
      style={style}
      label={label}
      labelX={at.x}
      labelY={at.y}
      labelStyle={labelStyle}
      labelBgStyle={labelBgStyle}
      labelBgPadding={labelBgPadding}
    />
  );
};

const nodeTypes = { card: Card };
const edgeTypes = { routed: Routed };

interface Layout {
  positions: Record<string, ElkPoint>;
  routes: Record<string, Route>;
  horizontal: boolean;
  nodeWidth: number;
}

/** Lay the graph out both ways and keep whichever stays larger inside the stage. */
async function layoutGraph(nodes: FlowNode[], edges: FlowEdge[], stage: { width: number; height: number }) {
  // ELK gives a labelled edge its own layer, which applies the layer spacing twice.
  const labelled = edges.some((e) => e.label);
  const run = async (horizontal: boolean) => {
    const nodeWidth = horizontal ? NODE_WIDTH.sideways : NODE_WIDTH.stacked;
    const layerGap = horizontal ? (labelled ? 26 : 56) : labelled ? 20 : 44;
    const graph: ElkNode = {
      id: 'root',
      layoutOptions: {
        'elk.algorithm': 'layered',
        'elk.direction': horizontal ? 'RIGHT' : 'DOWN',
        'elk.edgeRouting': 'ORTHOGONAL',
        'elk.spacing.nodeNode': '28',
        'elk.spacing.edgeNode': '16',
        'elk.layered.spacing.nodeNodeBetweenLayers': String(layerGap),
        'elk.layered.nodePlacement.strategy': 'NETWORK_SIMPLEX',
      },
      children: nodes.map((n) => ({ id: n.id, width: nodeWidth, height: nodeHeight(n, nodeWidth) })),
      edges: edges.map<ElkExtendedEdge>((e) => ({
        id: e.id,
        sources: [e.source],
        targets: [e.target],
        labels: e.label ? [{ text: e.label, width: e.label.length * 6.5 + 10, height: 18 }] : [],
      })),
    };
    const out = await elk.layout(graph);
    const fit = Math.min(stage.width / (out.width || 1), stage.height / (out.height || 1));
    const positions = Object.fromEntries((out.children || []).map((c) => [c.id, { x: c.x || 0, y: c.y || 0 }]));
    const routes: Record<string, Route> = {};
    for (const edge of out.edges || []) {
      const section = edge.sections?.[0];
      const label = edge.labels?.[0];
      routes[edge.id] = {
        points: section ? [section.startPoint, ...(section.bendPoints || []), section.endPoint] : [],
        label:
          label?.x !== undefined && label.y !== undefined
            ? { x: label.x + (label.width || 0) / 2, y: label.y + (label.height || 0) / 2 }
            : undefined,
      };
    }
    return { positions, routes, horizontal, nodeWidth, fit };
  };
  const [down, right] = await Promise.all([run(false), run(true)]);
  return right.fit > down.fit ? right : down;
}

const FIT = { padding: 0.06, maxZoom: 1.2 };

export const FlowCanvas: React.FC<{
  nodes: FlowNode[];
  edges: FlowEdge[];
  activeNodeIds?: string[];
  activeEdgeIds?: string[];
  onNodeClick?: (id: string) => void;
  onPaneClick?: () => void;
  label: string;
  /** Inside a scrolling page: the wheel keeps scrolling the page instead of zooming the diagram. */
  embedded?: boolean;
}> = ({ nodes, edges, activeNodeIds, activeEdgeIds, onNodeClick, onPaneClick, label, embedded }) => {
  const isDark = useFoliaStore((s) => s.isDark);
  const stageRef = useRef<HTMLDivElement>(null);
  const flowRef = useRef<ReactFlowInstance<CardNode, RoutedEdge> | null>(null);
  const [layout, setLayout] = useState<Layout | null>(null);

  // Models occasionally reference nodes that do not exist; ELK rejects the whole graph if one slips through.
  const safeEdges = useMemo(() => {
    const ids = new Set(nodes.map((n) => n.id));
    const seen = new Set<string>();
    return edges.filter((e) => {
      if (!ids.has(e.source) || !ids.has(e.target) || seen.has(e.id)) return false;
      seen.add(e.id);
      return true;
    });
  }, [nodes, edges]);

  useEffect(() => {
    let live = true;
    const box = stageRef.current?.getBoundingClientRect();
    layoutGraph(nodes, safeEdges, { width: box?.width || 900, height: box?.height || 520 })
      .then((res) => live && setLayout(res))
      .catch(() => {
        if (!live) return;
        const positions = Object.fromEntries(nodes.map((n, i) => [n.id, { x: (i % 3) * 280, y: Math.floor(i / 3) * 130 }]));
        setLayout({ positions, routes: {}, horizontal: false, nodeWidth: NODE_WIDTH.sideways });
      });
    return () => {
      live = false;
    };
  }, [nodes, safeEdges]);

  const refit = useCallback(() => {
    if (stageRef.current?.clientWidth) void flowRef.current?.fitView(FIT);
  }, []);

  useEffect(() => {
    if (!stageRef.current) return;
    const ro = new ResizeObserver(() => requestAnimationFrame(refit));
    ro.observe(stageRef.current);
    return () => ro.disconnect();
  }, [refit]);

  useEffect(() => {
    const frame = requestAnimationFrame(refit);
    return () => cancelAnimationFrame(frame);
  }, [layout, refit]);

  const rfNodes = useMemo<CardNode[]>(() => {
    if (!layout) return [];
    const active = new Set(activeNodeIds || []);
    return nodes.map((n) => ({
      id: n.id,
      type: 'card',
      position: layout.positions[n.id] || { x: 0, y: 0 },
      width: layout.nodeWidth,
      height: nodeHeight(n, layout.nodeWidth),
      data: {
        ...n,
        active: active.has(n.id),
        horizontal: layout.horizontal,
      },
    }));
  }, [layout, nodes, activeNodeIds]);

  const rfEdges = useMemo<RoutedEdge[]>(() => {
    const active = new Set(activeEdgeIds || []);
    return safeEdges.map((e) => {
      const on = active.has(e.id);
      const color = on ? 'var(--accent)' : 'var(--ink-3)';
      return {
        id: e.id,
        source: e.source,
        target: e.target,
        label: e.label,
        type: 'routed',
        data: { ...(layout?.routes[e.id] || { points: [] }) },
        animated: on,
        markerEnd: { type: MarkerType.ArrowClosed, color, width: 14, height: 14 },
        style: { stroke: color, strokeWidth: on ? 2 : 1.25, opacity: on ? 1 : 0.85 },
        labelStyle: { fontSize: 12, fill: 'var(--ink-2)' },
        labelBgStyle: { fill: 'var(--bg-canvas)' },
        labelBgPadding: [5, 2],
      };
    });
  }, [safeEdges, activeEdgeIds, layout]);

  return (
    <div
      ref={stageRef}
      className="size-full"
      role="figure"
      aria-label={label}
      aria-busy={!layout}
      onKeyDown={(e) => {
        // React Flow only selects a focused node on Enter; here that has to open it, as a click does.
        if (!onNodeClick || (e.key !== 'Enter' && e.key !== ' ')) return;
        const id = (e.target as HTMLElement).closest<HTMLElement>('.react-flow__node')?.dataset.id;
        if (!id) return;
        e.preventDefault();
        onNodeClick(id);
      }}
    >
      {!layout && <div className="skeleton m-4 h-[calc(100%-2rem)]" aria-hidden />}
      {layout && (
        <ReactFlow
          nodes={rfNodes}
          edges={rfEdges}
          nodeTypes={nodeTypes}
          edgeTypes={edgeTypes}
          colorMode={isDark ? 'dark' : 'light'}
          onInit={(instance) => {
            flowRef.current = instance;
          }}
          onNodeClick={(_e, node) => onNodeClick?.(node.id)}
          onPaneClick={() => onPaneClick?.()}
          zoomOnScroll={!embedded}
          preventScrolling={!embedded}
          nodesDraggable={false}
          nodesFocusable={Boolean(onNodeClick)}
          edgesFocusable={false}
          nodesConnectable={false}
          fitView
          fitViewOptions={FIT}
          minZoom={0.2}
          maxZoom={2}
          proOptions={{ hideAttribution: false }}
        >
          <Background gap={22} size={1} color="var(--line-strong)" />
          <Controls showInteractive={false} position="top-right" />
        </ReactFlow>
      )}
    </div>
  );
};
