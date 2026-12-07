CREATE TABLE IF NOT EXISTS log_events (
    id BIGSERIAL PRIMARY KEY,
    received_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    host TEXT NOT NULL,
    source_file TEXT NOT NULL,
    payload JSONB NOT NULL
);

CREATE INDEX IF NOT EXISTS log_events_received_at_idx
    ON log_events (received_at DESC);

CREATE INDEX IF NOT EXISTS log_events_host_idx
    ON log_events (host);

CREATE INDEX IF NOT EXISTS log_events_source_file_idx
    ON log_events (source_file);

CREATE INDEX IF NOT EXISTS log_events_payload_idx
    ON log_events USING GIN (payload);
