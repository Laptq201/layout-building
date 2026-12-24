#!/usr/bin/env bash
# Đẩy code + data/raw lên Kaggle và cài package (không kéo lại deps, Kaggle có sẵn cv2/numpy/matplotlib).
# Dùng: scripts/kaggle_push.sh            (KAGGLE_HOST mặc định: kaggle)
set -euo pipefail
HOST="${KAGGLE_HOST:-kaggle}"
REMOTE="${KAGGLE_DIR:-/kaggle/working/layout-building}"
cd "$(dirname "$0")/.."

tar czf - --exclude=.venv --exclude=__pycache__ --exclude=.pytest_cache \
    --exclude='*.egg-info' --exclude=data/output --exclude=data/hf . \
  | ssh "$HOST" "mkdir -p $REMOTE && tar xzf - -C $REMOTE"

ssh "$HOST" "cd $REMOTE && pip install -q --no-deps -e . && python -c 'import camera2d, cv2; print(\"ok, cv2\", cv2.__version__)'"
echo "pushed -> $HOST:$REMOTE"
