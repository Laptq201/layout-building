#!/usr/bin/env bash
# Chạy một lệnh trong tmux trên Kaggle (không chết khi rớt mạng), log vào run.log.
# Dùng:
#   scripts/kaggle_run.sh python -m camera2d.layout data/raw/frame.png
#   scripts/kaggle_run.sh log      # xem 20 dòng log cuối
#   scripts/kaggle_run.sh stop     # dừng phiên tmux
set -euo pipefail
HOST="${KAGGLE_HOST:-kaggle}"
REMOTE="${KAGGLE_DIR:-/kaggle/working/layout-building}"
SESSION=c2d

case "${1:-}" in
  "")   echo "usage: $0 <command...> | log | stop" >&2; exit 1 ;;
  log)  ssh "$HOST" "tail -n 20 $REMOTE/run.log; tmux ls 2>/dev/null | grep -q '^$SESSION:' && echo '[running]' || echo '[finished]'" ;;
  stop) ssh "$HOST" "tmux kill-session -t $SESSION" ;;
  *)    CMD="$*"
        ssh "$HOST" "cd $REMOTE && tmux new -d -s $SESSION \"$CMD &> run.log\""
        echo "started in tmux '$SESSION' on $HOST. Theo dõi: $0 log" ;;
esac
