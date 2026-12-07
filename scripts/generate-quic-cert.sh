#!/usr/bin/env bash
set -euo pipefail

if [[ "$#" -lt 1 ]]; then
  echo "Usage: $0 <receiver-dns-or-ip>" >&2
  exit 2
fi

name="$1"
output="${2:-certs}"
mkdir -p "${output}"

if [[ "${name}" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]]; then
  subject_alt_name="IP:${name}"
else
  subject_alt_name="DNS:${name}"
fi

openssl req -x509 -newkey rsa:2048 -nodes -days 365 \
  -keyout "${output}/server.key" \
  -out "${output}/server.crt" \
  -subj "/CN=${name}" \
  -addext "subjectAltName=${subject_alt_name}" 2>/dev/null

chmod 0600 "${output}/server.key"
echo "Created ${output}/server.crt and ${output}/server.key"
echo "Distribute server.crt to lab shippers as their quic_ca_file."
