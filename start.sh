#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PORT="${PORT:-8000}"

if [[ ! -x "$DIR/.venv/bin/python" ]]; then
  echo "Đang cài môi trường Python..."
  python3 -m venv "$DIR/.venv"
  "$DIR/.venv/bin/pip" install --quiet fastapi uvicorn python-multipart
fi

if ss -tln 2>/dev/null | grep -qE ":$PORT[[:space:]]"; then
  echo "❌ Port $PORT đang được dùng (có thể web đang chạy ở cửa sổ khác rồi)."
  echo "   Thử chạy với port khác: PORT=8001 $0"
  echo "   Hoặc tắt tiến trình cũ đang giữ port $PORT."
  exit 1
fi

cleanup() {
  echo ""
  echo "Đang dừng server và ngrok..."
  [[ -n "${SERVER_PID:-}" ]] && kill "$SERVER_PID" 2>/dev/null || true
  [[ -n "${NGROK_PID:-}" ]] && kill "$NGROK_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

cd "$DIR"
"$DIR/.venv/bin/uvicorn" app:app --host 0.0.0.0 --port "$PORT" --log-level warning &
SERVER_PID=$!

# Wait for server
READY=0
for _ in $(seq 1 30); do
  if ! kill -0 "$SERVER_PID" 2>/dev/null; then
    echo "❌ Server không khởi động được."
    exit 1
  fi
  if curl -s "http://127.0.0.1:$PORT/api/boxes" >/dev/null 2>&1; then
    READY=1
    break
  fi
  sleep 0.2
done
if [[ "$READY" -ne 1 ]]; then
  echo "❌ Server khởi động quá lâu."
  exit 1
fi

PUBLIC_URL=""
if command -v ngrok >/dev/null 2>&1; then
  ngrok http "$PORT" --log=stdout >/tmp/box-photo-ngrok.log 2>&1 &
  NGROK_PID=$!
  for _ in $(seq 1 30); do
    PUBLIC_URL="$(python3 -c '
import json, urllib.request
try:
    with urllib.request.urlopen("http://127.0.0.1:4040/api/tunnels", timeout=0.5) as r:
        data = json.load(r)
        for t in data.get("tunnels", []):
            if t.get("public_url", "").startswith("https://"):
                print(t["public_url"])
                break
except Exception:
    pass
' 2>/dev/null || true)"
    if [[ -n "$PUBLIC_URL" ]]; then
      break
    fi
    sleep 0.4
  done
fi

echo "============================================================"
echo "  BOX PHOTO WEB ĐANG CHẠY"
echo "------------------------------------------------------------"
echo "  Trang Admin (ở nhà):   http://localhost:$PORT/admin"
if [[ -n "$PUBLIC_URL" ]]; then
  echo "  Link gửi cho bên kia:  $PUBLIC_URL"
else
  echo "  Link LAN/Local:        http://localhost:$PORT/"
  echo "  (Không mở được ngrok, xem /tmp/box-photo-ngrok.log)"
fi
echo "  Thư mục lưu ảnh:       $DIR/uploads"
echo "------------------------------------------------------------"
echo "  Nhấn Ctrl+C để dừng."
echo "============================================================"

wait "$SERVER_PID"
