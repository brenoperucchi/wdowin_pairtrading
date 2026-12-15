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

/** Itens da vitrine: primeiro os recursos marcados no plano (Cockpit, Raio-X...), depois os itens escritos à mão. Sem repetir. */
export function mergeFeatures(accessLabels, features) {
    const out = [];
    const seen = new Set();
    for (const raw of [...(Array.isArray(accessLabels) ? accessLabels : []), ...(Array.isArray(features) ? features : [])]) {
        const text = String(raw || "").trim();
        const key = text.toLowerCase();
        if (!text || seen.has(key)) continue;
        seen.add(key);
        out.push(text);
    }
    return out;
}

/** Planos na ordem da página: preço e textos do servidor (tela Planos do admin); o texto fixo só entra onde o admin não preencheu. */
export function buildPlanCards(apiPlans) {
    const byKey = Object.fromEntries((apiPlans || []).map((p) => [p.key, p]));
    const serverPicksHighlight = (apiPlans || []).some((p) => p.highlight === true);
    return PLAN_ORDER.filter((k) => byKey[k]).map((k) => {
        const api = byKey[k];
        const base = PLAN_COPY[k];
        const named = api.name && String(api.name).trim() && api.name !== k.toUpperCase();
        return {
            key: k,
            name: named ? api.name : base.name,
            tagline: api.tagline || base.tagline,
            // Servidor novo (manda `access`): lista só o que o admin marcou e escreveu; vazio fica vazio. O texto fixo só serve
            // enquanto o servidor ainda é antigo e não manda `access`.
            features: Array.isArray(api.access)
                ? mergeFeatures(api.access, api.features)
                : mergeFeatures([], Array.isArray(api.features) && api.features.length ? api.features : base.features),
            highlight: serverPicksHighlight ? api.highlight === true : Boolean(base.highlight),
            promoLabel: api.promo_label || "",
            price: formatPriceCents(api.price_cents),
            cycle: cycleLabel(api.cycle),
            available: Boolean(api.available) && Boolean(formatPriceCents(api.price_cents)),
        };
    });
}

/** O que a vaga de Fundador garante. Só o que o sistema cumpre: a Asaas mantém o valor da assinatura já criada. */
export function founderBenefit(limit = 100) {
    return `Os ${limit} primeiros assinantes mantêm o preço de hoje enquanto a assinatura estiver ativa. Quem cancela e volta depois paga o preço da tabela na época.`;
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
