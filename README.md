# log-tap

Collect `/var/log` files from bare-metal Linux test servers in one PostgreSQL
database and a lightweight browser UI. The receiver uses Python's standard HTTP
server plus `psycopg`; QUIC ingestion and the shipper's sender use Go. The
shipper itself uses Python's standard library.

## 1. Database and Compose stack

[`db/schema.sql`](db/schema.sql) creates the `log_events` table and indexes for
receipt time, host, source path, and the `JSONB` payload. PostgreSQL runs from a
persistent volume, and the receiver waits for the database healthcheck.

Generate a certificate for the receiver's stable DNS name or LAN IP, then start
the stack:

```bash
cp .env.example .env
# Set a real POSTGRES_PASSWORD in .env.
bash scripts/generate-quic-cert.sh 192.0.2.20
docker compose up --build -d
docker compose ps
docker compose exec postgres \
  sh -c 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
docker compose exec postgres \
  sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "\\d+ log_events"'
```

The certificate-generation script replaces any existing certificate and key.
If you rotate them, update the trusted certificate on every shipper.

The schema is applied by PostgreSQL's initialization directory only when the
data volume is first created. For an existing database, apply updates manually:

```bash
docker compose exec -T postgres \
  sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < db/schema.sql
```

QUIC uses UDP port `8788` and encrypts traffic while verifying the receiver's
certificate. Clients are not authenticated, so restrict UDP `8788` to trusted
shippers. The UI and query API use HTTP on TCP `8787` and have no
authentication; restrict them to trusted networks as well.

Colima's SSH port forwarder does not support UDP. To publish QUIC to the Mac
and its network, restart Colima with its gRPC forwarder:

```bash
colima stop
colima start --port-forwarder grpc
```

This interrupts all containers in the Colima VM. Confirm the containers are
running again and that UDP `8788` is reachable from each shipper.

## 2. Receiver and browser UI

Open <http://localhost:8787/> after the stack is healthy. The UI supports `host` and `source_file` filters, database-backed autocomplete
suggestions, full payload text search, manual refresh, and a live server-sent
event stream. Leave either filter blank to watch all values, or enter
comma-separated values to watch multiple servers or files in the same stream.
New matching events appear immediately and the table stays bounded by the
selected limit.

Check querying:

```bash
curl --fail-with-body \
  'http://localhost:8787/api/logs?host=test-node-01&limit=20'

docker compose exec postgres \
  sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  -c "SELECT received_at, host, source_file, payload FROM log_events ORDER BY id DESC LIMIT 10;"'
```

Log ingestion is QUIC-only: the receiver does not accept HTTP `POST /ingest`.
QUIC batches contain `{"events": [...]}`, up to 10,000 events and 10 MiB.
`GET /api/logs` accepts `host`, `source_file`,
`q`, and `limit` (1-1000). `host` and `source_file` can be comma-separated or
repeated query parameters to combine multiple exact values.

## 3. Config-driven shipper

The shipper requires Python 3.11, the bundled QUIC sender, and no pip
dependencies. Set `receiver_url` to the central host, configure certificate
verification, and list literal paths or glob patterns in `paths`. The tailer
detects replacement (rotation) and truncation, buffers
complete lines, retries failed QUIC batches, and stores offsets in the systemd
managed `/var/lib/log-tap-shipper` state directory. Delivery is at-least-once;
a crash after the receiver accepts a batch but before state is saved may replay
that batch.

Verify and operate the service:

```bash
systemctl status log-tap-shipper.service
journalctl -u log-tap-shipper.service -f
sudo systemctl restart log-tap-shipper.service
sudo systemctl stop log-tap-shipper.service
sudo systemctl start log-tap-shipper.service
ps -ef | grep '[p]ython3 -m shipper'
```

## Remote receiver deployment

Run the central stack on a dedicated server and expose TCP port `8787` and UDP
port `8788` only to the appropriate trusted networks. The receiver/UI container
uses AlmaLinux 9 by default; set
`ALMA_VERSION` in `.env` to select another AlmaLinux major version:

