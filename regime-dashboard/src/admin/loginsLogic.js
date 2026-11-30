// Lógica pura da mudança de plano na tela /admin/users: mensagens de bloqueio, corpo da requisição e link
// para o cliente em Pagamentos. Sem React nem rede, para ser testada.

export const PLAN_LABEL = { trial: "TRIAL", core: "CORE", pro: "PRO", quant: "QUANT" };
export const DEFAULT_PLAN_DAYS = 30;

// Por que o plano de um cliente não pode ser mudado aqui (código vindo do servidor em plan_change_block).
const BLOCK_MESSAGE = {
    ASAAS_ACTIVE: "Paga pela Asaas: a cobrança não muda por aqui. A troca de plano é pelo checkout.",
    ADMIN_PLAN: "Plano de administrador não é alterado por esta tela.",
    BLOCKED: "Conta bloqueada: desbloqueie antes de mudar o plano.",
};
export const blockMessage = (code) => BLOCK_MESSAGE[code] || "";

/** Id do usuário com o formulário aberto (`?plan_user=`): inteiro positivo ou 0. */
export function readPlanUser(value) {
    const n = Number.parseInt(value, 10);
    return Number.isFinite(n) && n >= 1 ? n : 0;
}

/** Dias de validade: inteiro entre 1 e 365; qualquer outra coisa volta ao padrão. */
export function clampDays(value) {
    const n = Number.parseInt(value, 10);
    if (!Number.isFinite(n)) return DEFAULT_PLAN_DAYS;
    return Math.max(1, Math.min(365, n));
}

/** Corpo do POST /users/{id}/plan. O plano precisa estar na lista que o servidor liberou. */
export function planChangeBody({ plan, days, reason }, assignable) {
    if (!assignable.includes(plan)) return null;
    return { plan, days: clampDays(days), reason: String(reason || "").trim() };
}

/** Link para o cliente na tela de Pagamentos (a busca por e-mail garante que ele apareça na lista). */
export function paymentsLinkFor(user) {
    const p = new URLSearchParams({ q: String(user.email || ""), customer: String(user.id) });
    return `/admin/payments?${p.toString()}`;
}
