# Host configuration examples

Copy the example matching a server role to `/etc/log-tap/shipper.toml`, then
change the `receiver_url`, paths, certificate, and optional hostname. Keep a private,
deployment-specific copy of each host's configuration in your infrastructure
repository or configuration-management system.

The receiver URL should use a stable DNS name or central server address:

```toml
receiver_url = "quic://log-tap.example.net:8788/ingest"
quic_ca_file = "/etc/log-tap/quic-ca.crt"
```

Do not commit production hostnames or internal network details unless the
repository is private and those details are safe to store.
