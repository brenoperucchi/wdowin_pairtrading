// Lógica pura da tela /admin/payments: filtros que vivem na URL, rótulos e formatação. Sem React nem rede,
// para ser testada. O servidor é quem classifica o cliente; aqui só se apresenta.

export const TABS = ["customers", "events"];
export const STATUS_FILTERS = ["all", "paying", "overdue", "suspended", "cancelled", "trial", "trial_expired", "manual", "not_paying", "blocked", "internal"];
export const EVENT_FILTERS = ["all", "failed", "processed", "skipped"];
export const PAGE_SIZE = 50;

export const CATEGORY_LABEL = {
    paying: "Pagando",
    overdue: "Em atraso",
    suspended: "Suspenso",
    cancelled: "Cancelado",
    trial: "Em teste",
    trial_expired: "Teste vencido",
    manual: "Plano manual",
    blocked: "Bloqueado",
    internal: "Interno",
    other: "Sem assinatura",
};
export const CATEGORY_TONE = {
    paying: "ok", overdue: "warn", suspended: "neg", cancelled: "muted", trial: "info",
    trial_expired: "muted", manual: "info", blocked: "neg", internal: "muted", other: "muted",
};
export const FILTER_LABEL = { all: "Todos", not_paying: "Não pagantes", ...CATEGORY_LABEL };

const CHARGE_STATUS = {
    PENDING: ["Aguardando", "info"],
    RECEIVED: ["Pago", "ok"],
    CONFIRMED: ["Confirmado", "ok"],
    RECEIVED_IN_CASH: ["Pago", "ok"],
    OVERDUE: ["Vencida", "warn"],
    REFUNDED: ["Reembolsada", "neg"],
    REFUND_REQUESTED: ["Reembolso pedido", "neg"],
    CHARGEBACK_REQUESTED: ["Chargeback", "neg"],
    CHARGEBACK_DISPUTE: ["Chargeback", "neg"],
};
const BILLING_TYPE = { PIX: "Pix", BOLETO: "Boleto", CREDIT_CARD: "Cartão", UNDEFINED: "A definir" };

const EVENT_TONE = { failed: "neg", processed: "ok", skipped: "muted", received: "info" };
const EVENT_LABEL = { failed: "Falhou", processed: "Processado", skipped: "Sem efeito", received: "Recebido" };

export const chargeStatus = (status) => {
    const [label, tone] = CHARGE_STATUS[String(status || "").toUpperCase()] || [status || "—", "muted"];
    return { label, tone };
};
export const billingTypeLabel = (t) => BILLING_TYPE[String(t || "").toUpperCase()] || (t || "—");
export const eventStatus = (status) => ({ label: EVENT_LABEL[status] || status || "—", tone: EVENT_TONE[status] || "muted" });

/** Cobranças que ainda podem ser reenviadas ao cliente: têm link e não estão pagas nem canceladas. */
export function isResendable(charge) {
    if (!charge || !charge.invoice_url || charge.deleted) return false;
    return ["PENDING", "OVERDUE"].includes(String(charge.status || "").toUpperCase());
}

// ── Estado na URL (valor desconhecido vira o padrão: URL editada à mão nunca quebra a tela) ──
const pick = (value, allowed, fallback) => (allowed.includes(value) ? value : fallback);
export const readTab = (value) => pick(value, TABS, "customers");
export const readStatusFilter = (value) => pick(value, STATUS_FILTERS, "all");
export const readEventFilter = (value) => pick(value, EVENT_FILTERS, "all");
export function readPage(value) {
    const n = Number.parseInt(value, 10);
    return Number.isFinite(n) && n >= 1 ? n : 1;
}

/** Parâmetros da consulta de clientes à API. */
export function customersQuery({ status, q, page }) {
    const p = new URLSearchParams();
    if (status && status !== "all") p.set("category", status);
    if (q) p.set("q", q);
    p.set("limit", String(PAGE_SIZE));
    p.set("offset", String((Math.max(1, page || 1) - 1) * PAGE_SIZE));
    return p.toString();
}

/** Id de cliente da URL (`?user=`): inteiro positivo ou 0 (sem filtro). */
export function readUserId(value) {
    const n = Number.parseInt(value, 10);
    return Number.isFinite(n) && n >= 1 ? n : 0;
}

/** Parâmetros da consulta de avisos de pagamento à API. */
export function eventsQuery({ status, user }) {
    const p = new URLSearchParams();
    if (status && status !== "all") p.set("status", status);
    if (user) p.set("user_id", String(user));
    p.set("limit", "200");
    return p.toString();
}

/** Como o aviso foi ligado ao cliente, em palavras (vazio se não foi). */
export function matchLabel(matchedBy) {
    return { reference: "pela referência da cobrança", subscription: "pela assinatura" }[matchedBy] || "";
}

export function pageCount(total) {
    return Math.max(1, Math.ceil((total || 0) / PAGE_SIZE));
}

// ── Formatação ──
export function formatMoney(value) {
    const n = Number(value);
    if (!Number.isFinite(n)) return "—";
    return n.toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
}

/** Data AAAA-MM-DD ou ISO, mostrada como dd/mm/aaaa sem deslocar o dia por fuso. */
export function formatDate(value) {
    if (!value) return "—";
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(value));
    if (m) return `${m[3]}/${m[2]}/${m[1]}`;
    const d = new Date(value);
    return Number.isNaN(d.getTime()) ? "—" : d.toLocaleDateString("pt-BR");
}

export function formatDateTime(value) {
    if (!value) return "—";
    const d = new Date(value);
    return Number.isNaN(d.getTime()) ? "—" : d.toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" });
}
