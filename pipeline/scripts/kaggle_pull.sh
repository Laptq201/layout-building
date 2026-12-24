#!/usr/bin/env bash
# Kéo data/output từ Kaggle về máy (làm TRƯỚC khi session hết hạn).
set -euo pipefail
HOST="${KAGGLE_HOST:-kaggle}"
REMOTE="${KAGGLE_DIR:-/kaggle/working/layout-building}"
cd "$(dirname "$0")/.."

ssh "$HOST" "tar czf - -C $REMOTE data/output" | tar xzf - -C .
echo "pulled -> $(pwd)/data/output"; ls data/output
