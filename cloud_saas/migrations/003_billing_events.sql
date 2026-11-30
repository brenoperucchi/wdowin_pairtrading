-- Eventos de cobrança dos gateways (idempotência de webhook). Execute no SQL Editor do Supabase.
CREATE TABLE IF NOT EXISTS billing_events (
    id            BIGSERIAL PRIMARY KEY,
    source        TEXT NOT NULL,
    event_id      TEXT NOT NULL,
    event_type    TEXT NOT NULL DEFAULT '',
    payload       JSONB NOT NULL DEFAULT '{}'::jsonb,
    status        TEXT NOT NULL DEFAULT 'received' CHECK (status IN ('received', 'processed', 'skipped', 'failed')),
    detail        TEXT NOT NULL DEFAULT '',
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    processed_at  TIMESTAMPTZ,
    UNIQUE (source, event_id)
);

ALTER TABLE billing_events ENABLE ROW LEVEL SECURITY;
