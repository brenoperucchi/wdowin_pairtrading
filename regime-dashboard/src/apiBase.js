import { getStoredAuth, isSaasAuthEnabled } from "./utils/saasAuth";
import { routeKeyFromPathname } from "./routes";
import { canUseFeature, terminalMode } from "./utils/terminalMode";

// Endereço do backend (server.py). Local: http://localhost:8080 (padrão).
// Versão pública (link do túnel): build com VITE_API_BASE="" → caminhos relativos (/api/... ou /magicwall/api/...),
// servidos pelo intermediário somente-leitura (scripts/painel_publico.py).
function resolveApiBase() {
    if (typeof window !== "undefined") {
        const params = new URLSearchParams(window.location.search || "");
        const apiOverride = (params.get("api") || "").trim().replace(/\/+$/, "");
        if (apiOverride && (apiOverride.startsWith("http://") || apiOverride.startsWith("https://") || apiOverride.startsWith("/"))) {
            return apiOverride;
        }
    }
    if (import.meta.env.VITE_API_BASE === undefined) return "http://localhost:8080";
    const envBase = String(import.meta.env.VITE_API_BASE || "").replace(/\/+$/, "");
    if (!envBase && typeof window !== "undefined") {
        const p = window.location.pathname || "/";
        if (p === "/magicwall" || p.startsWith("/magicwall/")) {
            return "/magicwall";
        }
    }
    return envBase;
}

export const API_BASE = resolveApiBase();

// Dados do painel (etapa1, datas e motor). Em produção é a mesma API; em teste local, VITE_COMPASS_BASE
// aponta para o servidor de dados congelados (porta 8096) quando a API local não tem pregões.
export const COMPASS_BASE = import.meta.env.VITE_COMPASS_BASE ?? API_BASE;

// Versão pública do painel 5176: força o modo Walls & Fluxo (no local ele é detectado pela porta 5176).
export const FORCE_WALLS_FLOW = import.meta.env.VITE_FORCE_WALLS_FLOW === "1";

// Versão focada em operação manual (porta 5178, caminho /manual ou VITE_MANUAL_ONLY=1):
// exibe apenas o gráfico diário WIN/WDO com Walls, Canal Gauss e Fluxo, sem marcações de trades ou históricos.
export const MANUAL_ONLY = import.meta.env.VITE_MANUAL_ONLY === "1";

function currentMode() {
    const w = typeof window !== "undefined" ? window : null;
    return terminalMode({
        manualOnly: MANUAL_ONLY,
        forceWallsFlow: FORCE_WALLS_FLOW,
        saas: isSaasAuthEnabled(),
        user: getStoredAuth()?.user || null,
        route: w ? routeKeyFromPathname(w.location.pathname) : "",
        port: w ? String(w.location.port || "") : "",
    });
}

/** Recurso liberado para este login (cockpit, xray, stat_arb, radar, matador)? O servidor manda user.access. */
export function userCan(feature) {
    return canUseFeature({ saas: isSaasAuthEnabled(), user: getStoredAuth()?.user || null }, feature);
}

/** Tem ao menos um recurso do terminal (Cockpit, Raio-X ou Stat-Arb) liberado. */
export function isFullTerminalUser() {
    return currentMode().fullUser;
}

/** FORCE_WALLS_FLOW vale para todos, menos para quem tem o terminal completo. */
export function forceWallsFlowActive() {
    return FORCE_WALLS_FLOW && !isFullTerminalUser();
}

export function isManualChartMode() {
    return currentMode().manual;
}

export function isWallsFlowMode() {
    return currentMode().wallsFlow;
}
