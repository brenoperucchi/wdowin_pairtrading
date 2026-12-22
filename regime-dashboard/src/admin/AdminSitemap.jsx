import { sitemapGroups } from "./sitemap.js";

// /admin/sitemap: todas as telas do sistema em um lugar, inclusive as que não estão na barra do topo.
export default function AdminSitemap() {
    return (
        <main data-testid="admin-sitemap" style={{ minHeight: "100vh", background: "var(--mw-bg)", color: "var(--mw-text-1)", padding: "24px 16px" }}>
            <div style={{ maxWidth: 720, margin: "0 auto", display: "grid", gap: 20 }}>
                <h1 style={{ fontSize: 20, margin: 0 }}>Sitemap</h1>
                {sitemapGroups().map((g) => (
                    <section key={g.id} data-testid={`sitemap-${g.id}`}>
                        <h2 style={{ fontSize: 13, fontWeight: 600, color: "var(--mw-text-3)", margin: "0 0 8px", textTransform: "uppercase", letterSpacing: 0.4 }}>{g.label}</h2>
                        <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "grid", gap: 8 }}>
                            {g.items.map((i) => (
                                <li key={i.href}>
                                    <a
                                        href={i.href}
                                        style={{ display: "flex", justifyContent: "space-between", gap: 12, padding: "12px 14px", borderRadius: 8, border: "1px solid var(--mw-hairline)", background: "var(--mw-card)", color: "var(--mw-text-1)", textDecoration: "none", fontWeight: 600 }}
                                    >
                                        <span>{i.label}</span>
                                        <span style={{ fontFamily: "var(--mono)", fontWeight: 400, fontSize: 12, color: "var(--mw-text-3)" }}>
                                            {i.offNav ? "fora da barra · " : ""}{i.href}
                                        </span>
                                    </a>
                                </li>
                            ))}
                        </ul>
                    </section>
                ))}
            </div>
        </main>
    );
}