```bash
git clone https://github.com/kitlabcode/log-tap.git
cd log-tap
cp .env.example .env
# Set a strong POSTGRES_PASSWORD.
# Optionally change LOG_TAP_PORT and QUIC_PORT in .env.
bash scripts/generate-quic-cert.sh 192.0.2.20
docker compose up --build -d
docker compose ps
curl --fail http://127.0.0.1:8787/health
```

Use the receiver's real DNS name or IP when generating the one-year lab
certificate. Copy `certs/server.crt` to each shipper; keep `server.key`
private. Open UDP/8788 between the lab servers and receiver. The QUIC receiver
inserts into the `log_events` table used by the browser UI/API.

Use a stable receiver hostname or IP address from every lab server. On the
receiver, allow port `8787` only from the lab-server subnet:

```bash
# Example for firewalld systems:
sudo firewall-cmd --permanent \
  --add-rich-rule='rule family="ipv4" source address="LAB_SUBNET/24" port port="8787" protocol="tcp" accept'
sudo firewall-cmd --permanent \
  --add-rich-rule='rule family="ipv4" source address="LAB_SUBNET/24" port port="8788" protocol="udp" accept'
sudo firewall-cmd --reload
```

For another trusted central server outside the lab subnet, replace
`LAB_SUBNET/24` with the narrow allowed subnet.

## Roll out the shipper

On each lab server, install Python 3.11 and Go 1.24 or newer, then run the
installer from this repository. Alternatively, use the RPM below to avoid
installing Go on the server:

```bash
git clone https://github.com/kitlabcode/log-tap.git
cd log-tap
sudo bash shipper/install.sh
sudoedit /etc/log-tap/shipper.toml
```

Copy the receiver's certificate to `/etc/log-tap/quic-ca.crt`, then set the
central receiver URL and that server's exact paths or glob patterns:

```toml
[shipper]
receiver_url = "quic://log-tap.example.net:8788/ingest"
quic_ca_file = "/etc/log-tap/quic-ca.crt"
paths = [
  "/var/log/syslog",
  "/var/log/my-application/*.log",
  "/opt/services/*/logs/*.log",
]
start_at = "end"
```

The URL host must match the certificate. If connecting using a different
address, set `quic_server_name` to the certificate's DNS name or IP:

```toml
[shipper]
receiver_url = "quic://192.0.2.20:8788/ingest"
paths = ["/var/log/syslog", "/var/log/my-application/*.log"]
quic_ca_file = "/etc/log-tap/quic-ca.crt"
quic_server_name = "receiver.example.net"
```

For temporary lab testing only, set `quic_insecure_skip_verify = true` instead
of supplying `quic_ca_file`. This disables certificate verification and should
not be used on an untrusted network.

Start and verify:

```bash
sudo systemctl restart log-tap-shipper.service
systemctl status log-tap-shipper.service
journalctl -u log-tap-shipper.service -n 50 --no-pager
```

Existing HTTP shipper configurations must be migrated to QUIC before upgrading:
set the `quic://` receiver URL and CA file as above, and change or remove
`transport = "http"`. HTTP ingestion is no longer available.

Files listed in `paths` must be readable by root, as the systemd unit runs as
root. Hostnames default to the server's `socket.gethostname()` result and can be
overridden with `hostname = "lab-node-01"`. The installer preserves an existing
configuration file, so rerunning it does not overwrite host-specific paths.

Useful rollout checks:

```bash
# On a lab server, append one test line to a configured writable log.
sudo sh -c 'echo "log-tap shipper test $(date -Is)" >> /var/log/LOG_FILE'

# On the central receiver, verify the host is present.
curl --fail-with-body \
  'http://log-tap.example.net:8787/api/logs?host=lab-node-01&limit=10'
```

On systems that copy the shipper's journal entries into `/var/log/messages`,
startup and error messages may appear in the collected logs. Successful
delivery messages are logged at debug level to avoid a feedback loop. To exclude
all shipper messages from rsyslog while retaining journal access, add an early
`/etc/rsyslog.d/00-log-tap-shipper.conf` containing
`if $programname == "log-tap-shipper" then stop`. Validate with
`rsyslogd -N1` before restarting rsyslog. This excludes shipper messages from
all rsyslog destinations, not just `/var/log/messages`.

