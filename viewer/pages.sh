#!/bin/sh
# Builds the pages with their clips (each under 30 MB): pages.sh [names...]
cd "$(dirname "$0")" || exit 1
C="${CLIPS:-../clips}"          # folder with <scene>_cameras.mp4 (scripts/colab_clip.sh); a page without its clip still works
for s in ${@:-retail_0 retail_0_ai retail_2_ai retail_4_ai store_2_ai store_model}; do
  k=1,2,3,5; case $s in store_*) k=1,2,3,4;; esac          # which camera is in which tile
  r=${s%_ai}; c=$C/${r}_cameras.mp4; [ -f "$C/${r}_cameras_light.mp4" ] && c=$C/${r}_cameras_light.mp4
  if [ -f "$c" ]; then node build.mjs --scene scenes/$s.json --out dist/$s.html --clip "$c" --clip-cams $k; else node build.mjs --scene scenes/$s.json --out dist/$s.html; fi &
done; wait
