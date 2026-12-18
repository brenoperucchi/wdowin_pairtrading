import { ADMIN_SECTIONS, isAdminSectionPath, hrefForPage, isAdminUser } from "./adminPages";
import { getStoredAuth, isSaasAuthEnabled } from "../utils/saasAuth";
import { useOpenPostCount } from "../marketing/useOpenPostCount";
import { userCan } from "../apiBase";
import { hrefForRoute, routeKeyFromPathname } from "../routes";
import { mainNavItems, activeNavKey } from "../utils/mainNav";

// Barra de navegação principal do topo: Magic Walls, Radar Opções, Raio-X, Stat-Arb e, no fim, Administração
// (admin) ou Assinatura (demais). Cada item de gráfico só aparece se o plano libera. As seções da administração
// ficam no sidebar (AdminLayout). O destaque vem da URL: caminho + ?tab=.
export default function AdminNav({ restricted = false }) {
    const saas = isSaasAuthEnabled();
    const user = getStoredAuth()?.user;
    const isAdmin = saas && isAdminUser(user);
    const openPosts = useOpenPostCount(isAdmin);
    if (!saas) return null;
    const routeKey = routeKeyFromPathname(window.location.pathname);
    const activeKey = activeNavKey({
        onAdminPath: isAdminSectionPath(window.location.pathname),
        onSubscriptionPath: routeKey.startsWith("subscription"),
        onChartsPath: routeKey === "charts" || routeKey === "manual",
        tabParam: new URLSearchParams(window.location.search).get("tab") || "",
    });
    const hrefFor = (i) => {
        if (i.kind === "admin") return hrefForPage(ADMIN_SECTIONS[0]);
        if (i.kind === "subscription") return hrefForRoute("subscription");
        return hrefForRoute("charts", { tab: i.tab });
    };
    const items = mainNavItems({ isAdmin, restricted, canUse: userCan }).map((i) => ({ ...i, href: hrefFor(i), active: i.key === activeKey }));
    if (!items.length) return null;
    return (
        <nav aria-label="Navegação principal" data-testid="admin-nav" style={{ display: "flex", gap: 2, padding: 2, borderRadius: 8, background: "var(--mw-card)", border: "1px solid var(--mw-hairline)", maxWidth: "100%", overflowX: "auto", scrollbarWidth: "none" }}>
            {items.map((p) => (
                <a
                    key={p.key}
                    href={p.href}
                    data-testid={`admin-nav-${p.key}`}
                    aria-current={p.active ? "page" : undefined}
                    style={{
                        padding: "2px 12px", borderRadius: 6, fontSize: 12, fontWeight: 600, textDecoration: "none", whiteSpace: "nowrap", flex: "0 0 auto", fontFamily: "var(--sans, inherit)",
                        color: p.active ? "var(--mw-accent-on)" : "var(--mw-text-2)",
                        background: p.active ? "var(--mw-accent)" : "transparent",
                    }}
                >
                    {p.label}
                    {p.key === "admin" && openPosts > 0 && (
                        <span
                            data-testid="admin-nav-marketing-open"
                            title={`${openPosts} ${openPosts === 1 ? "publicação em aberto" : "publicações em aberto"} no Marketing: não publicada${openPosts === 1 ? "" : "s"} nem cancelada${openPosts === 1 ? "" : "s"}`}
                            aria-label={`${openPosts} ${openPosts === 1 ? "rascunho em aberto" : "rascunhos em aberto"}`}
                            style={{ marginLeft: 6, minWidth: 16, padding: "0 5px", borderRadius: 999, background: "var(--mw-flip)", color: "var(--mw-bg)", fontSize: 10, fontWeight: 800, display: "inline-block", textAlign: "center", lineHeight: "16px" }}
                        >
                            {openPosts}
                        </span>
                    )}
                </a>
            ))}
        </nav>
    );
}
