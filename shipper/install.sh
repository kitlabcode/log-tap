#!/usr/bin/env bash
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run as root (for example: sudo ./shipper/install.sh)" >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
CONFIG_SOURCE="${1:-}"
INSTALL_ROOT="/opt/log-tap"
CONFIG_DIR="/etc/log-tap"
CONFIG_FILE="${CONFIG_DIR}/shipper.toml"
UNIT_FILE="/etc/systemd/system/log-tap-shipper.service"

if ! command -v python3.11 >/dev/null 2>&1; then
  echo "Python 3.11 is required at /usr/bin/python3.11." >&2
  exit 1
fi
if ! command -v go >/dev/null 2>&1; then
  echo "Go is required to build the QUIC sender. Alternatively, install the RPM." >&2
  exit 1
fi
if [[ -n "${CONFIG_SOURCE}" && ! -f "${CONFIG_SOURCE}" ]]; then
  echo "Configuration file does not exist: ${CONFIG_SOURCE}" >&2
  exit 1
fi

install -d "${INSTALL_ROOT}" "${CONFIG_DIR}"
rm -rf "${INSTALL_ROOT}/shipper"
install -d "${INSTALL_ROOT}/shipper"
cp "${SCRIPT_DIR}"/*.py "${INSTALL_ROOT}/shipper/"

install -d "${INSTALL_ROOT}/bin" "${INSTALL_ROOT}/share"
install -m 0755 "${SCRIPT_DIR}/bin/log-tap-shipper" "${INSTALL_ROOT}/bin/"
install -m 0755 "${SCRIPT_DIR}/bin/log-tap-setup" "${INSTALL_ROOT}/bin/"
install -m 0644 "${SCRIPT_DIR}/shipper.toml.example" "${INSTALL_ROOT}/share/"
(
  cd "${REPO_ROOT}/transport"
  CGO_ENABLED=0 go build -trimpath -o "${INSTALL_ROOT}/bin/log-tap-quic-send" \
    ./cmd/send
)

if [[ -n "${CONFIG_SOURCE}" ]]; then
  install -m 0640 "${CONFIG_SOURCE}" "${CONFIG_FILE}"
elif [[ ! -f "${CONFIG_FILE}" ]]; then
  install -m 0640 "${SCRIPT_DIR}/shipper.toml.example" "${CONFIG_FILE}"
  echo "Created ${CONFIG_FILE}; edit receiver_url and paths before starting."
fi

install -m 0644 "${SCRIPT_DIR}/log-tap-shipper.service" "${UNIT_FILE}"
systemctl daemon-reload
systemctl enable log-tap-shipper.service

echo "Installed log-tap shipper."
echo "1. Review ${CONFIG_FILE}"
echo "2. Run: systemctl restart log-tap-shipper.service"
echo "3. Run: systemctl status log-tap-shipper.service"
