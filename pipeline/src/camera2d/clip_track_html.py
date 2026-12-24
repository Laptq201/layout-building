"""One self-contained HTML page: the 4-camera clip beside the real person tracks and a cumulative heatmap, in sync.

Inputs (all small):
  --video    mp4 of the mosaic (frames sampled evenly from the recording, see mmp_clip.run)
  --tracks   JSON from the Colab track job: {"chosen": [recording frame per video frame], "tracks": {id: [[frame, x, y], ...]}, "fps"?}
  --layout   retail_layout.json of the same scene (boundary, shelves, zone_x)
  --out      output folder; the HTML and the video copy are written there

The video plays at its own rate; the page maps video time -> video frame index -> recording frame, shows the persons
at that recording frame, their recent trails, and a heatmap of all presence up to that frame.
Ground-truth positions are MMPTrack labels, not the layout's output: the page shows what the layout is for, it is not an
accuracy check. Heatmap time uses --fps (default 15, an assumption for MMPTrack, not read from the data).

Usage:
    python -m camera2d.clip_track_html --video clip.mp4 --tracks tracks.json --layout retail_layout.json --out DIR
"""
from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

PAGE = """<!DOCTYPE html>
<html lang="vi"><head><meta charset="utf-8">
<title>__TITLE__</title>
<style>
 body{font-family:system-ui,sans-serif;margin:0;background:#f6f6f4;color:#222}
 header{padding:12px 18px;background:#fff;border-bottom:1px solid #ddd}
 h1{font-size:18px;margin:0 0 4px} .sub{font-size:13px;color:#666}
 main{display:grid;grid-template-columns:minmax(0,1.15fr) minmax(0,1fr);gap:14px;padding:14px}
 video{width:100%;background:#000;border-radius:6px}
 .panel{background:#fff;border:1px solid #ddd;border-radius:6px;padding:10px}
 canvas{width:100%;display:block;background:#fff}
 .info{font-size:13px;margin-top:6px;line-height:1.5}
 .legend{font-size:12px;color:#555;margin-top:6px}
 .sw{display:inline-block;width:11px;height:11px;margin-right:4px;vertical-align:middle;border-radius:2px}
 .note{font-size:12px;color:#666;padding:0 18px 14px}
 @media (max-width:900px){main{grid-template-columns:1fr}}
</style></head>
<body>
<header>
 <h1>__TITLE__</h1>
 <div class="sub">Video 4 camera (có lớp layout) bên trái. Bên phải: vị trí người thật (nhãn MMPTrack, mét) đúng frame đang phát,
 đuôi quỹ đạo, và heatmap tích lũy đến frame đó. Thời gian heatmap giả định __FPS__ fps.</div>
</header>
<main>
 <section class="panel">
  <video id="v" src="__VIDEO__" controls preload="auto"></video>
  <div class="info" id="info">Đang tải…</div>
 </section>
 <section class="panel">
  <canvas id="c" width="900" height="700"></canvas>
  <div class="legend">
   <span class="sw" style="background:#2b6cb0"></span>kệ (layout)
   <span class="sw" style="background:#9e9e9e"></span>vật di động (Zone X)
   <span class="sw" style="background:#e8f0fb;border:1px solid #bbb"></span>đi lại được
   &nbsp; <span class="sw" style="background:#f03b20"></span>nhiều thời gian (heatmap)
   &nbsp; chấm = người thật, đuôi = __TRAIL__ s gần nhất
  </div>
 </section>
</main>
<div class="note">Vị trí người lấy từ nhãn ground truth của MMPTrack (không phải đầu ra của layout). Heatmap là người-giây/m² tích lũy.</div>
<script>
const DATA = __DATA__;
const VIDEO_FPS = DATA.video_fps, FPS = DATA.fps, TRAIL_S = DATA.trail_s, CELL = DATA.cell_m;
const CHOSEN = DATA.chosen, LAYOUT = DATA.layout, TRACKS = DATA.tracks;
const IDS = Object.keys(TRACKS);
const COLORS = ["#e6194b","#3cb44b","#4363d8","#f58231","#911eb4","#42d4f4","#f032e6","#9a6324","#808000","#000075"];

// --- world bounds from boundary
const bp = LAYOUT.boundary.polygon;
let x0=Infinity,x1=-Infinity,y0=Infinity,y1=-Infinity;
for (const [x,y] of bp){x0=Math.min(x0,x);x1=Math.max(x1,x);y0=Math.min(y0,y);y1=Math.max(y1,y);}
const PAD=0.3; x0-=PAD;x1+=PAD;y0-=PAD;y1+=PAD;
const cv=document.getElementById('c'), ctx=cv.getContext('2d');
const S = Math.min(cv.width/(x1-x0), cv.height/(y1-y0));
const ox = (cv.width - (x1-x0)*S)/2, oy = (cv.height - (y1-y0)*S)/2;
const tx = x => ox + (x-x0)*S, ty = y => cv.height - (oy + (y-y0)*S);

// --- heatmap grid (CELL metres), counts in person-seconds
const gx0 = Math.floor(x0/CELL)*CELL, gy0 = Math.floor(y0/CELL)*CELL;
const NX = Math.ceil((x1-gx0)/CELL), NY = Math.ceil((y1-gy0)/CELL);
const grid = new Float64Array(NX*NY);
// flat list of all samples sorted by frame: [frame, x, y, trackIndex]
const SAMPLES = [];
IDS.forEach((id,k)=>{ for(const [f,x,y] of TRACKS[id]) SAMPLES.push([f,x,y,k]); });
SAMPLES.sort((a,b)=>a[0]-b[0]);
let ptr = 0, gridFrame = -1;
function advanceGrid(frame){
  if (frame < gridFrame){ grid.fill(0); ptr=0; gridFrame=-1; }
  while (ptr < SAMPLES.length && SAMPLES[ptr][0] <= frame){
    const [, x, y] = SAMPLES[ptr];
    const ix = Math.floor((x-gx0)/CELL), iy = Math.floor((y-gy0)/CELL);
    if (ix>=0&&ix<NX&&iy>=0&&iy<NY) grid[iy*NX+ix] += 1/FPS;
    ptr++;
  }
  gridFrame = frame;
}
function heatColour(t){
  const stops=[[255,255,204],[254,217,118],[253,141,60],[240,59,32],[189,0,38]];
  const p=Math.min(1,Math.max(0,t))*(stops.length-1), i=Math.min(stops.length-2,Math.floor(p)), u=p-i;
  const c=stops[i].map((v,j)=>Math.round(v+(stops[i+1][j]-v)*u));
  return `rgb(${c[0]},${c[1]},${c[2]})`;
}

function polyPath(pts){ ctx.beginPath(); pts.forEach(([x,y],i)=>i?ctx.lineTo(tx(x),ty(y)):ctx.moveTo(tx(x),ty(y))); ctx.closePath(); }

function drawBase(){
  ctx.fillStyle='#fff'; ctx.fillRect(0,0,cv.width,cv.height);
  // walkable (confirmed) light blue
  for (const w of (LAYOUT.walkable.confirmed||[])){
    if (w.exterior){ polyPath(w.exterior); ctx.fillStyle='#e8f0fb'; ctx.fill(); }
  }
  polyPath(bp); ctx.strokeStyle='#555'; ctx.lineWidth=2; ctx.stroke();
}
function drawLayout(){
  for (const z of (LAYOUT.zone_x||[])){
    for (const f of (z.footprints||[])){
      const pts = Array.isArray(f) ? f : (f.polygon||f.exterior||null);
      if (pts && pts.length>2){ polyPath(pts); ctx.fillStyle='rgba(158,158,158,0.55)'; ctx.fill(); }
    }
  }
  for (const s of (LAYOUT.shelves||[])){
    if (s.polygon){ polyPath(s.polygon); ctx.fillStyle='rgba(43,108,176,0.55)'; ctx.fill(); ctx.strokeStyle='#2b6cb0'; ctx.lineWidth=1; ctx.stroke(); }
  }
}
function drawHeat(){
  let mx=0; for (let i=0;i<grid.length;i++) if (grid[i]>mx) mx=grid[i];
  if (mx<=0) return;
  for (let iy=0;iy<NY;iy++) for (let ix=0;ix<NX;ix++){
    const v=grid[iy*NX+ix]; if (v<=0) continue;
    const t=Math.sqrt(v/mx);
    const xa=gx0+ix*CELL, ya=gy0+iy*CELL;
    ctx.globalAlpha=0.25+0.5*t;
    ctx.fillStyle=heatColour(t);
    ctx.fillRect(tx(xa), ty(ya+CELL), CELL*S, CELL*S);
  }
  ctx.globalAlpha=1;
}

// positions of tracked persons at a recording frame and trail samples in the last TRAIL_S seconds
function personsAt(frame){
  const out=[];
  const trailFrames = TRAIL_S*FPS;
  for (let k=0;k<IDS.length;k++){
    const rows = TRACKS[IDS[k]];
    // binary search last row with frame <= frame
    let lo=0, hi=rows.length-1, best=-1;
    while (lo<=hi){ const m=(lo+hi)>>1; if (rows[m][0]<=frame){best=m;lo=m+1;} else hi=m-1; }
    if (best<0) continue;
    const trail=[];
    for (let j=best;j>=0 && rows[j][0] > frame-trailFrames;j--) trail.push([rows[j][1],rows[j][2]]);
    const cur=rows[best];
    // only show a person whose latest sample is recent (not an old disappearance)
    if (frame - cur[0] > FPS) continue;
    out.push({id:IDS[k], color:COLORS[k%COLORS.length], x:cur[1], y:cur[2], trail});
  }
  return out;
}

const v=document.getElementById('v'), info=document.getElementById('info');
let lastIdx=-1;
function render(){
  const t=v.currentTime||0;
  const idx=Math.min(CHOSEN.length-1, Math.floor(t*VIDEO_FPS + 1e-6));
  const frame=CHOSEN[idx];
  advanceGrid(frame);
  drawBase(); drawHeat(); drawLayout();
  const ps=personsAt(frame);
  for (const p of ps){
    if (p.trail.length>1){
      ctx.beginPath(); p.trail.forEach(([x,y],i)=>i?ctx.lineTo(tx(x),ty(y)):ctx.moveTo(tx(x),ty(y)));
      ctx.strokeStyle=p.color; ctx.globalAlpha=0.6; ctx.lineWidth=2; ctx.stroke(); ctx.globalAlpha=1;
    }
    ctx.beginPath(); ctx.arc(tx(p.x),ty(p.y),6,0,2*Math.PI); ctx.fillStyle=p.color; ctx.fill();
    ctx.strokeStyle='#fff'; ctx.lineWidth=1.5; ctx.stroke();
    ctx.fillStyle='#111'; ctx.font='11px system-ui'; ctx.fillText(p.id, tx(p.x)+8, ty(p.y)-6);
  }
  if (idx!==lastIdx){
    lastIdx=idx;
    info.innerHTML = `Frame ghi hình ${frame} (video ${idx+1}/${CHOSEN.length}, ${t.toFixed(1)} s) · người thấy được: <b>${ps.length}</b> · ` +
      `mốc ghi hình ${(frame/FPS).toFixed(1)} s (giả định ${FPS} fps)`;
  }
}
function loop(){ render(); requestAnimationFrame(loop); }
v.addEventListener('seeked', render); v.addEventListener('loadeddata', render);
v.addEventListener('timeupdate', render);
requestAnimationFrame(loop);
</script>
</body></html>
"""


