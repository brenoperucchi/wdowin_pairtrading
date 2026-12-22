// Índice de todas as telas para o admin (/admin/sitemap). Função pura: a lista sai dos mesmos registros que montam
// a barra do topo (WORKSPACE_TABS) e o sidebar (ADMIN_SECTIONS), então uma tela nova aparece aqui sozinha.
// Raio-X e Stat-Arb saíram da barra do topo (issue #8, 22/12/2026) e ficam acessíveis por aqui (offNav).
import { hrefForRoute } from "../routes.js";
import { WORKSPACE_TABS } from "../utils/workspaceTabs.js";
import { ADMIN_SECTIONS, hrefForPage } from "./adminPages.js";

const OFF_NAV_TABS = new Set(["RAIO_X", "STAT_ARB"]);

export function sitemapGroups() {
    const charts = [
        { label: "Magic Walls", href: hrefForRoute("charts"), offNav: false },
        ...WORKSPACE_TABS.filter((t) => t.id !== "COCKPIT").map((t) => ({
            label: t.label,
            href: hrefForRoute("charts", { tab: t.url }),
            offNav: OFF_NAV_TABS.has(t.id),
        })),
    ];
    const admin = ADMIN_SECTIONS.filter((p) => p.key !== "sitemap").map((p) => ({
        label: p.group ? `${p.group} > ${p.label}` : p.label,
        href: hrefForPage(p),
        offNav: false,
    }));
    return [
        { id: "charts", label: "Gráficos", items: charts },
        { id: "admin", label: "Administração", items: admin },
    ];
}
