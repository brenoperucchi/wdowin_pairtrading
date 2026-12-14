// Área "Conheça": cada tópico do portal tem página própria e entra na sidebar. As seções vêm do portal (SaasWelcomePortal);
// aqui ficam só os nomes, os caminhos e o texto de apresentação. Rotas em inglês, texto em português.

export const LEARN_TOPICS = [
    {
        key: "gex-regimes",
        routeKey: "learnGexRegimes",
        label: "Regimes GEX",
        summary: "Como o gamma dos dealers muda o comportamento do preço e onde ficam as Walls de defesa e de aceleração.",
    },
    {
        key: "recent-sessions",
        routeKey: "learnRecentSessions",
        label: "30 pregões",
        summary: "O resumo acumulado dos últimos 30 pregões, com os resultados simulados dos sinais.",
    },
    {
        key: "real-days",
        routeKey: "learnRealDays",
        label: "Dias reais",
        summary: "Prints de pregões reais, mostrando os níveis do dia, o fluxo e as divergências lado a lado.",
    },
    {
        key: "how-it-works",
        routeKey: "learnHowItWorks",
        label: "Como funciona",
        summary: "A arquitetura em três camadas: de onde vêm os dados e como viram os níveis que você vê no gráfico.",
    },
    {
        key: "whats-included",
        routeKey: "learnWhatsIncluded",
        label: "O que inclui",
        summary: "O que cada assinatura libera dentro do terminal.",
    },
    {
        key: "faq",
        routeKey: "learnFaq",
        label: "Perguntas frequentes",
        summary: "Respostas curtas sobre dados, horários, teste grátis, cancelamento e limites do produto.",
    },
];

export const LEARN_INDEX_ROUTE_KEY = "learn";
export const LEARN_DEFAULT_TOPIC = "recent-sessions";
export const LEARN_DEFAULT_ROUTE_KEY = "learnRecentSessions";

export function topicByRouteKey(routeKey) {
    return LEARN_TOPICS.find((t) => t.routeKey === routeKey) || null;
}

/** Estado da página Conheça a partir da rota: a chave do tópico ou "" (não é uma página Conheça). /learn não tem visão geral: abre direto os 30 pregões. */
export function learnView(routeKey) {
    if (routeKey === LEARN_INDEX_ROUTE_KEY) return LEARN_DEFAULT_TOPIC;
    return topicByRouteKey(routeKey)?.key || "";
}

export const LEARN_INTRO =
    "O Magic Walls é um indicador de apoio ao trader: mapeia, a cada pregão, as zonas de defesa e de aceleração do índice futuro e do dólar futuro, e mostra o fluxo e as divergências junto delas. Escolha um tópico para entender cada parte.";
