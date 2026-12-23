// Runs the store's rules on many layouts without drawing: node simulate.mjs --dir variants --out results.json [--seeds 20]
// Made-up customers, the same arrivals for every layout: the numbers rank layouts against each other, they predict no real shop.
import { readFileSync, writeFileSync } from 'node:fs';
import { availableParallelism } from 'node:os';
import { fileURLToPath } from 'node:url';
import { isMainThread, parentPort, Worker } from 'node:worker_threads';
import { createStore } from './engine.js';

const CLOSE_M = 0.8, DT = 0.1;
const rng = (a) => () => { a = (a + 0x6d2b79f5) | 0; let t = Math.imul(a ^ (a >>> 15), 1 | a); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };

/** One opening of `minutes` with a customer every `everyS` seconds on average. */
export function runOnce(scene, seed, { minutes = 15, everyS = 40, staff = 2 } = {}) {
  const st = createStore(scene, { seed }), rnd = rng(seed * 7919), seen = new Map(), approach = new Map(), waits = [];
  for (let i = 0; i < staff; i++) st.addStaff();
  let next = 0, close = 0, present = 0, last = -1;
  for (let k = 0, n = Math.round((minutes * 60) / DT); k < n; k++) {
    if (st.time >= next) { const c = st.addCustomer(); seen.set(c.id, { x: c.x, y: c.y, m: 0, shelves: new Set(), left: false }); next += -Math.log(1 - rnd()) * everyS; }
    st.step(DT);
    const people = [...st.actors.values()].filter((a) => a.visible);
    for (const a of people) {
      const c = seen.get(a.id); if (!c) continue;
      c.m += Math.hypot(a.x - c.x, a.y - c.y); c.x = a.x; c.y = a.y; if (a.shelf) c.shelves.add(a.shelf);
      present += DT; if (people.some((b) => b !== a && b.id !== a.with && Math.hypot(a.x - b.x, a.y - b.y) < CLOSE_M)) close += DT;
    }
    for (const e of st.events.filter((x) => x.t > last)) {
      if (e.type === 'approach') approach.set(e.staff, e.t);
      if (e.type === 'consult_start' && approach.has(e.staff)) { waits.push(e.t - approach.get(e.staff)); approach.delete(e.staff); }
      if (e.type === 'customer_left') seen.get(e.customer).left = true;
    }
    if (st.events.length) last = Math.max(last, st.events[st.events.length - 1].t);
  }
  const done = [...seen.values()].filter((c) => c.left), mean = (a) => (a.length ? a.reduce((s, v) => s + v, 0) / a.length : null);
  return { customers: seen.size, left: done.length, walk_m: mean(done.map((c) => c.m)), shelves: mean(done.map((c) => c.shelves.size)), close_pct: present ? (100 * close) / present : null, reach_s: mean(waits), consults: waits.length };
}

if (!isMainThread) {
  parentPort.on('message', ({ id, file, seeds, opts }) => {
    const scene = JSON.parse(readFileSync(file, 'utf8'));
    parentPort.postMessage({ id, runs: Array.from({ length: seeds }, (_, s) => runOnce(scene, s + 1, opts)) });
  });
} else if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const arg = (k, d) => { const i = process.argv.indexOf(`--${k}`); return i < 0 ? d : process.argv[i + 1]; };
  const dir = arg('dir'), out = arg('out'), seeds = +arg('seeds', 20), opts = { minutes: +arg('minutes', 15), everyS: +arg('every', 40), staff: +arg('staff', 2) };
  const ids = JSON.parse(readFileSync(`${dir}/index.json`, 'utf8')).variants.map((v) => v.id), jobs = ids.slice(), results = {};
  const t0 = Date.now(), n = Math.min(+arg('workers', availableParallelism()), jobs.length), secs = () => ((Date.now() - t0) / 1000).toFixed(0);
  await Promise.all(Array.from({ length: n }, () => new Promise((ok, bad) => {
    const w = new Worker(fileURLToPath(import.meta.url));
    const feed = () => { const id = jobs.shift(); if (id) w.postMessage({ id, file: `${dir}/${id}.json`, seeds, opts }); else w.terminate().then(ok); };
    w.on('message', ({ id, runs }) => { results[id] = runs; const d = Object.keys(results).length; if (d % 20 === 0) console.log(`${d}/${ids.length} layouts, ${secs()} s`); feed(); });
    w.on('error', bad); feed();
  })));
  writeFileSync(out, JSON.stringify({ opts: { ...opts, seeds }, results }));
  console.log(`${out}: ${ids.length} layouts x ${seeds} runs in ${secs()} s on ${n} workers`);
}
