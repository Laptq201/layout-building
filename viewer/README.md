# viewer

    npm install --ignore-scripts
    npm test
    npm run build                 # all sample scenes -> dist/*.html, one file each
    node build.mjs --scene scenes/retail_2_ai.json --clip clip.mp4 --clip-cams 1,2,3,5 --out dist/page.html

| File | What it holds |
| --- | --- |
| `world.js` | the shop: floor, walls, shelves, goods, people, 2D and 3D cameras |
| `light.js` | day, sunset and night: sun, sky, reflections, lamps, glows |
| `people.js` | the characters: build from clothes, hair and accessories; poses; faces |
| `street.js` | the made-up neighbourhood ("Cả phố") |
| `main.js`, `timeline.js`, `panel.js`, `overlay.js`, `about.js`, `icons.js` | the page: video, timeline, figures, drawing on the video |
| `insights.js`, `social.js`, `talk.js` | figures and encounters worked out from positions; the bubbles are illustration |
| `engine.js`, `nav.js`, `rules.js`, `simulate.mjs` | the service simulation, without drawing |
| `scenes/`, `plans/`, `surroundings/` | sample data: layout and tracks, made-up shelf contents, cameras and hand-placed furniture |
