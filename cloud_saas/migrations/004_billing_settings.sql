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
