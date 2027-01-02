import { useEffect, useMemo, useRef, useState } from "react";
import type { Graph, GraphSource, MapLayout, Scope } from "../api";
import type { Ctx } from "../App";
import { BUBBLE, layout, roomFor, type LayoutIn, type LayoutOut } from "../layout";
import { appName, openInApp } from "../openInApp";
import { colorOf, KindPicker, ScopePicker } from "./common";
import { NewEntryForm } from "./NewEntryForm";

/** Past this many entries, the Grouped map shows one bubble per kind (AMY-154). */
const GROUP_OVER = 300;

/** The map's three layouts: one bubble per kind past GROUP_OVER, every entry inside its kind's bubble, or every entry on one free map. */
const LAYOUTS: { id: MapLayout; label: string; hint: string }[] = [
  { id: "grouped", label: "Grouped", hint: "One bubble per kind when there are many entries" },
  { id: "clustered", label: "Clustered", hint: "Every entry, inside its kind's bubble" },
  { id: "everything", label: "Everything", hint: "Every entry on one map" },
];

const LAYOUT_KEY = "brain.mapLayout";

/** The layout this person picked: saved in Brain for them, with this device's last choice until that loads. */
function useMapLayout(ctx: Ctx): [MapLayout, (m: MapLayout) => void] {
  const { api, onError } = ctx;
  const [mode, setMode] = useState<MapLayout>(() => {
    const saved = localStorage.getItem(LAYOUT_KEY);
    return LAYOUTS.some((l) => l.id === saved) ? (saved as MapLayout) : "grouped";
  });
  useEffect(() => {
    api
      .mySettings()
      .then((s) => {
        if (s.map_layout && LAYOUTS.some((l) => l.id === s.map_layout)) {
          setMode(s.map_layout);
          localStorage.setItem(LAYOUT_KEY, s.map_layout);
        }
      })
      .catch(() => undefined);
  }, [api]);
  const choose = (m: MapLayout) => {
    setMode(m);
    localStorage.setItem(LAYOUT_KEY, m);
    api.saveMySettings({ map_layout: m }).catch(onError);
  };
  return [mode, choose];
}

type Shown =
  | { type: "entry"; id: string; title: string; kind: string; degree: number; you: boolean }
  | { type: "file"; id: string; title: string; source: GraphSource }
  | { type: "group"; id: string; title: string; kind: string; count: number };
type Edge = { id: string; from: string; to: string; label?: string; dashed?: boolean };
type View = { x: number; y: number; k: number };

function useLayout(job: LayoutIn | null): Map<string, { x: number; y: number }> {
  const [placed, setPlaced] = useState(new Map<string, { x: number; y: number }>());
  const worker = useRef<Worker | null>(null);
  const seq = useRef(0);
  const latest = useRef(placed);
  latest.current = placed;

  useEffect(() => {
    try {
      worker.current = new Worker(new URL("../layout.worker.ts", import.meta.url), { type: "module" });
    } catch {
      worker.current = null;
    }
    return () => worker.current?.terminate();
  }, []);

  const lastClustered = useRef<boolean | undefined>(undefined);

  useEffect(() => {
    if (!job) return;
    const mine = ++seq.current;
    const fresh = lastClustered.current !== undefined && lastClustered.current !== !!job.clustered;
    lastClustered.current = !!job.clustered;
    const seeded: LayoutIn = fresh ? job : { ...job, nodes: job.nodes.map((n) => ({ ...n, ...latest.current.get(n.id) })) };
    const apply = (out: LayoutOut) => {
      if (mine !== seq.current) return;
      setPlaced((prev) => {
        const next = fresh ? new Map<string, { x: number; y: number }>() : new Map(prev);
        for (const p of out) next.set(p.id, { x: p.x, y: p.y });
        return next;
      });
    };
    const w = worker.current;
    if (!w) {
      apply(layout(seeded));
      return;
    }
    const onMessage = (e: MessageEvent<{ seq: number; out: LayoutOut }>) => {
      if (e.data.seq === mine) apply(e.data.out);
    };
    w.addEventListener("message", onMessage);
    w.postMessage({ seq: mine, job: seeded });
    return () => w.removeEventListener("message", onMessage);
  }, [job]);

  return placed;
}

