#!/usr/bin/env bash
# Boltagon on a Linux machine (x86-64 or ARM64) with no graphics card: environment, models and a user service.
#   scripts/install_linux.sh [--data DIR] [--port 5253] [--hub http://127.0.0.1:5180] [--memory 3G] [--no-service]
set -euo pipefail
cd "$(dirname "$0")/.."
root=$PWD data="$PWD/data" port=5253 hub="" memory=3G service=1
while [ $# -gt 0 ]; do
  case "$1" in
    --data) data=$(realpath -m "$2"); shift 2 ;;
    --port) port=$2; shift 2 ;;
    --hub) hub=$2; shift 2 ;;
    --memory) memory=$2; shift 2 ;;
    --no-service) service=0; shift ;;
    *) sed -n '2,3p' "$0"; exit 2 ;;
  esac
done
if command -v uv >/dev/null; then
  [ -d .venv ] || uv venv .venv -p 3.13
  uv pip install -q -p .venv/bin/python -e ".[processor,documents]"
else
  [ -d .venv ] || python3 -m venv .venv
  .venv/bin/python -m pip install -q -e ".[processor,documents]"
fi
mkdir -p "$data"
.venv/bin/python -m boltagon_hoard.speech_models --data-dir "$data"
[ "$service" = 1 ] || exit 0
unit="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/boltagon.service"
mkdir -p "$(dirname "$unit")"
cat > "$unit" <<EOF
[Unit]
Description=Boltagon: speech for the family
After=network.target

[Service]
WorkingDirectory=$root
Environment=BOLTAGON_DATA_DIR=$data BOLTAGON_PORT=$port PORT_STRICT=1
Environment=BOLTAGON_STT_ENGINE=cpu BOLTAGON_TTS_ENGINE=kokoro BOLTAGON_KOKORO_DIR=$data/models/kokoro BOLTAGON_READING_ENGINE=auto
${hub:+Environment=HOARD_HUB_URL=$hub}
ExecStart=$root/.venv/bin/python -m boltagon_hoard --no-browser
Restart=on-failure
RestartSec=5
MemoryMax=$memory
Nice=2

[Install]
WantedBy=default.target
EOF
systemctl --user daemon-reload
systemctl --user enable boltagon.service
systemctl --user restart boltagon.service
for _ in $(seq 60); do
  if curl -fsS -m 2 "http://127.0.0.1:$port/api/health" >/dev/null 2>&1; then
    echo "Boltagon: http://127.0.0.1:$port"
    exit 0
  fi
  sleep 1
done
journalctl --user -u boltagon.service -n 20 --no-pager
exit 1
