/**
 * The map's force layout. Repulsion only looks at nodes in neighbouring grid cells (nodes further
 * apart than a cell don't push each other), so it stays near-linear with thousands of entries.
 * Entries with many links get a territory sized by their link count: a link is as long as the two
 * territories it joins, and territories that overlap push apart, so two busy entries sharing one
 * neighbour sit apart with that neighbour between them.
 * Runs in a Web Worker (layout.worker.ts) so the page stays responsive.
 */

export type LayoutNode = { id: string; x?: number; y?: number; weight?: number; pin?: boolean; group?: string };
export type LayoutIn = { nodes: LayoutNode[]; edges: [number, number][]; clustered?: boolean };
export type LayoutOut = { id: string; x: number; y: number }[];
export type Bubble = { group: string; x: number; y: number; r: number };

/** Where each group's bubble sits in the Clustered map, as ``bubble:<group>`` in the layout's output. */
export const BUBBLE = "bubble:";

const CELL = 400;
const REACH = CELL * CELL;
const MAX_HUBS = 400;
const PUSH = 80000;
const PULL = 0.08;

const reach = (degree: number) => 16 * Math.sqrt(degree);

function seed(input: LayoutNode[], xs: Float64Array, ys: Float64Array, degree: Float64Array, near: number[][]) {
  const n = input.length;
  const done = new Uint8Array(n);
  input.forEach((node, i) => {
    if (node.x === undefined || node.y === undefined) return;
    xs[i] = node.x;
    ys[i] = node.y;
    done[i] = 1;
  });
  const order = Array.from({ length: n }, (_, i) => i).sort((a, b) => degree[b] - degree[a]);
  let spiral = 0;
  for (const start of order) {
    if (done[start]) continue;
    const angle = spiral * 2.399;
    const r = 120 * Math.sqrt(spiral + 1);
    spiral++;
    xs[start] = Math.cos(angle) * r;
    ys[start] = Math.sin(angle) * r;
    done[start] = 1;
    const queue = [start];
    for (let q = 0; q < queue.length; q++) {
      const from = queue[q];
      let k = 0;
      for (const to of near[from]) {
        if (done[to]) continue;
        const a = k++ * 2.399 + from;
        const d = 50 + reach(degree[from]) + reach(degree[to]);
        xs[to] = xs[from] + Math.cos(a) * d;
        ys[to] = ys[from] + Math.sin(a) * d;
        done[to] = 1;
        queue.push(to);
      }
    }
  }
}

/** The room a group of ``count`` entries needs, about 50px between neighbours. */
export const roomFor = (count: number) => 40 + 30 * Math.sqrt(count);

/**
 * Places the groups' bubbles: biggest first (the group with You at the centre), each at the first
 * free spot on a spiral around the origin, so bubbles never overlap.
 */
export function packBubbles(groups: { group: string; count: number; first?: boolean }[]): Bubble[] {
  const order = [...groups].sort((a, b) => Number(!!b.first) - Number(!!a.first) || b.count - a.count || a.group.localeCompare(b.group));
  const out: Bubble[] = [];
  for (const g of order) {
    const r = roomFor(g.count);
    if (!out.length) {
      out.push({ group: g.group, x: 0, y: 0, r });
      continue;
    }
    for (let step = 1; ; step++) {
      const angle = step * 0.35;
      const d = 6 * step;
      const x = Math.cos(angle) * d;
      const y = Math.sin(angle) * d;
      if (out.every((b) => Math.hypot(b.x - x, b.y - y) >= b.r + r + 40)) {
        out.push({ group: g.group, x, y, r });
        break;
      }
    }
  }
  return out;
}

export function layout(job: LayoutIn): LayoutOut {
  return job.clustered ? clusteredLayout(job) : freeLayout(job);
}

/**
 * Clustered: each group keeps to its own bubble. Entries are laid out inside it by the same forces
 * as the free map, links within a group pull, links between groups are drawn but don't pull (they
 * would drag the bubbles together), and anything that drifts past the bubble's edge is pushed back.
 * Nodes without a group (files) float between the bubbles, pulled by their links.
 */