def build_html(video_name: str, tracks: dict, layout: dict, fps: float, video_fps: float, trail_s: float, cell_m: float,
               title: str) -> str:
    chosen = [int(f) for f in tracks["chosen"]]
    trk = {k: [[int(f), float(x), float(y)] for f, x, y in v] for k, v in tracks["tracks"].items()}
    data = {
        "chosen": chosen, "tracks": trk, "fps": fps, "video_fps": video_fps, "trail_s": trail_s, "cell_m": cell_m,
        "layout": {
            "boundary": layout["boundary"],
            "shelves": [{"polygon": s["polygon"]} for s in layout.get("shelves", []) if s.get("polygon")],
            "zone_x": [{"footprints": [f if isinstance(f, list) else f.get("polygon", f.get("exterior"))
                                       for f in z.get("footprints", [])]} for z in layout.get("zone_x", [])],
            "walkable": {"confirmed": [{"exterior": w.get("exterior")} for w in layout.get("walkable", {}).get("confirmed", [])]},
        },
    }
    page = PAGE.replace("__TITLE__", title).replace("__VIDEO__", video_name).replace("__FPS__", f"{fps:g}")
    page = page.replace("__TRAIL__", f"{trail_s:g}").replace("__DATA__", json.dumps(data, separators=(",", ":")))
    return page


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--video", type=Path, required=True)
    p.add_argument("--tracks", type=Path, required=True)
    p.add_argument("--layout", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--fps", type=float, default=15.0, help="recording fps used for heatmap time (assumption)")
    p.add_argument("--video-fps", type=float, default=3.0, help="fps the mosaic video was written at")
    p.add_argument("--trail", type=float, default=4.0, help="seconds of trail shown behind each person")
    p.add_argument("--cell", type=float, default=0.2)
    p.add_argument("--title", default="retail_0: video và quỹ đạo người thật")
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    video_copy = a.out / a.video.name
    if video_copy.resolve() != a.video.resolve():
        shutil.copyfile(a.video, video_copy)
    tracks = json.loads(a.tracks.read_text())
    layout = json.loads(a.layout.read_text())
    html = build_html(video_copy.name, tracks, layout, a.fps, a.video_fps, a.trail, a.cell, a.title)
    out_html = a.out / "track_clip.html"
    out_html.write_text(html, encoding="utf-8")
    print(out_html)


if __name__ == "__main__":
    main()
