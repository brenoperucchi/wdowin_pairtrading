-- Configuração da Asaas feita pelo painel administrativo (Pagamentos > Asaas). Execute no SQL Editor do Supabase.
-- Segredos (chave da API, token do webhook) ficam CIFRADOS em `value`; `is_secret` diz quais são.
CREATE TABLE IF NOT EXISTS billing_settings (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL DEFAULT '',
    is_secret   BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_by  TEXT NOT NULL DEFAULT ''
);

-- Histórico de quem mudou o quê. Nunca guarda o valor, só o fim (4 caracteres) de segredos.
CREATE TABLE IF NOT EXISTS billing_settings_audit (
    id          BIGSERIAL PRIMARY KEY,
    key         TEXT NOT NULL,
    action      TEXT NOT NULL,
    actor       TEXT NOT NULL DEFAULT '',
    detail      TEXT NOT NULL DEFAULT '',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE billing_settings ENABLE ROW LEVEL SECURITY;
ALTER TABLE billing_settings_audit ENABLE ROW LEVEL SECURITY;

-- Registro de transmissão da Asaas: cada pedido recebido no webhook (aceito ou recusado) e cada chamada nossa à Asaas.
-- Tela Pagamentos > Asaas > Requisições. Cabeçalhos, corpos e passos ficam mascarados (token, CPF/CNPJ, e-mail, telefone, nome).
CREATE TABLE IF NOT EXISTS billing_transmissions (
    id               BIGSERIAL PRIMARY KEY,
    direction        TEXT NOT NULL CHECK (direction IN ('in', 'out')),
    method           TEXT NOT NULL DEFAULT '',
    path             TEXT NOT NULL DEFAULT '',
    status_code      INTEGER NOT NULL DEFAULT 0,
    outcome          TEXT NOT NULL DEFAULT '',
    event_type       TEXT NOT NULL DEFAULT '',
    event_id         TEXT NOT NULL DEFAULT '',
    ip               TEXT NOT NULL DEFAULT '',
    duration_ms      INTEGER NOT NULL DEFAULT 0,
    detail           TEXT NOT NULL DEFAULT '',
    request_headers  TEXT NOT NULL DEFAULT '{}',
    request_body     TEXT NOT NULL DEFAULT '',
    response_body    TEXT NOT NULL DEFAULT '',
    steps            TEXT NOT NULL DEFAULT '[]',
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS billing_transmissions_created_idx ON billing_transmissions (id DESC);
ALTER TABLE billing_transmissions ENABLE ROW LEVEL SECURITY;