function clusteredLayout({ nodes: input, edges }: LayoutIn): LayoutOut {
  const counts = new Map<string, number>();
  const withYou = new Set<string>();
  for (const node of input) {
    if (!node.group) continue;
    counts.set(node.group, (counts.get(node.group) ?? 0) + 1);
    if (node.pin) withYou.add(node.group);
  }
  const bubbles = packBubbles([...counts].map(([group, count]) => ({ group, count, first: withYou.has(group) })));
  const at = new Map(bubbles.map((b) => [b.group, b]));
  const n = input.length;
  const xs = new Float64Array(n);
  const ys = new Float64Array(n);
  const vx = new Float64Array(n);
  const vy = new Float64Array(n);
  const home = input.map((node) => (node.group ? at.get(node.group) : undefined));
  const filled = new Map<string, number>();
  input.forEach((node, i) => {
    const b = home[i];
    const inside = b && node.x !== undefined && node.y !== undefined && Math.hypot(node.x - b.x, node.y - b.y) < b.r;
    if (inside || (!b && node.x !== undefined && node.y !== undefined)) {
      xs[i] = node.x!;
      ys[i] = node.y!;
      return;
    }
    if (b) {
      const k = filled.get(b.group) ?? 0;
      filled.set(b.group, k + 1);
      const rr = Math.min(b.r * 0.8, 22 * Math.sqrt(k));
      xs[i] = b.x + Math.cos(k * 2.399) * rr;
      ys[i] = b.y + Math.sin(k * 2.399) * rr;
    } else {
      xs[i] = (Math.random() - 0.5) * 200;
      ys[i] = (Math.random() - 0.5) * 200;
    }
  });
  const pulls = edges.filter(([a, b]) => !home[a] || !home[b] || home[a] === home[b]);
  const centre = (i: number) => {
    const b = home[i];
    if (input[i].pin && b) {
      xs[i] = b.x;
      ys[i] = b.y;
    }
  };
  const steps = Math.min(260, 80 + n);
  const grid = new Map<string, number[]>();
  const cell = 120;
  for (let step = 0; step < steps; step++) {
    const heat = 1 - step / steps;
    grid.clear();
    for (let i = 0; i < n; i++) {
      const key = `${Math.floor(xs[i] / cell)},${Math.floor(ys[i] / cell)}`;
      const c = grid.get(key);
      if (c) c.push(i);
      else grid.set(key, [i]);
    }
    for (let i = 0; i < n; i++) {
      const cx = Math.floor(xs[i] / cell);
      const cy = Math.floor(ys[i] / cell);
      for (let ox = -1; ox <= 1; ox++)
        for (let oy = -1; oy <= 1; oy++) {
          const c = grid.get(`${cx + ox},${cy + oy}`);
          if (!c) continue;
          for (const j of c) {
            if (j <= i) continue;
            let dx = xs[i] - xs[j];
            let dy = ys[i] - ys[j];
            let d2 = dx * dx + dy * dy;
            if (d2 < 0.01) {
              dx = Math.random() - 0.5;
              dy = Math.random() - 0.5;
              d2 = 0.5;
            }
            if (d2 > cell * cell) continue;
            const f = 900 / (d2 * Math.sqrt(d2)) + 0.002;
            vx[i] += dx * f * 40;
            vy[i] += dy * f * 40;
            vx[j] -= dx * f * 40;
            vy[j] -= dy * f * 40;
          }
        }
    }
    for (const [a, b] of pulls) {
      const dx = xs[b] - xs[a];
      const dy = ys[b] - ys[a];
      const d = Math.sqrt(dx * dx + dy * dy) || 1;
      const f = (d - 60) * 0.05;
      vx[a] += (dx / d) * f;
      vy[a] += (dy / d) * f;
      vx[b] -= (dx / d) * f;
      vy[b] -= (dy / d) * f;
    }
    for (let i = 0; i < n; i++) {
      const b = home[i];
      if (b) {
        const dx = xs[i] - b.x;
        const dy = ys[i] - b.y;
        vx[i] -= dx * 0.01;
        vy[i] -= dy * 0.01;
      }
      const speed = Math.hypot(vx[i], vy[i]) || 1;
      const v = Math.min(10 * heat + 0.5, speed);
      xs[i] += (vx[i] / speed) * v;
      ys[i] += (vy[i] / speed) * v;
      vx[i] *= 0.5;
      vy[i] *= 0.5;
      if (b) {
        const dx = xs[i] - b.x;
        const dy = ys[i] - b.y;
        const d = Math.hypot(dx, dy);
        const edge = b.r - 14;
        if (d > edge && d > 0) {
          xs[i] = b.x + (dx / d) * edge;
          ys[i] = b.y + (dy / d) * edge;
        }
      } else {
        for (const bb of bubbles) {
          const dx = xs[i] - bb.x;
          const dy = ys[i] - bb.y;
          const d = Math.hypot(dx, dy) || 1;
          if (d < bb.r + 16) {
            xs[i] = bb.x + (dx / d) * (bb.r + 16);
            ys[i] = bb.y + (dy / d) * (bb.r + 16);
          }
        }
      }
      centre(i);
    }
  }
  const out: LayoutOut = input.map((node, i) => ({ id: node.id, x: xs[i], y: ys[i] }));
  for (const b of bubbles) out.push({ id: `${BUBBLE}${b.group}`, x: b.x, y: b.y });
  return out;
}

