import { useEffect, useMemo, useRef, useState } from "react";
import type { Graph, Scope } from "../api";
import type { Ctx } from "../App";
import { colorOf, KindPicker, ScopePicker } from "./common";
import { NewEntryForm } from "./NewEntryForm";

type Node = { id: string; title: string; kind: string; x: number; y: number; vx: number; vy: number; degree: number };

function layout(g: Graph, previous: Map<string, Node>): Node[] {
  const degree = new Map<string, number>();
  for (const l of g.links) {
    degree.set(l.from_id, (degree.get(l.from_id) ?? 0) + 1);
    degree.set(l.to_id, (degree.get(l.to_id) ?? 0) + 1);
  }
  const nodes = g.entries.map((e, i) => {
    const old = previous.get(e.id);
    const angle = i * 2.399;
    const r = 30 * Math.sqrt(i + 1);
    return {
      id: e.id,
      title: e.title,
      kind: e.kind,
      x: old?.x ?? Math.cos(angle) * r,
      y: old?.y ?? Math.sin(angle) * r,
      vx: 0,
      vy: 0,
      degree: degree.get(e.id) ?? 0,
    };
  });
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const edges = g.links.map((l) => [byId.get(l.from_id)!, byId.get(l.to_id)!] as const).filter(([a, b]) => a && b);
  const steps = Math.min(300, 60 + nodes.length * 2);
  for (let step = 0; step < steps; step++) {
    const heat = 1 - step / steps;
    for (let i = 0; i < nodes.length; i++) {
      const a = nodes[i];
      for (let j = i + 1; j < nodes.length; j++) {
        const b = nodes[j];
        let dx = a.x - b.x;
        let dy = a.y - b.y;
        let d2 = dx * dx + dy * dy;
        if (d2 < 0.01) {
          dx = Math.random() - 0.5;
          dy = Math.random() - 0.5;
          d2 = 0.5;
        }
        if (d2 > 160000) continue;
        const f = 1800 / d2;
        a.vx += dx * f;
        a.vy += dy * f;
        b.vx -= dx * f;
        b.vy -= dy * f;
      }
    }
    for (const [a, b] of edges) {
      const dx = b.x - a.x;
      const dy = b.y - a.y;
      const d = Math.sqrt(dx * dx + dy * dy) || 1;
      const f = (d - 90) * 0.02;
      a.vx += (dx / d) * f;
      a.vy += (dy / d) * f;
      b.vx -= (dx / d) * f;
      b.vy -= (dy / d) * f;
    }
    for (const n of nodes) {
      n.vx -= n.x * 0.004;
      n.vy -= n.y * 0.004;
      const v = Math.min(12 * heat + 0.5, Math.hypot(n.vx, n.vy));
      const speed = Math.hypot(n.vx, n.vy) || 1;
      n.x += (n.vx / speed) * v;
      n.y += (n.vy / speed) * v;
      n.vx *= 0.5;
      n.vy *= 0.5;
    }
  }
  return nodes;
}

type View = { x: number; y: number; k: number };

