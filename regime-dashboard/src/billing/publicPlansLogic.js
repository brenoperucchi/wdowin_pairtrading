// Página pública de planos (/plans): formatação e estado da Lista de Fundadores. Sem React, para testar.

export const PLAN_ORDER = ["core", "pro", "quant"];

// O que cada plano libera hoje. Fica aqui, num lugar só, para a página e os testes concordarem.
export const PLAN_COPY = {
    core: {
        name: "Core",
        tagline: "O gráfico do dia, com os níveis que o mercado respeita.",
        features: [
            "Walls de WIN e WDO no gráfico do dia",
            "Canal Gauss e Fluxo",
            "Radar de opções",
        ],
    },
    pro: {
        name: "Pro",
        tagline: "O terminal completo, com histórico e estratégias simuladas.",
        highlight: true,
        features: [
            "Tudo do Core",
            "Cockpit, Raio-X e Stat-Arb",
            "Histórico dos dias e dos sinais",
        ],
    },
    quant: {
        name: "Quant",
        tagline: "Para quem quer levar os sinais ao MT5.",
        features: [
            "Tudo do Pro",
            "Licença do EA para MT5, vinculada a uma conta",
        ],
    },
};

export const DISCLAIMER =
    "O Magic Walls é um indicador de apoio ao trader. Os sinais e resultados simulados mostrados são hipotéticos, não são recomendação de investimento nem promessa de ganho.";

/** "R$ 99,99" a partir de centavos; "" quando o plano não tem preço. */
export function formatPriceCents(cents) {
    if (!Number.isFinite(cents) || cents <= 0) return "";
    const reais = Math.floor(cents / 100);
    const cc = String(cents % 100).padStart(2, "0");
    return `R$ ${String(reais).replace(/\B(?=(\d{3})+(?!\d))/g, ".")},${cc}`;
}

export function cycleLabel(cycle) {
    return cycle === "YEARLY" ? "/ano" : "/mês";
}

/** Planos na ordem da página, juntando o preço do servidor ao texto fixo. Plano desconhecido é ignorado. */
export function buildPlanCards(apiPlans) {
    const byKey = Object.fromEntries((apiPlans || []).map((p) => [p.key, p]));
    return PLAN_ORDER.filter((k) => byKey[k]).map((k) => {
        const api = byKey[k];
        return {
            key: k,
            ...PLAN_COPY[k],
            price: formatPriceCents(api.price_cents),
            cycle: cycleLabel(api.cycle),
            available: Boolean(api.available) && Boolean(formatPriceCents(api.price_cents)),
        };
    });
}

/** Estado do contador da Lista de Fundadores. `unavailable`: o servidor não conseguiu contar (não mostra número). */
export function founderState(f) {
    if (!f || f.unavailable) return { show: false };
    const limit = Number(f.limit) || 100;
    const taken = Math.max(0, Math.min(limit, Number(f.taken) || 0));
    const remaining = limit - taken;
    return {
        show: true,
        limit,
        taken,
        remaining,
        open: remaining > 0,
        percent: Math.round((taken / limit) * 100),
        headline: remaining > 0 ? `${taken} de ${limit} vagas de Fundador preenchidas` : `As ${limit} vagas de Fundador foram preenchidas`,
        detail:
            remaining === 0
                ? "A Lista de Fundadores está completa."
                : remaining === 1
                  ? "Resta 1 vaga."
                  : `Restam ${remaining} vagas.`,
    };
}

/** Endereço do botão Assinar: o wizard de assinatura (conta, depois pagamento), já com o plano e a campanha. */
export function subscribeHref(key, base = "", search = "") {
    const q = new URLSearchParams({ plan: key });
    const from = new URLSearchParams(search || "");
    for (const k of ["utm_source", "utm_medium", "utm_campaign", "ref"]) if (from.get(k)) q.set(k, from.get(k).slice(0, 120));
    return `${base}/subscribe?${q.toString()}`;
}
