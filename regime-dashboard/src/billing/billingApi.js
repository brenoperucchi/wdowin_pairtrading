// Chamadas da área de assinatura. Sempre com a sessão do usuário (authFetch); erros viram { ok:false, code, detail }.
import { API_BASE } from "../apiBase";
import { authFetch } from "../utils/saasAuth";

async function call(path, options) {
    try {
        const res = await authFetch(`${API_BASE}${path}`, options);
        const json = await res.json().catch(() => ({}));
        if (!res.ok || json?.ok === false) {
            return { ok: false, status: res.status, code: json?.code || "ERROR", detail: json?.detail || "" };
        }
        return { ok: true, ...json };
    } catch {
        return { ok: false, status: 0, code: "NETWORK_ERROR", detail: "Erro de conexão com o servidor. Tente novamente." };
    }
}

export const fetchPlans = () => call("/api/v1/billing/plans");
export const fetchBillingStatus = () => call("/api/v1/billing/status");
export const fetchSubscription = () => call("/api/v1/billing/subscription");
export const cancelRenewal = () => call("/api/v1/billing/cancel", { method: "POST" });
export const startCheckout = (body) =>
    call("/api/v1/billing/checkout", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
    });
