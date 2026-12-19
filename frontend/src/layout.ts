/**
 * The map's force layout. Repulsion only looks at nodes in neighbouring grid cells (nodes further
 * apart than a cell don't push each other), so it stays near-linear with thousands of entries.
 * Runs in a Web Worker (layout.worker.ts) so the page stays responsive.
 */

export type LayoutNode = { id: string; x?: number; y?: number; weight?: number };
export type LayoutIn = { nodes: LayoutNode[]; edges: [number, number][] };
export type LayoutOut = { id: string; x: number; y: number }[];

const CELL = 400;
const REACH = CELL * CELL;

export function layout({ nodes: input, edges }: LayoutIn): LayoutOut {
  const n = input.length;
  const xs = new Float64Array(n);
  const ys = new Float64Array(n);
  const vx = new Float64Array(n);
  const vy = new Float64Array(n);
  input.forEach((node, i) => {
    const angle = i * 2.399;
    const r = 30 * Math.sqrt(i + 1);
    xs[i] = node.x ?? Math.cos(angle) * r;
    ys[i] = node.y ?? Math.sin(angle) * r;
  });
  const placed = input.filter((x) => x.x !== undefined).length;
  const steps = placed === n && n > 0 ? 60 : Math.min(300, 60 + n * 2);
  const grid = new Map<string, number[]>();
  for (let step = 0; step < steps; step++) {
    const heat = 1 - step / steps;
    grid.clear();
    for (let i = 0; i < n; i++) {
      const key = `${Math.floor(xs[i] / CELL)},${Math.floor(ys[i] / CELL)}`;
      const cell = grid.get(key);
      if (cell) cell.push(i);
      else grid.set(key, [i]);
    }
    for (let i = 0; i < n; i++) {
      const cx = Math.floor(xs[i] / CELL);
      const cy = Math.floor(ys[i] / CELL);
      for (let ox = -1; ox <= 1; ox++) {
        for (let oy = -1; oy <= 1; oy++) {
          const cell = grid.get(`${cx + ox},${cy + oy}`);
          if (!cell) continue;
          for (const j of cell) {
            if (j <= i) continue;
            let dx = xs[i] - xs[j];
            let dy = ys[i] - ys[j];
            let d2 = dx * dx + dy * dy;
            if (d2 < 0.01) {
              dx = Math.random() - 0.5;
              dy = Math.random() - 0.5;
              d2 = 0.5;
            }
            if (d2 > REACH) continue;
            const f = 1800 / d2;
            vx[i] += dx * f;
            vy[i] += dy * f;
            vx[j] -= dx * f;
            vy[j] -= dy * f;
          }
        }
      }
    }
    for (const [a, b] of edges) {
      const dx = xs[b] - xs[a];
      const dy = ys[b] - ys[a];
      const d = Math.sqrt(dx * dx + dy * dy) || 1;
      const f = (d - 90) * 0.02;
      vx[a] += (dx / d) * f;
      vy[a] += (dy / d) * f;
      vx[b] -= (dx / d) * f;
      vy[b] -= (dy / d) * f;
    }
    for (let i = 0; i < n; i++) {
      vx[i] -= xs[i] * 0.004;
      vy[i] -= ys[i] * 0.004;
      const speed = Math.hypot(vx[i], vy[i]) || 1;
      const v = Math.min(12 * heat + 0.5, speed);
      xs[i] += (vx[i] / speed) * v;
      ys[i] += (vy[i] / speed) * v;
      vx[i] *= 0.5;
      vy[i] *= 0.5;
    }
  }
  return input.map((node, i) => ({ id: node.id, x: xs[i], y: ys[i] }));
}
