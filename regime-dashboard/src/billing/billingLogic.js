// Regras puras da área de assinatura (sem React nem rede), para testar sem navegador.
import { TEXT } from "./billingText.js";

const PAYMENT_METHODS_WITH_DOCUMENT = ["pix", "boleto"];

export function formatBrl(cents) {
    const n = Number(cents) / 100;
    return n.toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
}

export function cycleSuffix(cycle) {
    return cycle === "YEARLY" ? TEXT.perYear : TEXT.perMonth;
}

export function methodNeedsDocument(method) {
    return PAYMENT_METHODS_WITH_DOCUMENT.includes(method);
}

export function onlyDigits(raw) {
    return String(raw ?? "").replace(/\D/g, "");
}

/** Máscara de CPF (11 dígitos) ou CNPJ (14) enquanto a pessoa digita. */
export function maskDocument(raw) {
    const d = onlyDigits(raw).slice(0, 14);
    if (d.length <= 11) {
        return d.replace(/^(\d{3})(\d)/, "$1.$2").replace(/^(\d{3})\.(\d{3})(\d)/, "$1.$2.$3").replace(/\.(\d{3})(\d)/, ".$1-$2");
    }
    return d
        .replace(/^(\d{2})(\d)/, "$1.$2")
        .replace(/^(\d{2})\.(\d{3})(\d)/, "$1.$2.$3")
        .replace(/\.(\d{3})(\d)/, ".$1/$2")
        .replace(/(\d{4})(\d)/, "$1-$2");
}

function cpfOk(d) {
    if (d.length !== 11 || /^(\d)\1+$/.test(d)) return false;
    for (const n of [9, 10]) {
        let s = 0;
        for (let i = 0; i < n; i += 1) s += Number(d[i]) * (n + 1 - i);
        if (Number(d[n]) !== ((s * 10) % 11) % 10) return false;
    }
    return true;
}

function cnpjOk(d) {
    if (d.length !== 14 || /^(\d)\1+$/.test(d)) return false;
    const w12 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2];
    const w13 = [6, ...w12];
    for (const [n, w] of [[12, w12], [13, w13]]) {
        let s = 0;
        for (let i = 0; i < n; i += 1) s += Number(d[i]) * w[i];
        const r = s % 11;
        if (Number(d[n]) !== (r < 2 ? 0 : 11 - r)) return false;
    }
    return true;
}

/** Validação só para avisar na tela; quem decide é o servidor. */
export function isValidDocument(raw) {
    const d = onlyDigits(raw);
    return cpfOk(d) || cnpjOk(d);
}

/** Texto do erro do servidor: mensagem amigável por código; o detalhe cru só quando o código não é conhecido. */
export function errorMessage(code, detail) {
    return TEXT.errors[code] || detail || TEXT.errorFallback;
}

/** Pode enviar o formulário de assinatura? */
export function canSubmitCheckout({ plan, method, document, submitting }) {
    if (submitting || !plan || !plan.available || !method) return false;
    if (methodNeedsDocument(method) && !isValidDocument(document)) return false;
    if (method === "card" && onlyDigits(document) && !isValidDocument(document)) return false; // opcional, mas se vier tem de valer
    return true;
}

/** Corpo do POST /api/v1/billing/checkout. Pix e boleto exigem o documento; no cartão ele é opcional e só pré-preenche a página da Asaas. */
export function buildCheckoutBody({ plan, method, document }) {
    const body = { plan: plan.key, method };
    if (methodNeedsDocument(method) || (method === "card" && isValidDocument(document))) body.cpf_cnpj = onlyDigits(document);
    return body;
}

const PLAN_RANK = { none: 0, trial: 0, core: 1, pro: 2, quant: 3 };
export const PAID_PLAN_KEYS = ["core", "pro", "quant"];

/**
 * Estado do cartão de um plano para quem está vendo a tela:
 * current (plano atual ativo), included (menor que o atual, já coberto), upgrade (maior que o atual ativo),
 * subscribe (sem assinatura ativa) ou unavailable (sem preço no catálogo). Espelha a regra do servidor (ALREADY_SUBSCRIBED).
 */
export function planCardState(plan, subscription) {
    if (!plan || !plan.available) return "unavailable";
    const cur = String(subscription?.plan || "none").toLowerCase();
    if (!subscription?.active || !PAID_PLAN_KEYS.includes(cur)) return "subscribe";
    const diff = (PLAN_RANK[plan.key] ?? 99) - (PLAN_RANK[cur] ?? 0);
    if (diff === 0) return "current";
    return diff < 0 ? "included" : "upgrade";
}

/** Só planos "subscribe" e "upgrade" podem ser escolhidos. */
export function isChoosable(state) {
    return state === "subscribe" || state === "upgrade";
}

export function restrictedMessage(reason) {
    return reason === "TRIAL_EXPIRED" ? TEXT.restrictedTrial : TEXT.restrictedInactive;
}

/** A confirmação do pagamento chegou? (a tela de sucesso consulta /billing/status até virar ativa) */
export function isConfirmed(status) {
    return Boolean(status && status.active && ["core", "pro", "quant"].includes(String(status.plan)));
}

export function formatDatePtBr(iso) {
    const t = Date.parse(iso || "");
    if (Number.isNaN(t)) return "";
    return new Date(t).toLocaleDateString("pt-BR", { timeZone: "America/Sao_Paulo" });
}
