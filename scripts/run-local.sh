#!/usr/bin/env bash
# Run the whole dev stack as local processes (no Docker), for machines where containers
# are unavailable. Needs Python 3.11+, the packages from `make install`, and a PostgreSQL
# reachable at $MMAVIE_DATABASE_URL. Same ports and dev tokens as compose.yaml.
#   scripts/run-local.sh start | stop
# Real Claude LLM instead of llm-fake:  MMAVIE_LLM=claude ANTHROPIC_API_KEY=sk-... scripts/run-local.sh start
set -euo pipefail
cd "$(dirname "$0")/.."
RUN="$PWD/.run"; mkdir -p "$RUN"
: "${MMAVIE_DATABASE_URL:=postgresql://mmavie:dev-postgres-password@127.0.0.1:5432/mmavie}"
export MMAVIE_DATABASE_URL MMAVIE_ENVIRONMENT=dev
PP="packages/mmavie-common/src"

wait_up() { # name url — poll /healthz instead of fixed sleeps (startup races)
  local name=$1 url=$2 try
  for try in $(seq 1 30); do
    if python -c "import urllib.request,sys; urllib.request.urlopen(sys.argv[1], timeout=2)" "$url" >/dev/null 2>&1; then
      echo "up: $name"; return 0
    fi
    sleep 1
  done
  echo "WARNING: $name did not become healthy at $url (see $RUN logs)" >&2
  return 0
}

svc() { # name port pythonpath module [ENV=VAL ...]
  local name=$1 port=$2 path=$3 module=$4; shift 4
  env PYTHONPATH="$PP:$path" "$@" uvicorn --factory "$module" --host 127.0.0.1 --port "$port" \
    >"$RUN/$name.log" 2>&1 & echo $! >"$RUN/$name.pid"
}

case "${1:-start}" in
  start)
    python db/migrate.py
    if [ "${MMAVIE_LLM:-fake}" = "claude" ]; then
      : "${ANTHROPIC_API_KEY:?MMAVIE_LLM=claude requires ANTHROPIC_API_KEY in the environment}"
      svc llm-Muse 8091 services/llm-claude mmavie_llm_claude.main:app_factory \
        MMAVIE_SERVICE_NAME=llm-Muse MMAVIE_SERVICE_TOKENS=gateway:dev-gateway-to-Muse \
        ANTHROPIC_API_KEY="$ANTHROPIC_API_KEY" MMAVIE_ANTHROPIC_MODEL="${LLM_MODEL:-claude-haiku-4-5}"
      LLM_NAME=llm-Muse; LLM_PORT=8091
      ROUTES_FILE=config/gateway.routes.local-claude.json
      LLM_ENV="LLM_CLAUDE_TOKEN=dev-gateway-to-Muse"
    else
      svc llm-fake 8090 services/llm-fake mmavie_llm_fake.main:app_factory \
        MMAVIE_SERVICE_NAME=llm-fake MMAVIE_SERVICE_TOKENS=gateway:dev-gateway-to-llm MMAVIE_FAKE_TOKEN_DELAY_MS=20
      LLM_NAME=llm-fake; LLM_PORT=8090
      ROUTES_FILE=config/gateway.routes.local.json
      LLM_ENV="LLM_UPSTREAM_TOKEN=dev-gateway-to-llm"
    fi
    (cd services/speech
     env SPEECH_BACKEND=fake SPEECH_DATA_DIR="$RUN/speech-data" SPEECH_API_KEYS=gateway:dev-gateway-to-speech \
       uvicorn --factory app.main:app_factory --host 127.0.0.1 --port 8001 >"$RUN/speech.log" 2>&1 &
     echo $! >"$RUN/speech.pid")
    wait_up speech http://127.0.0.1:8001/healthz
    wait_up "$LLM_NAME" "http://127.0.0.1:$LLM_PORT/healthz"
    svc gateway 8080 services/gateway mmavie_gateway.main:app_factory MMAVIE_SERVICE_NAME=gateway \
      MMAVIE_SERVICE_TOKENS=console:dev-console-to-gateway,runtime:dev-runtime-to-gateway \
      MMAVIE_GATEWAY_ROUTES_FILE="$ROUTES_FILE" \
      $LLM_ENV SPEECH_UPSTREAM_TOKEN=dev-gateway-to-speech
    svc agent-runtime 8081 services/agent-runtime mmavie_runtime.main:app_factory MMAVIE_SERVICE_NAME=agent-runtime \
      MMAVIE_SERVICE_TOKENS=console:dev-console-to-runtime,audio:dev-audio-to-runtime \
      MMAVIE_GATEWAY_URL=http://127.0.0.1:8080 MMAVIE_GATEWAY_TOKEN=dev-runtime-to-gateway
    svc audio-engine 8082 services/audio-engine mmavie_audio.main:app_factory MMAVIE_SERVICE_NAME=audio-engine \
      MMAVIE_SERVICE_TOKENS=console:dev-console-to-audio
    svc model-registry 8083 services/model-registry mmavie_registry.main:app_factory MMAVIE_SERVICE_NAME=model-registry \
      MMAVIE_SERVICE_TOKENS=console:dev-console-to-registry
    wait_up gateway http://127.0.0.1:8080/healthz
    wait_up agent-runtime http://127.0.0.1:8081/healthz
    wait_up audio-engine http://127.0.0.1:8082/healthz
    wait_up model-registry http://127.0.0.1:8083/healthz
    echo "started; logs in $RUN/"
    ;;
  stop)
    for f in "$RUN"/*.pid; do [ -f "$f" ] && kill "$(cat "$f")" 2>/dev/null || true; rm -f "$f"; done
    echo stopped
    ;;
  *) echo "usage: $0 start|stop" >&2; exit 2 ;;
esac
