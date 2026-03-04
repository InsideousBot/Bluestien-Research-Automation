#!/usr/bin/env bash
set -e

cd "$(dirname "$0")"

# Activate virtual environment if present
if [ -f ".venv/bin/activate" ]; then
  source .venv/bin/activate
fi

PORT="${PORT:-8000}"

# ── Start uvicorn in the background ───────────────────────────────────────────
uvicorn main:app --host 127.0.0.1 --port "$PORT" --reload &
UVICORN_PID=$!

# Kill uvicorn when this script exits
trap "kill $UVICORN_PID 2>/dev/null" EXIT

# ── Start ngrok in the background ─────────────────────────────────────────────
ngrok http "$PORT" --log=stdout > /tmp/ngrok_bluestein.log 2>&1 &
NGROK_PID=$!

# ── Wait for ngrok tunnel to come up, then print the public URL ───────────────
echo ""
echo "  Bluestein Research Automation"
echo "  ──────────────────────────────"
echo "  Waiting for ngrok tunnel..."

PUBLIC_URL=""
for i in $(seq 1 20); do
  sleep 1
  PUBLIC_URL=$(curl -s http://localhost:4040/api/tunnels \
    | python3 -c "
import sys, json
try:
    data = json.load(sys.stdin)
    tunnels = data.get('tunnels', [])
    https = [t for t in tunnels if t.get('proto') == 'https']
    print(https[0]['public_url'] if https else '')
except:
    print('')
" 2>/dev/null)
  if [ -n "$PUBLIC_URL" ]; then
    break
  fi
done

if [ -z "$PUBLIC_URL" ]; then
  echo "  WARNING: Could not retrieve ngrok URL. Check http://localhost:4040"
else
  echo ""
  echo "  Public URL (use this in Zapier):"
  echo "  $PUBLIC_URL"
  echo ""
  echo "  Webhook endpoint:"
  echo "  $PUBLIC_URL/ingest"
  echo ""
  echo "  Local docs:"
  echo "  http://127.0.0.1:${PORT}/docs"
fi

echo "  Press Ctrl+C to stop both servers"
echo ""

# ── Wait for Ctrl+C ───────────────────────────────────────────────────────────
wait $UVICORN_PID