export function GraphView({ ctx, selected }: { ctx: Ctx; selected: string | null }) {
  const { api, onError, open, changed } = ctx;
  const [scope, setScope] = useState<Scope>("all");
  const [kind, setKind] = useState("");
  const [q, setQ] = useState("");
  const [matches, setMatches] = useState<Set<string> | null>(null);
  const [graph, setGraph] = useState<Graph | null>(null);
  const [everything, setEverything] = useState(false);
  const [hops, setHops] = useState(1);
  const [files, setFiles] = useState(true);
  const [adding, setAdding] = useState(false);
  const [view, setView] = useState<View>({ x: 0, y: 0, k: 1 });
  const [hover, setHover] = useState<string | null>(null);
  const [mode, setMode] = useMapLayout(ctx);
  const svg = useRef<SVGSVGElement>(null);
  const pointers = useRef(new Map<number, { x: number; y: number }>());
  const moved = useRef(false);

  useEffect(() => {
    api.graph(scope, kind).then(setGraph).catch(onError);
  }, [api, scope, kind, changed, onError]);

  useEffect(() => {
    if (!q.trim()) return setMatches(null);
    const t = setTimeout(() => {
      api
        .entries({ q, scope, kind })
        .then((r) => setMatches(new Set(r.map((e) => e.id))))
        .catch(onError);
    }, 250);
    return () => clearTimeout(t);
  }, [api, q, scope, kind, onError]);

  useEffect(() => setEverything(false), [selected]);

  const adjacency = useMemo(() => {
    const m = new Map<string, Set<string>>();
    for (const l of graph?.links ?? []) {
      if (!m.has(l.from_id)) m.set(l.from_id, new Set());
      if (!m.has(l.to_id)) m.set(l.to_id, new Set());
      m.get(l.from_id)!.add(l.to_id);
      m.get(l.to_id)!.add(l.from_id);
    }
    return m;
  }, [graph]);

  const focus = useMemo(() => {
    let seeds: Set<string> | null = null;
    let depth = hops;
    if (matches) {
      seeds = matches;
      depth = 1;
    } else if (selected && !everything && graph?.entries.some((e) => e.id === selected)) {
      seeds = new Set([selected]);
    }
    if (!seeds) return null;
    const out = new Set(seeds);
    let edge = [...seeds];
    for (let d = 0; d < depth; d++) {
      const next: string[] = [];
      for (const id of edge)
        for (const o of adjacency.get(id) ?? [])
          if (!out.has(o)) {
            out.add(o);
            next.push(o);
          }
      edge = next;
    }
    return out;
  }, [matches, selected, everything, hops, graph, adjacency]);

  const { shown, edges } = useMemo(() => {
    const shown: Shown[] = [];
    const edges: Edge[] = [];
    if (!graph) return { shown, edges };
    const entries = focus ? graph.entries.filter((e) => focus.has(e.id)) : graph.entries;
    const ids = new Set(entries.map((e) => e.id));
    const labels = new Map(graph.types.map((t) => [t.id, t.label]));
    if (mode === "grouped" && !focus && !kind && entries.length > GROUP_OVER) {
      const byKind = new Map<string, number>();
      for (const e of entries) byKind.set(e.kind, (byKind.get(e.kind) ?? 0) + 1);
      for (const [k, count] of byKind) shown.push({ type: "group", id: `group:${k}`, title: k, kind: k, count });
      const kindOf = new Map(entries.map((e) => [e.id, e.kind]));
      const seen = new Set<string>();
      for (const l of graph.links) {
        const a = kindOf.get(l.from_id);
        const b = kindOf.get(l.to_id);
        if (!a || !b || a === b) continue;
        const key = [a, b].sort().join("|");
        if (seen.has(key)) continue;
        seen.add(key);
        edges.push({ id: key, from: `group:${a}`, to: `group:${b}` });
      }
      return { shown, edges };
    }
    const degree = new Map<string, number>();
    for (const l of graph.links) {
      if (!ids.has(l.from_id) || !ids.has(l.to_id)) continue;
      degree.set(l.from_id, (degree.get(l.from_id) ?? 0) + 1);
      degree.set(l.to_id, (degree.get(l.to_id) ?? 0) + 1);
      edges.push({ id: l.id, from: l.from_id, to: l.to_id, label: labels.get(l.type) ?? l.type });
    }
    for (const e of entries) shown.push({ type: "entry", id: e.id, title: e.title, kind: e.kind, degree: degree.get(e.id) ?? 0, you: !!e.you });
    if (files) {
      for (const s of graph.sources ?? []) {
        const fed = s.entries.filter((x) => ids.has(x));
        if (!fed.length) continue;
        shown.push({ type: "file", id: `file:${s.id}`, title: s.label, source: s });
        for (const x of fed) edges.push({ id: `file:${s.id}>${x}`, from: `file:${s.id}`, to: x, dashed: true });
      }
    }
    return { shown, edges };
  }, [graph, focus, kind, files, mode]);

  const clustered = mode === "clustered" && shown.some((s) => s.type === "entry");

  const job = useMemo<LayoutIn | null>(() => {
    if (!graph) return null;
    const index = new Map(shown.map((s, i) => [s.id, i]));
    return {
      nodes: shown.map((s) => ({ id: s.id, pin: s.type === "entry" && s.you, group: clustered && s.type === "entry" ? s.kind : undefined })),
      edges: edges.map((e) => [index.get(e.from)!, index.get(e.to)!] as [number, number]).filter(([a, b]) => a !== undefined && b !== undefined),
      clustered,
    };
  }, [graph, shown, edges, clustered]);
  const placed = useLayout(job);

  useEffect(() => {
    const p = selected ? placed.get(selected) : undefined;
    if (p && focus) setView((v) => ({ ...v, x: -p.x * v.k, y: -p.y * v.k }));
  }, [selected, placed, focus]);

  const near = useMemo(() => {
    const f = hover ?? (focus ? null : selected);
    if (!f) return null;
    const s = new Set([f]);
    for (const e of edges) {
      if (e.from === f) s.add(e.to);
      if (e.to === f) s.add(e.from);
    }
    return s;
  }, [hover, selected, focus, edges]);

  useEffect(() => {
    const el = svg.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const r = el.getBoundingClientRect();
      const px = e.clientX - r.left - r.width / 2;
      const py = e.clientY - r.top - r.height / 2;
      setView((v) => {
        const k = Math.min(4, Math.max(0.1, v.k * Math.exp(-e.deltaY * 0.0015)));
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
      if (before > 0) setView((v) => ({ ...v, k: Math.min(4, Math.max(0.1, (v.k * after) / before)) }));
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

  const tap = (s: Shown) => {
    if (moved.current) return;
    if (s.type === "entry") open(s.id);
    else if (s.type === "group") setKind(s.kind);
    else
      void openInApp(s.source.app, s.source.open ?? "/").then((ok) => {
        if (!ok) onError(new Error(`Open ${appName(s.source.app)} from Home to find ${s.title}.`));
      });
  };

  const kinds = useMemo(() => [...new Set(graph?.entries.map((e) => e.kind) ?? [])].sort(), [graph]);
  const grouped = shown.length > 0 && shown[0].type === "group";
  const rect = svg.current?.getBoundingClientRect();
  const w = rect?.width ?? 800;
  const h = rect?.height ?? 600;
  const maxCount = Math.max(1, ...shown.map((s) => (s.type === "group" ? s.count : 1)));
  const bubbles = useMemo(() => {
    if (!clustered) return [];
    const counts = new Map<string, number>();
    for (const s of shown) if (s.type === "entry") counts.set(s.kind, (counts.get(s.kind) ?? 0) + 1);
    return [...counts].flatMap(([k, count]) => {
      const p = placed.get(`${BUBBLE}${k}`);
      return p ? [{ kind: k, count, x: p.x, y: p.y, r: roomFor(count) }] : [];
    });
  }, [clustered, shown, placed]);
  const zoomTo = (b: { x: number; y: number; r: number }) => {
    const k = Math.min(4, Math.max(0.1, Math.min(w, h) / (2.3 * b.r)));
    setView({ k, x: -b.x * k, y: -b.y * k });
  };
  const fitBubbles = () => {
    if (!bubbles.length) return false;
    const x0 = Math.min(...bubbles.map((b) => b.x - b.r));
    const x1 = Math.max(...bubbles.map((b) => b.x + b.r));
    const y0 = Math.min(...bubbles.map((b) => b.y - b.r - 30));
    const y1 = Math.max(...bubbles.map((b) => b.y + b.r));
    const k = Math.min(1.5, Math.max(0.1, 0.95 * Math.min(w / (x1 - x0), h / (y1 - y0))));
    setView({ k, x: (-(x0 + x1) / 2) * k, y: (-(y0 + y1) / 2) * k });
    return true;
  };
  const kindById = useMemo(() => new Map(shown.flatMap((s) => (s.type === "entry" ? [[s.id, s.kind] as const] : []))), [shown]);
  const fitted = useRef("");
  const fitKey = clustered ? `${mode}:${bubbles.map((b) => b.kind).join(",")}` : "";
  useEffect(() => {
    if (!fitKey) {
      fitted.current = "";
      return;
    }
    if (fitted.current !== fitKey && fitBubbles()) fitted.current = fitKey;
  });

  return (
    <div className="graph-page">
      <div className="toolbar">
        <input type="search" placeholder="Find on the map" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Find on the map" />
        <ScopePicker value={scope} onChange={setScope} />
        <KindPicker value={kind} kinds={kind && !kinds.includes(kind) ? [...kinds, kind] : kinds} onChange={setKind} />
        {selected && !matches && (
          <>
            <label className="check">
              <input type="checkbox" checked={everything} onChange={(e) => setEverything(e.target.checked)} /> Show everything
            </label>
            {!everything && (
              <select value={hops} onChange={(e) => setHops(Number(e.target.value))} aria-label="How far around it">
                <option value={1}>Its neighbours</option>
                <option value={2}>2 steps around it</option>
              </select>
            )}
          </>
        )}
        <div className="segmented" role="radiogroup" aria-label="Map layout">
          {LAYOUTS.map((l) => (
            <label key={l.id} className={mode === l.id ? "on" : ""} title={l.hint}>
              <input type="radio" name="map-layout" value={l.id} checked={mode === l.id} onChange={() => setMode(l.id)} />
              {l.label}
            </label>
          ))}
        </div>
        <label className="check">
          <input type="checkbox" checked={files} onChange={(e) => setFiles(e.target.checked)} /> Files
        </label>
        <button className="secondary" onClick={() => fitBubbles() || setView({ x: 0, y: 0, k: 1 })}>
          Center
        </button>
        <button className="primary" onClick={() => setAdding(true)}>
          Add
        </button>
      </div>
      {grouped && (
        <p className="muted small map-note">
          {graph?.entries.length} entries, grouped by kind. Tap a group to see it, or search.
        </p>
      )}
      {matches && matches.size === 0 && <p className="muted small map-note">Nothing on the map matches.</p>}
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
            {bubbles.map((b) => (
              <circle key={`bubble-${b.kind}`} className="bubble" cx={b.x} cy={b.y} r={b.r} style={{ fill: colorOf(b.kind), stroke: colorOf(b.kind) }} />
            ))}
            {edges.map((l) => {
              const a = placed.get(l.from);
              const b = placed.get(l.to);
              if (!a || !b) return null;
              const lit = near?.has(l.from) && near.has(l.to);
              const ka = kindById.get(l.from);
              const kb = kindById.get(l.to);
              const across = clustered && !!ka && !!kb && ka !== kb;
              return (
                <g key={l.id} className={`edge ${l.dashed ? "file-edge" : ""} ${near && !lit ? "dim" : ""} ${across && !lit ? "across" : ""}`}>
                  <line x1={a.x} y1={a.y} x2={b.x} y2={b.y} />
                  {l.label && (lit || view.k > 1.6) && (
                    <text x={(a.x + b.x) / 2} y={(a.y + b.y) / 2}>
                      {l.label}
                    </text>
                  )}
                </g>
              );
            })}
            {shown.map((s) => {
              const p = placed.get(s.id);
              if (!p) return null;
              const cls = `node ${s.id === selected ? "selected" : ""} ${near && !near.has(s.id) ? "dim" : ""} ${s.type} ${s.type === "entry" && s.you ? "you" : ""}`;
              const name = s.title.length > 28 ? `${s.title.slice(0, 27)}…` : s.title;
              return (
                <g
                  key={s.id}
                  className={cls}
                  transform={`translate(${p.x} ${p.y})`}
                  onPointerEnter={() => setHover(s.id)}
                  onPointerLeave={() => setHover(null)}
                  onClick={() => tap(s)}
                >
                  {s.type === "entry" && (
                    <>
                      {s.you && <circle className="you-ring" r={12 + Math.min(10, Math.sqrt(s.degree) * 3)} />}
                      <circle r={6 + Math.min(10, Math.sqrt(s.degree) * 3)} style={{ fill: colorOf(s.kind) }} />
                      {(s.you || view.k > 0.6 || near?.has(s.id) || focus) && (
                        <text y={(s.you ? 12 : 6) + Math.min(10, Math.sqrt(s.degree) * 3) + 13}>{s.you ? `You · ${name}` : name}</text>
                      )}
                    </>
                  )}
                  {s.type === "file" && (
                    <>
                      <rect x={-6} y={-6} width={12} height={12} rx={2} />
                      {(view.k > 0.9 || near?.has(s.id)) && (
                        <text y={20}>
                          {name} · {appName(s.source.app)}
                        </text>
                      )}
                    </>
                  )}
                  {s.type === "group" && (
                    <>
                      <circle r={18 + 42 * Math.sqrt(s.count / maxCount)} style={{ fill: colorOf(s.kind) }} />
                      <text y={5} className="group-label">
                        {s.title} · {s.count}
                      </text>
                    </>
                  )}
                </g>
              );
            })}
            {bubbles.map((b) => (
              <g
                key={`bubble-label-${b.kind}`}
                className="bubble-label"
                role="button"
                tabIndex={0}
                aria-label={`Zoom to ${b.kind}, ${b.count} ${b.count === 1 ? "entry" : "entries"}`}
                transform={`translate(${b.x} ${b.y - b.r - 8}) scale(${1 / Math.max(0.5, Math.min(1.5, view.k))})`}
                onClick={() => !moved.current && zoomTo(b)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    zoomTo(b);
                  }
                }}
              >
                <text>
                  {b.kind} · {b.count}
                </text>
              </g>
            ))}
          </g>
        </svg>
      )}
    </div>
  );
}
