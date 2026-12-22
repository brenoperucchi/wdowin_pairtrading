// Barra de navegação principal (topo). Função pura: a regra de quem vê o quê fica testável.
// Itens de gráfico: Magic Walls (tela principal) e Radar Opções, cada um só se o plano libera.
// Raio-X e Stat-Arb saíram da barra (issue #8, 22/12/2026): continuam em ?tab=xray e ?tab=stat-arb, listados em /admin/sitemap.
// Último item: Administração para o admin; para os demais, Assinatura (some se a sessão está restrita).
import { WORKSPACE_TABS } from "./workspaceTabs.js";

const CHART_ITEMS = [
    { key: "charts", label: "Magic Walls", tab: "" },
    ...["OPTIONS_RADAR"].map((id) => {
        const t = WORKSPACE_TABS.find((w) => w.id === id);
        return { key: t.url, label: t.label, tab: t.url, feature: t.feature };
    }),
];

/**
 * @param {{isAdmin:boolean, restricted:boolean, canUse:(feature:string)=>boolean}} c
 * @returns {{key:string,label:string,tab?:string,kind:"chart"|"admin"|"subscription"}[]}
 */
export function mainNavItems({ isAdmin, restricted, canUse }) {
    const items = CHART_ITEMS
        .filter((i) => !i.feature || canUse(i.feature))
        .map((i) => ({ ...i, kind: "chart" }));
    if (isAdmin) items.push({ key: "admin", label: "Administração", kind: "admin" });
    else if (!restricted) items.push({ key: "subscription", label: "Assinatura", kind: "subscription" });
    return items;
}

/** Item ativo: a rota dita (admin, assinatura) e, nos gráficos, o ?tab= da URL. */
export function activeNavKey({ onAdminPath, onSubscriptionPath, onChartsPath, tabParam }) {
    if (onAdminPath) return "admin";
    if (onSubscriptionPath) return "subscription";
    if (!onChartsPath) return "";
    const known = CHART_ITEMS.find((i) => i.tab && i.tab === tabParam);
    return known ? known.key : "charts";
}
