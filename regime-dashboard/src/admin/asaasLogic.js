// Lógica da tela Pagamentos > Asaas (/admin/payments/asaas). Funções puras: a regra fica testável sem tela.
// O servidor é quem valida de verdade; aqui só se evita mandar lixo e se traduz o que ele responde.

export const PLAN_ORDER = ["core", "pro", "quant"];
export const PLAN_LABEL = { core: "CORE", pro: "PRO", quant: "QUANT" };
export const CYCLES = [{ id: "MONTHLY", label: "Mensal" }, { id: "YEARLY", label: "Anual" }];

export const SECRET_LABEL = {
    asaas_api_key: "Chave da API",
    asaas_webhook_token: "Token do webhook",
};

export const SOURCE_LABEL = { painel: "salvo no painel", ambiente: "vem do servidor (.env)", "": "não configurada" };

/** "97", "97,00", "R$ 1.997,50", "97.5" → centavos inteiros, ou null se não for um valor. */
export function parsePriceToCents(text) {
    const raw = String(text ?? "").replace(/[R$\s]/g, "");
    if (!raw) return null;
    let norm = raw;
    if (raw.includes(",")) norm = raw.replace(/\./g, "").replace(",", ".");
    if (!/^\d+(\.\d{1,2})?$/.test(norm)) return null;
    const cents = Math.round(Number(norm) * 100);
    return Number.isFinite(cents) && cents > 0 ? cents : null;
}

/** Centavos → texto para o campo ("97,00"). */
export function centsToField(cents) {
    if (!Number.isFinite(Number(cents)) || Number(cents) <= 0) return "";
    return (Number(cents) / 100).toLocaleString("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

/** Rascunho dos preços a partir do que o servidor devolveu. */
export function plansToDraft(plans) {
    const out = {};
    for (const key of PLAN_ORDER) {
        const p = plans?.[key] || {};
        out[key] = { price: centsToField(p.price_cents), cycle: p.cycle || "MONTHLY" };
    }
    return out;
}

/** Quais planos o rascunho mudou em relação ao salvo. Preço vazio = tirar da venda. */
export function changedPlans(draft, saved) {
    const out = {};
    for (const key of PLAN_ORDER) {
        const d = draft?.[key];
        if (!d) continue;
        const s = saved?.[key] || {};
        const cents = parsePriceToCents(d.price);
        const savedCents = Number(s.price_cents) > 0 ? Number(s.price_cents) : null;
        const cycle = d.cycle || "MONTHLY";
        if (cents === null && d.price.trim() !== "") return { error: `Plano ${PLAN_LABEL[key]}: valor inválido. Use o formato 97,00.` };
        if (cents === savedCents && (cents === null || cycle === (s.cycle || "MONTHLY"))) continue;
        out[key] = cents === null ? {} : { price_cents: cents, cycle };
    }
    return { plans: out };
}

/** Corpo do PUT: só o que o usuário preencheu. Segredo em branco = manter o que já está salvo. */
export function buildSaveBody({ form, plansDraft, savedPlans, confirmProduction = false }) {
    const body = {};
    for (const key of ["asaas_api_key", "asaas_webhook_token", "app_base_url"]) {
        const v = String(form?.[key] ?? "").trim();
        if (v) body[key] = v;
    }
    const planDiff = changedPlans(plansDraft, savedPlans);
    if (planDiff.error) return { error: planDiff.error };
    if (Object.keys(planDiff.plans).length) body.plans = planDiff.plans;
    if (confirmProduction) body.confirm_production = true;
    if (!Object.keys(body).filter((k) => k !== "confirm_production").length) return { error: "Nada para salvar." };
    return { body };
}

/** Chave de produção é reconhecida pelo `_prod_` no meio dela (mesma regra do servidor). */
export function isProductionKey(key) {
    return /^\$aact_/.test(String(key || "").trim()) && String(key).includes("_prod_");
}

export function environmentLabel(env) {
    if (env === "production") return { label: "PRODUÇÃO", tone: "neg", hint: "As cobranças são reais." };
    if (env === "sandbox") return { label: "SANDBOX", tone: "warn", hint: "Ambiente de teste: nenhuma cobrança é real." };
    return { label: "SEM CHAVE", tone: "muted", hint: "Configure a chave da API para vender." };
}

const ACTION_LABEL = { alterada: "alterou", removida: "removeu", testada: "testou a conexão de" };
const KEY_LABEL = {
    asaas_api_key: "a chave da API",
    asaas_webhook_token: "o token do webhook",
    app_base_url: "o endereço do site",
    plans_json: "os preços dos planos",
};

/** Linha legível do histórico: "admin alterou a chave da API (final 1111)". */
export function auditLine(row) {
    const who = row?.actor || "alguém";
    const what = ACTION_LABEL[row?.action] || row?.action || "mexeu em";
    const target = KEY_LABEL[row?.key] || row?.key || "uma configuração";
    const detail = row?.detail ? ` (${row.detail})` : "";
    return `${who} ${what} ${target}${detail}`;
}

/** Tradução dos códigos de erro do servidor para a tela. */
export function errorMessage(err) {
    if (err?.code === "CONFIRM_PRODUCTION") return "confirm_production";
    return String(err?.message || err || "") || "Erro inesperado.";
}

/** Há alguma coisa não salva? (para avisar antes de sair e habilitar o botão). */
export function isDirty({ form, plansDraft, savedPlans }) {
    const res = buildSaveBody({ form, plansDraft, savedPlans });
    return !res.error || res.error !== "Nada para salvar.";
}
