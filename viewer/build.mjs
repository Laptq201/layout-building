// Bundles the store view into ONE self-contained HTML file per scene (opens from disk or a phone, no server).
//   node build.mjs --scene scenes/retail_0.json [--clip clip.mp4 --clip-cams 1,2,4,5 | --clip clip.mp4 --clip-seconds 351.5] --out dist/retail_0.html
import { build } from 'esbuild';
import { existsSync, mkdirSync, readdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url)), arg = (k, d) => { const i = process.argv.indexOf(`--${k}`); return i < 0 ? d : process.argv[i + 1]; };
const sceneFile = resolve(arg('scene', `${here}/scenes/retail_0.json`)), out = resolve(arg('out', `${here}/dist/retail_0.html`)), clip = arg('clip');
const r = await build({
  entryPoints: [`${here}/main.js`], bundle: true, minify: true, write: false, format: 'iife', outdir: 'x', target: 'es2022',
  loader: { '.woff2': 'dataurl' }, nodePaths: [`${here}/node_modules`],
  define: { 'process.env.NODE_ENV': '"production"' },
});
const js = r.outputFiles.find((f) => f.path.endsWith('.js')).text, css = r.outputFiles.find((f) => f.path.endsWith('.css')).text;
const data = { scene: JSON.parse(readFileSync(sceneFile, 'utf8')) };
const planFile = resolve(arg('plan', `${here}/plans/${data.scene.scene}.json`));   // what the shelves sell; optional
if (existsSync(planFile)) data.plan = JSON.parse(readFileSync(planFile, 'utf8'));
const sur = readdirSync(`${here}/surroundings`).filter((f) => f.endsWith('.json')).map((f) => JSON.parse(readFileSync(`${here}/surroundings/${f}`, 'utf8'))).filter((d) => d.scenes?.includes?.(data.scene.scene));
data.surroundings = arg('around') ? JSON.parse(readFileSync(resolve(arg('around')), 'utf8')) : sur.find((d) => d.schema === 'surroundings/1');   // things measured around the shelves; used only for the scenes it names
// --clip: 4 cameras two by two. --clip-cams 1,2,4,5 = real time (video second = scene second) and which camera is which tile, so the map can be drawn on it.
if (clip) data.clip = { src: `data:video/mp4;base64,${readFileSync(clip).toString('base64')}`, seconds: Number(arg('clip-seconds', 0)) };
const tiles = arg('clip-cams');
if (clip && tiles) { const C = sur.find((d) => d.schema === 'cameras/1'); if (!C) throw new Error(`no cameras for ${data.scene.scene}`); data.clip.cams = tiles.split(',').map((k) => { const c = C.cameras.find((q) => q.id === `Camera_${k.padStart(4, '0')}`); return { name: `Camera ${k}`, P: c.P, size: c.size }; }); }
const eventFile = sceneFile.replace(/\.json$/, '_events.json'); if (existsSync(eventFile)) data.service = JSON.parse(readFileSync(eventFile, 'utf8'));   // staff and customers, from camera2d.interactions
const motionFile = `${here}/surroundings/motion_${data.scene.scene}.json`; if (existsSync(motionFile) && !/^ground truth/.test(data.scene.track_source)) data.motion = JSON.parse(readFileSync(motionFile, 'utf8'));
const lookFile = `${here}/surroundings/looks.json`;                             // clothes of the people the AI numbered
if (existsSync(lookFile) && !/^ground truth/.test(data.scene.track_source)) { const L = JSON.parse(readFileSync(lookFile, 'utf8')), m = L.scenes[data.scene.scene]; if (m) data.looks = Object.fromEntries(Object.entries(m).map(([id, k]) => [id, { ...L.kinds[k], sit: !!L.seated[data.scene.scene]?.includes(id) }])); }
const safe = (s) => s.replace(/<\/(script)/gi, '<\\/$1');
const put = { CSS: css, DATA: safe(JSON.stringify(data)).replace(/<!--/g, '<\\!--'), JS: safe(js) };
const html = readFileSync(`${here}/index.html`, 'utf8').replace(/\/\*__(CSS|DATA|JS)__\*\//g, (_, k) => put[k]);
mkdirSync(dirname(out), { recursive: true });
writeFileSync(out, html);
console.log(out, `${(html.length / 1e6).toFixed(2)} MB`);
