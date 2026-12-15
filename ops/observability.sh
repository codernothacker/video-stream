#!/bin/bash
# Start/stop Prometheus (:9090) and Grafana (:3000) with this repo's configs. Data lives under runs/.
#   ops/observability.sh start | stop | status
# Then open http://127.0.0.1:3000 (dashboard "video-stream: frame funnel").
set -u
ROOT=$(cd "$(dirname "$0")/.." && pwd)
RUNS=$ROOT/runs
export VS_ROOT=$ROOT

start() {
  mkdir -p "$RUNS/prometheus" "$RUNS/grafana/data" "$RUNS/grafana/logs" "$RUNS/grafana/plugins"
  python3 "$ROOT/ops/grafana/make_dashboard.py" >/dev/null
  if ! curl -s 127.0.0.1:9090/-/ready >/dev/null 2>&1; then
    nohup prometheus --config.file="$ROOT/ops/prometheus.yml" --storage.tsdb.path="$RUNS/prometheus" \
      --web.listen-address=127.0.0.1:9090 --storage.tsdb.retention.time=15d > "$RUNS/prometheus.log" 2>&1 &
    echo $! > "$RUNS/prometheus.pid"
  fi
  if ! curl -s 127.0.0.1:3000/api/health >/dev/null 2>&1; then
    nohup grafana server --homepath "$(brew --prefix grafana 2>/dev/null || echo /usr/share/grafana)/share/grafana" \
      --config "$ROOT/ops/grafana/grafana.ini" > "$RUNS/grafana.log" 2>&1 &
    echo $! > "$RUNS/grafana.pid"
  fi
  for i in $(seq 1 30); do
    curl -s 127.0.0.1:9090/-/ready >/dev/null 2>&1 && curl -s 127.0.0.1:3000/api/health >/dev/null 2>&1 && break
    sleep 1
  done
  status
}

stop() {
  for s in grafana prometheus; do
    [ -f "$RUNS/$s.pid" ] && kill "$(cat "$RUNS/$s.pid")" 2>/dev/null && echo "$s stopped"
    rm -f "$RUNS/$s.pid"
  done
}

status() {
  curl -s 127.0.0.1:9090/-/ready >/dev/null 2>&1 && echo "prometheus up: http://127.0.0.1:9090/targets" || echo "prometheus DOWN (see runs/prometheus.log)"
  curl -s 127.0.0.1:3000/api/health >/dev/null 2>&1 && echo "grafana up:    http://127.0.0.1:3000/d/frame-funnel" || echo "grafana DOWN (see runs/grafana.log)"
}

case "${1:-status}" in start) start ;; stop) stop ;; *) status ;; esac
