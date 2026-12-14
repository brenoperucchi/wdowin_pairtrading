// Abas do terminal e o valor delas na URL (?tab=). Fonte única: o App monta os botões daqui, então uma aba nova
// sem entrada na URL não existe mais (o Radar Opções já ficou sem clique por isso: faltava no mapa).
export const WORKSPACE_TABS = [
    { id: "COCKPIT", label: "Cockpit", url: "cockpit", feature: "cockpit" },
    { id: "RAIO_X", label: "Raio-X", url: "xray", feature: "xray" },
    { id: "STAT_ARB", label: "Stat-Arb", url: "stat-arb", feature: "stat_arb" },
    { id: "OPTIONS_RADAR", label: "Radar Opções", url: "radar-opcoes", feature: "radar" },
];

export const WORKSPACE_TAB_FROM_URL = Object.fromEntries(WORKSPACE_TABS.map((t) => [t.url, t.id]));
export const WORKSPACE_TAB_TO_URL = Object.fromEntries(WORKSPACE_TABS.map((t) => [t.id, t.url]));
