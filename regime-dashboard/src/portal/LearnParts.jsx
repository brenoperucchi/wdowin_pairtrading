import { appBasePath, hrefForRoute } from "../routes";
import { LEARN_DEFAULT_ROUTE_KEY, LEARN_TOPICS } from "./learnTopics";

// Peças da área "Conheça" no estilo do portal (fundo escuro, IBM Plex, azul #38bdf8).

const card = { background: "#131720", border: "1px solid rgba(238, 240, 245, 0.1)", borderRadius: 12, padding: 20 };

const topicHref = (t) => hrefForRoute(t.routeKey);

/** Sidebar com um link por tópico. Em telas estreitas vira uma faixa rolável no topo (ver CSS do portal). */
export function LearnSidebar({ view }) {
    return (
        <nav className="mw-learn-side" aria-label="Tópicos" data-testid="learn-sidebar">
            {LEARN_TOPICS.map((t) => (
                <a key={t.key} href={topicHref(t)} className="mw-learn-side-link" data-testid={`learn-link-${t.key}`} aria-current={view === t.key ? "page" : undefined}>
                    {t.label}
                </a>
            ))}
            <a href={`${appBasePath()}/plans`} className="mw-learn-side-link mw-learn-side-cta">Ver os planos</a>
        </nav>
    );
}

/** Faixa da home: entrada para as páginas de Conheça, no lugar das seções que saíram da página principal. */
export function LearnCards() {
    return (
        <section id="conheca" data-testid="learn-cards" style={{ display: "grid", gap: 16 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: 12, flexWrap: "wrap" }}>
                <h2 style={{ margin: 0, fontSize: 22, fontWeight: 500, color: "#eef0f5" }}>Conheça o Magic Walls</h2>
                <a href={hrefForRoute(LEARN_DEFAULT_ROUTE_KEY)} style={{ fontSize: 13, color: "#7dd3fc", textDecoration: "none" }} data-testid="learn-see-more">Ver mais →</a>
            </div>
            <div style={{ display: "grid", gap: 12, gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))" }}>
                {LEARN_TOPICS.map((t) => (
                    <a key={t.key} href={topicHref(t)} data-testid={`home-learn-${t.key}`} style={{ ...card, padding: 16, textDecoration: "none", display: "grid", gap: 4, alignContent: "start" }}>
                        <span style={{ fontSize: 14.5, color: "#eef0f5", fontWeight: 500 }}>{t.label}</span>
                        <span style={{ fontSize: 12.5, lineHeight: 1.5, color: "#a3a9b8" }}>{t.summary}</span>
                    </a>
                ))}
            </div>
        </section>
    );
}
