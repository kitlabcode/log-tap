#!/bin/sh
set -eu

quic_pid=""
python_pid=""
cleanup() {
  if [ -n "${quic_pid}" ]; then
    kill "${quic_pid}" 2>/dev/null || true
    wait "${quic_pid}" 2>/dev/null || true
  fi
  if [ -n "${python_pid}" ]; then
    kill "${python_pid}" 2>/dev/null || true
    wait "${python_pid}" 2>/dev/null || true
  fi
}
trap cleanup EXIT INT TERM

/usr/local/bin/log-tap-quic-receiver &
quic_pid=$!

python3.11 server.py &
python_pid=$!

while kill -0 "${python_pid}" 2>/dev/null && kill -0 "${quic_pid}" 2>/dev/null; do
  sleep 1
done
exit 1