function freeLayout({ nodes: input, edges }: LayoutIn): LayoutOut {
  const n = input.length;
  const xs = new Float64Array(n);
  const ys = new Float64Array(n);
  const vx = new Float64Array(n);
  const vy = new Float64Array(n);
  const degree = new Float64Array(n);
  const near: number[][] = Array.from({ length: n }, () => []);
  for (const [a, b] of edges) {
    degree[a]++;
    degree[b]++;
    near[a].push(b);
    near[b].push(a);
  }
  seed(input, xs, ys, degree, near);
  const pinned = input.map((node) => !!node.pin);
  const hold = () => pinned.forEach((p, i) => p && ((xs[i] = 0), (ys[i] = 0)));
  hold();
  const rest = edges.map(([a, b]) => 50 + reach(degree[a]) + reach(degree[b]));
  const hubs = Array.from({ length: n }, (_, i) => i)
    .filter((i) => degree[i] >= 3)
    .sort((a, b) => degree[b] - degree[a])
    .slice(0, MAX_HUBS);
  const territory = new Float64Array(n);
  for (const i of hubs) territory[i] = 80 + 2 * reach(degree[i]);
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
            const f = PUSH / (d2 * Math.sqrt(d2));
            vx[i] += dx * f;
            vy[i] += dy * f;
            vx[j] -= dx * f;
            vy[j] -= dy * f;
          }
        }
      }
    }
    edges.forEach(([a, b], e) => {
      const dx = xs[b] - xs[a];
      const dy = ys[b] - ys[a];
      const d = Math.sqrt(dx * dx + dy * dy) || 1;
      const f = (d - rest[e]) * PULL;
      vx[a] += (dx / d) * f;
      vy[a] += (dy / d) * f;
      vx[b] -= (dx / d) * f;
      vy[b] -= (dy / d) * f;
    });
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
    for (let h = 0; h < hubs.length; h++) {
      const i = hubs[h];
      for (let g = h + 1; g < hubs.length; g++) {
        const j = hubs[g];
        const dx = xs[i] - xs[j];
        const dy = ys[i] - ys[j];
        const d = Math.sqrt(dx * dx + dy * dy) || 1;
        const overlap = territory[i] + territory[j] - d;
        if (overlap <= 0) continue;
        const push = Math.min(overlap * 0.25, 20) / d;
        xs[i] += dx * push;
        ys[i] += dy * push;
        xs[j] -= dx * push;
        ys[j] -= dy * push;
      }
    }
    hold();
  }
  return input.map((node, i) => ({ id: node.id, x: xs[i], y: ys[i] }));
}