For unattended rollout, distribute a host-specific TOML file first, then copy
the repository and invoke the installer with that file:

```bash
sudo bash shipper/install.sh /path/to/lab-node-01.toml
sudo install -m 0644 /path/to/server.crt /etc/log-tap/quic-ca.crt
sudo systemctl restart log-tap-shipper.service
```

An explicit config argument replaces `/etc/log-tap/shipper.toml`; without one,
the installer preserves an existing config or creates the example. The script
installs and enables the unit but never starts it with an unconfigured example.
This repository includes role-oriented starting points in
[`shipper/configs/`](shipper/configs).

## RPM installation

The RPM includes the Python shipper, QUIC helper, setup command, and systemd
unit; Go and Git are not required on the target server. Releases provide
AlmaLinux 9 packages for `x86_64` and `aarch64`.

First, securely copy the receiver's **public certificate** (not its private
key) to the target, for example from the receiver:

```bash
scp certs/server.crt USER@SERVER:~/log-tap-ca.crt
```

Once a release has been published, install it on the target server:

```bash
VERSION=1.0.0  # Replace with the published release version.
ARCH=$(uname -m)  # x86_64 or aarch64
RPM="log-tap-shipper-${VERSION}-1.el9.${ARCH}.rpm"
BASE="https://github.com/kitlabcode/log-tap/releases/download/v${VERSION}"
curl -fLO "$BASE/$RPM"
curl -fLO "$BASE/SHA256SUMS"
sha256sum --check --ignore-missing SHA256SUMS && \
  sudo dnf install -y "./$RPM" && \
  sudo log-tap-setup \
    --receiver "quic://RECEIVER_HOST:8788/ingest" \
    --ca-file "$HOME/log-tap-ca.crt"
systemctl status log-tap-shipper.service
journalctl -u log-tap-shipper.service -n 50 --no-pager
```

The setup command configures `/var/log/messages`, copies the trusted
certificate, and enables and restarts the service. Add `--path` for each
different log path or glob; repeat it for multiple paths. Set `--server-name`
if the certificate's name differs from the receiver URL. Setup refuses to
overwrite a custom configuration unless `--replace` is supplied; back up the
existing configuration first if it needs to be retained. The RPM itself marks
the configuration `noreplace` during upgrades.

Release RPMs are currently unsigned. The SHA-256 file detects accidental
corruption but is not an independent signature: a compromised release could
replace both files. Verify the release source and use your organization's RPM
signing and distribution process if signature verification is required. The
package requires AlmaLinux's `python3.11` package and runs it from
`/usr/bin/python3.11`.

### Build and publish

The version-tag workflow builds both RPM architectures and attaches them and
`SHA256SUMS` to a public GitHub release when a `vMAJOR.MINOR.PATCH` tag is
pushed. Review the commit and package contents before publishing: the release,
workflow logs, and everything committed to this public repository are public.
Never commit or publish `.env`, server logs, private keys, or server-specific
configuration. The certificate must be distributed separately.

To build locally instead:

```bash
# Build on this development machine.
bash scripts/build-shipper-rpm.sh 1.0.0 x86_64
# For ARM64 servers:
# bash scripts/build-shipper-rpm.sh 1.0.0 aarch64
```

The build script uses local `rpmbuild` when available, otherwise it uses the
Docker CLI with AlmaLinux 9. Override the build container with
`ALMA_VERSION=8` for AlmaLinux 8 or `ALMA_VERSION=9` for AlmaLinux 9. Build with
the same major version as the target servers when possible:

```bash
ALMA_VERSION=9 bash scripts/build-shipper-rpm.sh 1.0.0 x86_64
```

Set `RPM_BUILD_BACKEND=docker` to use the AlmaLinux build container even when
`rpmbuild` is installed on the host. The release workflow uses this option.

## Development checks

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r receiver/requirements.txt
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m compileall -q receiver shipper
docker compose config
cd transport
GOSUMDB=off go test ./...
cd ..
```

The initial startup defaults to `start_at = "end"` so it does not unexpectedly
backfill all historical logs. Change it to `"beginning"` for a deliberate
first-run backfill.