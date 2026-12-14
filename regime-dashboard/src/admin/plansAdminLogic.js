// Lógica da tela Pagamentos > Planos (/admin/plans). Funções puras: a regra fica testável sem tela.
// O servidor valida de verdade (preço entre R$ 5,00 e R$ 10.000,00, tamanhos dos textos); aqui só se evita mandar lixo.
import { centsToField, parsePriceToCents } from "./asaasLogic.js";

export const PLAN_ORDER = ["core", "pro", "quant"];
export const LIMITS = { tagline: 120, feature: 120, features: 8, promo: 30 };

/** Mesmos itens, em qualquer ordem. */
export function sameSet(a, b) {
    const x = new Set(a || []);
    const y = new Set(b || []);
    return x.size === y.size && [...x].every((k) => y.has(k));
}

/** Liga ou desliga um recurso no rascunho, sem repetir. */
export function toggleAccess(list, key, on) {
    const rest = (list || []).filter((k) => k !== key);
    return on ? [...rest, key] : rest;
}

/** Rascunho dos campos da tela a partir do plano que o servidor devolveu. */
export function planToDraft(plan) {
    const p = plan || {};
    return {
        name: p.name || "",
        price: centsToField(p.price_cents),
        cycle: p.cycle || "MONTHLY",
        enabled: p.enabled !== false,
        tagline: p.tagline || "",
        featuresText: (p.features || []).join("\n"),
        highlight: Boolean(p.highlight),
        access: Array.isArray(p.access) ? [...p.access] : [],
        promo_label: p.promo_label || "",
    };
}

export function featuresFromText(text) {
    return String(text ?? "").split("\n").map((l) => l.trim()).filter(Boolean);
}

/** Erro de preenchimento (texto para a tela) ou "" se está tudo certo. */
export function draftError(draft) {
    if (String(draft.price || "").trim() && parsePriceToCents(draft.price) === null) return "Valor inválido. Use o formato 99,99.";
    if (String(draft.tagline || "").length > LIMITS.tagline) return `A frase da vitrine passa de ${LIMITS.tagline} caracteres.`;
    const feats = featuresFromText(draft.featuresText);
    if (feats.length > LIMITS.features) return `No máximo ${LIMITS.features} itens.`;
    if (feats.some((f) => f.length > LIMITS.feature)) return `Cada item tem no máximo ${LIMITS.feature} caracteres.`;
    if (String(draft.promo_label || "").length > LIMITS.promo) return `O selo de promoção passa de ${LIMITS.promo} caracteres.`;
    return "";
}

/** Só o que mudou em relação ao salvo, no formato do PUT. `{}` = nada mudou. Preço vazio tira o preço (fora da venda). */
export function buildPlanPatch(draft, saved) {
    const err = draftError(draft);
    if (err) return { error: err };
    const base = planToDraft(saved);
    const patch = {};
    const name = String(draft.name || "").trim();
    if (name && name !== base.name) patch.name = name;
    if (draft.cycle !== base.cycle) patch.cycle = draft.cycle;
    if (draft.enabled !== base.enabled) patch.enabled = draft.enabled;
    if (String(draft.tagline).trim() !== base.tagline) patch.tagline = String(draft.tagline).trim();
    if (featuresFromText(draft.featuresText).join("\n") !== base.featuresText) patch.features = featuresFromText(draft.featuresText);
    if (draft.highlight !== base.highlight) patch.highlight = draft.highlight;
    if (sameSet(draft.access, base.access) === false) patch.access = [...draft.access];
    if (String(draft.promo_label).trim() !== base.promo_label) patch.promo_label = String(draft.promo_label).trim();
    const cents = parsePriceToCents(draft.price);
    const savedCents = Number(saved?.price_cents) > 0 ? Number(saved.price_cents) : null;
    if (cents !== savedCents) patch.price_cents = cents;
    return { patch };
}

export function isPlanDirty(draft, saved) {
    const r = buildPlanPatch(draft, saved);
    return Boolean(r.error) || Object.keys(r.patch || {}).length > 0;
}

export const TRIAL_LIMITS = { min: 1, max: 30 };

/** Dias do teste grátis digitados → número inteiro válido, ou null. */
export function parseTrialDays(text) {
    const t = String(text ?? "").trim();
    if (!/^\d{1,3}$/.test(t)) return null;
    const n = Number(t);
    return n >= TRIAL_LIMITS.min && n <= TRIAL_LIMITS.max ? n : null;
}

export function trialDaysError(text) {
    return parseTrialDays(text) === null ? `Informe de ${TRIAL_LIMITS.min} a ${TRIAL_LIMITS.max} dias.` : "";
}

/** Situação para o selo do cartão. */
export function planStatus(plan) {
    if (!plan) return { label: "—", tone: "muted" };
    if (plan.sellable) return { label: plan.promo_label ? `À venda · ${plan.promo_label}` : "À venda", tone: "ok" };
    if (plan.enabled === false) return { label: "Desativado", tone: "muted" };
    return { label: "Sem preço (fora de venda)", tone: "warn" };
}

export function auditText(row) {
    const who = row?.actor || "alguém";
    const what = row?.key === "trial_days" ? "os dias do teste grátis" : "os planos";
    return `${who} ${row?.action === "removida" ? "removeu" : "alterou"} ${what}`;
}
