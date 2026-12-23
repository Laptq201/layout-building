// Walking on the floor grid: what is known, what is hidden, and paths over the known part.
const CODE = { '#': 0, '.': 1, '?': 2 };          // 3 = was hidden, a tracked person walked there
const CLEAR_M = 0.2, TIGHT = 4, CROWD = 8;        // cells this close to a wall or a standing person cost more

export class Nav {
  constructor(grid) {
    Object.assign(this, { x0: grid.x0, y0: grid.y0, cell: grid.cell, nx: grid.nx, ny: grid.ny });
    this.state = new Uint8Array(grid.nx * grid.ny);
    grid.rows.forEach((r, y) => { for (let x = 0; x < grid.nx; x++) this.state[y * grid.nx + x] = CODE[r[x]] ?? 0; });
    this.tight = null;
  }
  index(x, y) { const ix = Math.floor((x - this.x0) / this.cell), iy = Math.floor((y - this.y0) / this.cell); return ix < 0 || iy < 0 || ix >= this.nx || iy >= this.ny ? -1 : iy * this.nx + ix; }
  centre(i) { return [this.x0 + ((i % this.nx) + 0.5) * this.cell, this.y0 + (Math.floor(i / this.nx) + 0.5) * this.cell]; }
  open(i) { return i >= 0 && (this.state[i] & 1) === 1; }
  isHidden(x, y) { return this.state[this.index(x, y)] === 2; }
  isWalkable(x, y) { return this.open(this.index(x, y)); }
  around(x, y, r, fn) {                           // every cell whose centre is within r
    const n = Math.ceil(r / this.cell) + 1, cx = Math.floor((x - this.x0) / this.cell), cy = Math.floor((y - this.y0) / this.cell);
    for (let iy = Math.max(0, cy - n); iy <= Math.min(this.ny - 1, cy + n); iy++) for (let ix = Math.max(0, cx - n); ix <= Math.min(this.nx - 1, cx + n); ix++) {
      const i = iy * this.nx + ix, [px, py] = this.centre(i), d = Math.hypot(px - x, py - y); if (d <= r) fn(i, d);
    }
  }
  reveal(x, y, r) {
    const out = []; this.around(x, y, r, (i) => { if (this.state[i] === 2) { this.state[i] = 3; out.push(i); } });
    if (out.length) this.tight = null; return out;
  }
  resetReveal() { for (let i = 0; i < this.state.length; i++) if (this.state[i] === 3) this.state[i] = 2; this.tight = null; }
  clearance() {
    if (this.tight) return this.tight;
    const n = Math.round(CLEAR_M / this.cell), t = new Uint8Array(this.state.length), off = [];
    for (let y = -n; y <= n; y++) for (let x = -n; x <= n; x++) if (x * x + y * y <= n * n) off.push([x, y]);
    for (let i = 0; i < t.length; i++) if (this.open(i)) {
      const ix = i % this.nx, iy = (i / this.nx) | 0;
      if (off.some(([x, y]) => ix + x < 0 || iy + y < 0 || ix + x >= this.nx || iy + y >= this.ny || !this.open(i + y * this.nx + x))) t[i] = 1;
    }
    return (this.tight = t);
  }
  nearestFree(x, y, maxR = 2.5) {
    const tight = this.clearance(); let best = [-1, Infinity], any = [-1, Infinity];
    this.around(x, y, maxR, (i, d) => { if (!this.open(i)) return; if (d < any[1]) any = [i, d]; if (!tight[i] && d < best[1]) best = [i, d]; });
    // a roomy cell, unless that means walking off well past a cell right here
    const pick = best[0] >= 0 && best[1] < any[1] + 0.5 ? best : any; return pick[0] < 0 ? null : this.centre(pick[0]);
  }
  // is the straight line walkable (and, with `strict`, clear of walls and standing people)?
  line(ax, ay, bx, by, cost = null) {
    const d = Math.hypot(bx - ax, by - ay), n = Math.max(1, Math.ceil(d / (this.cell / 2)));
    for (let k = 0; k <= n; k++) { const i = this.index(ax + ((bx - ax) * k) / n, ay + ((by - ay) * k) / n); if (!this.open(i) || (cost && cost[i] > 1)) return false; }
    return true;
  }
  /** Waypoints from a to b, or null. `crowd`: [x, y] of people standing about, walked round when there is room. */
  path(ax, ay, bx, by, crowd = []) {
    const a = this.nearestFree(ax, ay), b = this.nearestFree(bx, by); if (!a || !b) return null;
    const s = this.index(...a), g = this.index(...b), N = this.state.length, tight = this.clearance(), cost = new Float32Array(N).fill(1);
    for (let i = 0; i < N; i++) if (tight[i]) cost[i] = TIGHT;
    for (const [x, y] of crowd) this.around(x, y, 0.4, (i) => { cost[i] = Math.max(cost[i], CROWD); });
    const dist = new Float32Array(N).fill(Infinity), prev = new Int32Array(N).fill(-1), done = new Uint8Array(N), heap = [];
    const gx = g % this.nx, gy = (g / this.nx) | 0, h = (i) => Math.hypot((i % this.nx) - gx, ((i / this.nx) | 0) - gy);
    const push = (i, f) => { let k = heap.push([f, i]) - 1; while (k) { const p = (k - 1) >> 1; if (heap[p][0] <= heap[k][0]) break; [heap[p], heap[k]] = [heap[k], heap[p]]; k = p; } };
    const pop = () => { const top = heap[0], end = heap.pop(); if (heap.length) { heap[0] = end; for (let k = 0; ;) { let m = k; for (const c of [2 * k + 1, 2 * k + 2]) if (c < heap.length && heap[c][0] < heap[m][0]) m = c; if (m === k) break; [heap[m], heap[k]] = [heap[k], heap[m]]; k = m; } } return top[1]; };
    dist[s] = 0; push(s, h(s));
    while (heap.length) {
      const i = pop(); if (done[i]) continue; done[i] = 1; if (i === g) break;
      const ix = i % this.nx, iy = (i / this.nx) | 0;
      for (let dy = -1; dy <= 1; dy++) for (let dx = -1; dx <= 1; dx++) {
        if ((!dx && !dy) || ix + dx < 0 || iy + dy < 0 || ix + dx >= this.nx || iy + dy >= this.ny) continue;
        const j = i + dy * this.nx + dx; if (done[j] || !this.open(j)) continue;
        if (dx && dy && (!this.open(i + dx) || !this.open(i + dy * this.nx))) continue;   // no corner cutting
        const d = dist[i] + Math.hypot(dx, dy) * cost[j]; if (d < dist[j]) { dist[j] = d; prev[j] = i; push(j, d + h(j)); }
      }
    }
    if (!done[g]) return null;
    const cells = []; for (let i = g; i >= 0; i = prev[i]) cells.push(this.centre(i)); cells.reverse();
    const out = [cells[0]];                       // pull the string tight where the straight line keeps its clearance
    for (let i = 0; i < cells.length - 1;) { let j = Math.min(cells.length - 1, i + 60); while (j > i + 1 && !this.line(...cells[i], ...cells[j], cost)) j--; out.push(cells[j]); i = j; }
    return out;
  }
}
export const pathLength = (p) => { let d = 0; for (let i = 1; i < p.length; i++) d += Math.hypot(p[i][0] - p[i - 1][0], p[i][1] - p[i - 1][1]); return d; };
