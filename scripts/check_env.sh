#!/usr/bin/env bash
# Kiểm tra nhanh môi trường làm việc: Colab CLI + kết nối Kaggle (SSH) + opencode agent.
# Dùng: scripts/check_env.sh        (KAGGLE_HOST mặc định: kaggle)
# Luôn thoát 0 để dùng được trong hook; đọc dòng [OK]/[FAIL].
HOST="${KAGGLE_HOST:-kaggle}"

echo "== Kaggle ($HOST) =="
HN=$(ssh -G "$HOST" 2>/dev/null | awk '/^hostname /{print $2}')
echo "hostname trong ~/.ssh/config: ${HN:-?}"
if OUT=$(timeout 15 ssh -o ConnectTimeout=8 -o BatchMode=yes "$HOST" \
    'echo ok; echo "cpu: $(nproc)  ram: $(free -g | awk "/Mem/{print \$2}")G"; \
     PATH=/opt/bin:$PATH LD_LIBRARY_PATH=/usr/local/nvidia/lib64 nvidia-smi -L 2>/dev/null || echo "gpu: none"; \
     ls -d /kaggle/working/layout-building 2>/dev/null && echo "project: pushed" || echo "project: chua push"' 2>&1) \
   && [[ "$OUT" == ok* ]]; then
  echo "[OK] Kaggle ket noi duoc"; echo "$OUT" | tail -n +2 | sed 's/^/  /'
else
  echo "[FAIL] Khong ket noi duoc Kaggle."
  echo "  -> Dung lai tunnel (pipeline/docs/kaggle-ssh-guide.md muc 2-3), roi: setKaggle <host>.trycloudflare.com"
fi

echo "== colab (CLI) =="
export PATH="$HOME/.local/bin:$PATH"
if command -v colab >/dev/null; then
  echo "[OK] colab $(colab version 2>/dev/null | head -1)"
  SESS=$(timeout 25 colab sessions </dev/null 2>&1 | tail -3)
  echo "  sessions: ${SESS:-khong doc duoc (chua dang nhap?)}"
  echo "  $(timeout 25 colab usage </dev/null 2>&1 | grep -E 'balance' | head -1)"
else
  echo "[FAIL] chua cai colab CLI -> uv tool install google-colab-cli (xem AGENTS.md, muc Colab)"
fi

echo "== opencode =="
if command -v opencode >/dev/null; then
  echo "[OK] $(opencode --version 2>/dev/null)"
  FREE=$(timeout 20 opencode models 2>/dev/null | grep -- '-free' || true)
  echo "  model free: $(echo "$FREE" | grep -c .)"
  echo "$FREE" | sed 's/^/    /'
else
  echo "[FAIL] chua cai opencode -> xem docs/opencode-agent.md"
fi
exit 0