export function GraphView({ ctx, selected }: { ctx: Ctx; selected: string | null }) {
  const { api, onError, open, changed } = ctx;
  const [scope, setScope] = useState<Scope>("all");
  const [kind, setKind] = useState("");
  const [graph, setGraph] = useState<Graph | null>(null);
  const [adding, setAdding] = useState(false);
  const [view, setView] = useState<View>({ x: 0, y: 0, k: 1 });
  const [hover, setHover] = useState<string | null>(null);
  const placed = useRef(new Map<string, Node>());
  const svg = useRef<SVGSVGElement>(null);
  const pointers = useRef(new Map<number, { x: number; y: number }>());
  const moved = useRef(false);

  useEffect(() => {
    api.graph(scope, kind).then(setGraph).catch(onError);
  }, [api, scope, kind, changed, onError]);

  const nodes = useMemo(() => {
    if (!graph) return [];
    const n = layout(graph, placed.current);
    placed.current = new Map(n.map((x) => [x.id, x]));
    return n;
  }, [graph]);
  const byId = useMemo(() => new Map(nodes.map((n) => [n.id, n])), [nodes]);
  const labels = useMemo(() => new Map(graph?.types.map((t) => [t.id, t.label]) ?? []), [graph]);
  const near = useMemo(() => {
    const focus = hover ?? selected;
    if (!focus || !graph) return null;
    const s = new Set([focus]);
    for (const l of graph.links) {
      if (l.from_id === focus) s.add(l.to_id);
      if (l.to_id === focus) s.add(l.from_id);
    }
    return s;
  }, [hover, selected, graph]);

  useEffect(() => {
    const el = svg.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const r = el.getBoundingClientRect();
      const px = e.clientX - r.left - r.width / 2;
      const py = e.clientY - r.top - r.height / 2;
      setView((v) => {
        const k = Math.min(4, Math.max(0.15, v.k * Math.exp(-e.deltaY * 0.0015)));
        return { k, x: px - ((px - v.x) * k) / v.k, y: py - ((py - v.y) * k) / v.k };
      });
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, [graph]);

  const down = (e: React.PointerEvent) => {
    pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    moved.current = false;
  };
  const move = (e: React.PointerEvent) => {
    const p = pointers.current;
    const last = p.get(e.pointerId);
    if (!last) return;
    if (p.size === 2) {
      const [a, b] = [...p.values()];
      const before = Math.hypot(a.x - b.x, a.y - b.y);
      p.set(e.pointerId, { x: e.clientX, y: e.clientY });
      const [c, d] = [...p.values()];
      const after = Math.hypot(c.x - d.x, c.y - d.y);
      if (before > 0) setView((v) => ({ ...v, k: Math.min(4, Math.max(0.15, (v.k * after) / before)) }));
      moved.current = true;
      return;
    }
    const dx = e.clientX - last.x;
    const dy = e.clientY - last.y;
    if (!moved.current && Math.abs(dx) + Math.abs(dy) <= 3) return;
    if (!moved.current) (e.currentTarget as Element).setPointerCapture(e.pointerId);
    moved.current = true;
    p.set(e.pointerId, { x: e.clientX, y: e.clientY });
    setView((v) => ({ ...v, x: v.x + dx, y: v.y + dy }));
  };
  const up = (e: React.PointerEvent) => {
    pointers.current.delete(e.pointerId);
  };

  const kinds = useMemo(() => [...new Set(graph?.entries.map((e) => e.kind) ?? [])].sort(), [graph]);
  const rect = svg.current?.getBoundingClientRect();
  const w = rect?.width ?? 800;
  const h = rect?.height ?? 600;

  return (
    <div className="graph-page">
      <div className="toolbar">
        <ScopePicker value={scope} onChange={setScope} />
        <KindPicker value={kind} kinds={kind && !kinds.includes(kind) ? [...kinds, kind] : kinds} onChange={setKind} />
        <button className="secondary" onClick={() => setView({ x: 0, y: 0, k: 1 })}>
          Center
        </button>
        <button className="primary" onClick={() => setAdding(true)}>
          Add
        </button>
      </div>
      {adding && (
        <NewEntryForm
          ctx={ctx}
          onDone={(id) => {
            setAdding(false);
            if (id) open(id);
          }}
        />
      )}
      {graph && graph.entries.length === 0 ? (
        <div className="empty">
          <h2>Nothing here yet</h2>
          <p className="muted">
            Amy fills this in as she reads your documents and chats, or add something yourself. Everything starts private: only you see it, and Amy
            uses it to help you.
          </p>
        </div>
      ) : (
        <svg
          ref={svg}
          className="graph"
          onPointerDown={down}
          onPointerMove={move}
          onPointerUp={up}
          onPointerCancel={up}
          viewBox={`${-w / 2} ${-h / 2} ${w} ${h}`}
        >
          <g transform={`translate(${view.x} ${view.y}) scale(${view.k})`}>
            {graph?.links.map((l) => {
              const a = byId.get(l.from_id);
              const b = byId.get(l.to_id);
              if (!a || !b) return null;
              const lit = near?.has(l.from_id) && near.has(l.to_id);
              return (
                <g key={l.id} className={`edge ${near && !lit ? "dim" : ""}`}>
                  <line x1={a.x} y1={a.y} x2={b.x} y2={b.y} />
                  {(lit || view.k > 1.6) && (
                    <text x={(a.x + b.x) / 2} y={(a.y + b.y) / 2}>
                      {labels.get(l.type) ?? l.type}
                    </text>
                  )}
                </g>
              );
            })}
            {nodes.map((n) => {
              const r = 6 + Math.min(10, Math.sqrt(n.degree) * 3);
              return (
                <g
                  key={n.id}
                  className={`node ${n.id === selected ? "selected" : ""} ${near && !near.has(n.id) ? "dim" : ""}`}
                  transform={`translate(${n.x} ${n.y})`}
                  onPointerEnter={() => setHover(n.id)}
                  onPointerLeave={() => setHover(null)}
                  onClick={() => {
                    if (!moved.current) open(n.id);
                  }}
                >
                  <circle r={r} style={{ fill: colorOf(n.kind) }} />
                  {(view.k > 0.6 || near?.has(n.id)) && (
                    <text y={r + 13}>{n.title.length > 28 ? `${n.title.slice(0, 27)}…` : n.title}</text>
                  )}
                </g>
              );
            })}
          </g>
        </svg>
      )}
    </div>
  );
}
