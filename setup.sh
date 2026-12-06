#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"

echo "=== BN-MOM-Tool Setup (Bright Nexus Minutes of Meeting) ==="

gen_random_alnum() {
  local len="${1:-18}"
  if command -v openssl >/dev/null 2>&1; then
    openssl rand -base64 48 | tr -dc 'A-Za-z0-9' | head -c "$len"
  else
    tr -dc 'A-Za-z0-9' </dev/urandom | head -c "$len"
  fi
}

gen_random_hex() {
  local bytes="${1:-32}"
  if command -v openssl >/dev/null 2>&1; then
    openssl rand -hex "$bytes"
  else
    od -An -tx1 -N "$bytes" /dev/urandom | tr -d ' \n'
  fi
}

if ! command -v docker >/dev/null 2>&1; then
  echo "[!] Docker is not installed. Install Docker Engine + docker-compose-plugin first."
  exit 1
fi

if ! docker compose version >/dev/null 2>&1; then
  echo "[!] 'docker compose' plugin not found. Install docker-compose-plugin and re-run."
  exit 1
fi

mkdir -p data/inbox data/uploads data/work data/reports data/brand
if command -v getenforce >/dev/null 2>&1 && [[ "$(getenforce)" == "Enforcing" ]]; then
  if command -v chcon >/dev/null 2>&1; then
    echo "[*] SELinux Enforcing detected -> labeling ./data"
    chcon -Rt container_file_t ./data || true
  fi
fi

CREATED_ENV=0
if [[ ! -f .env ]]; then
  ADMIN_USER="admin"
  ADMIN_PASSWORD="$(gen_random_alnum 18)"
  SESSION_SECRET="$(gen_random_hex 32)"

  cat > .env <<EOF
ADMIN_USER=${ADMIN_USER}
ADMIN_PASSWORD=${ADMIN_PASSWORD}
SESSION_SECRET=${SESSION_SECRET}

APP_PORT=8082
LLM_PROVIDER=ollama
OLLAMA_MODEL=qwen3:4b
OLLAMA_NUM_CTX=4096
OPENAI_API_BASE=
OPENAI_API_KEY=
OPENAI_MODEL=gpt-4o-mini

CPU_THREADS=4
SAMPLE_FPS=0.5
MAX_KEYFRAMES=180
WHISPER_MODEL=base
DEFAULT_LANGUAGE=auto
ENABLE_DIARIZATION=true
DIARIZATION_THRESHOLD=0.5
MAX_UPLOAD_MB=8192

BN_CLASSIFICATION="CONFIDENTIAL"
BN_COMPANY_SHORT="Bright Nexus"
BN_COMPANY_LEGAL="BRIGHT NEXUS SDN. BHD."
BN_COMPANY_REG=""
BN_ADDRESS=""
BN_PHONE=""
BN_FAX=""
BN_EMAIL=""
BN_WEBSITE="www.brightnexus.com"
EOF
  chmod 600 .env
  CREATED_ENV=1
  echo "[+] Created .env with generated Web GUI credentials."
else
  echo "[*] Using existing .env configuration."
fi

# Read key settings from .env safely (handles values containing spaces even if unquoted)
read_env_var() {
  local key="$1"
  local default_val="$2"
  local line val
  line="$(grep -E "^${key}=" .env | tail -n 1 || true)"
  if [[ -z "$line" ]]; then
    printf '%s' "$default_val"
    return
  fi
  val="${line#*=}"
  val="${val%$'\r'}"
  if [[ "$val" =~ ^\"(.*)\"$ ]]; then
    val="${BASH_REMATCH[1]}"
  elif [[ "$val" =~ ^\'(.*)\'$ ]]; then
    val="${BASH_REMATCH[1]}"
  fi
  printf '%s' "${val:-$default_val}"
}

OLLAMA_MODEL="$(read_env_var OLLAMA_MODEL qwen3:4b)"
APP_PORT="$(read_env_var APP_PORT 8082)"
ENABLE_DIARIZATION="$(read_env_var ENABLE_DIARIZATION true)"

echo "[*] Building and starting BN-MOM-Tool containers..."
docker compose up -d --build

echo "[*] Waiting for Ollama service..."
for i in $(seq 1 30); do
  if docker exec bn-mom-ollama ollama list >/dev/null 2>&1; then
    break
  fi
  sleep 2
done

echo "[*] Pulling local LLM model '${OLLAMA_MODEL}'..."
docker exec bn-mom-ollama ollama pull "${OLLAMA_MODEL}"

if [[ "${ENABLE_DIARIZATION,,}" == "true" ]]; then
  echo "[*] Pre-caching sherpa-onnx diarization models..."
  docker exec bn-mom-web python -c "from pathlib import Path; from app.pipeline.diarize import ensure_diarization_models; ensure_diarization_models(Path('/root/.cache/sherpa-onnx'))" \
    || echo "[!] Diarization pre-fetch skipped (will retry on first media job)."
fi

HOST_IP=$(hostname -I 2>/dev/null | awk '{print $1}' || echo "localhost")
echo ""
echo "=================================================="
echo " BN-MOM-Tool is running!"
echo " Web GUI URL : http://${HOST_IP}:${APP_PORT}"
if [[ "$CREATED_ENV" -eq 1 ]]; then
  echo " Username    : ${ADMIN_USER}"
  echo " Password    : ${ADMIN_PASSWORD}"
else
  echo " Credentials : See ${PROJECT_DIR}/.env"
fi
echo " Inbox path  : ${PROJECT_DIR}/data/inbox"
echo "=================================================="
