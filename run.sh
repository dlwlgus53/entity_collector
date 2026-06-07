#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

PORT="${PORT:-5000}"
HOST="${HOST:-0.0.0.0}"

if [[ ! -x ".venv/bin/flask" ]]; then
  echo "Missing .venv. Run dependency setup first."
  echo "  /home/jihyunlee/anaconda3/envs/panic/bin/python -m venv .venv"
  echo "  .venv/bin/python -m pip install -r requirements.txt"
  exit 1
fi

if [[ ! -x "tools/mkcert" ]]; then
  mkdir -p tools
  curl -L --fail -o tools/mkcert \
    https://github.com/FiloSottile/mkcert/releases/latest/download/mkcert-v1.4.4-linux-amd64
  chmod +x tools/mkcert
fi

mkdir -p certs

PUBLIC_IP="${PUBLIC_IP:-}"
if [[ -z "$PUBLIC_IP" ]]; then
  PUBLIC_IP="$(hostname -I | tr ' ' '\n' | grep -E '^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$' | grep -vE '^(127|172\.1[7-9]|172\.2[0-9]|172\.3[0-1])\.' | head -n 1 || true)"
fi
if [[ -z "$PUBLIC_IP" ]]; then
  PUBLIC_IP="$(hostname -I | tr ' ' '\n' | grep -E '^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$' | grep -v '^127\.' | head -n 1 || true)"
fi
if [[ -z "$PUBLIC_IP" ]]; then
  echo "Could not detect an external IPv4 address. Set PUBLIC_IP manually."
  echo "  PUBLIC_IP=192.168.0.10 ./run.sh"
  exit 1
fi

CERT_FILE="certs/dev-${PUBLIC_IP}.pem"
KEY_FILE="certs/dev-${PUBLIC_IP}-key.pem"

if [[ ! -f "$CERT_FILE" || ! -f "$KEY_FILE" ]]; then
  tools/mkcert \
    -cert-file "$CERT_FILE" \
    -key-file "$KEY_FILE" \
    localhost 127.0.0.1 ::1 "$PUBLIC_IP"
fi

export PUBLIC_BASE_URL="${PUBLIC_BASE_URL:-https://${PUBLIC_IP}:${PORT}}"
export SESSION_COOKIE_SECURE="${SESSION_COOKIE_SECURE:-1}"

echo "Starting ASR Entity Collector"
echo "  Local:    https://localhost:${PORT}/admin/login"
echo "  External: ${PUBLIC_BASE_URL}/admin/login"
echo
echo "If another device shows a certificate warning, install this mkcert CA on that device:"
echo "  $(tools/mkcert -CAROOT)/rootCA.pem"
echo

exec .venv/bin/flask --app run.py run \
  --host "$HOST" \
  --port "$PORT" \
  --cert "$CERT_FILE" \
  --key "$KEY_FILE"
