import { useEffect, useState } from "react";
import { API_BASE } from "../apiBase";
import MagicWallsMark from "../components/MagicWallsMark";
import { appBasePath } from "../routes";

// Moldura escura das páginas públicas (Planos, Assinar). Mesmo cabeçalho, cores e fontes do portal.
// As variáveis de tema ficam fixadas em escuro dentro dela, então as páginas ficam pretas mesmo
// quando o navegador está no tema claro.

const PORTAL_DARK_VARS = {
    "--mw-chrome": "#0a0c12", "--mw-bg": "#0e1118", "--mw-card": "#131720", "--mw-raised": "#1b212e",
    "--mw-hairline": "rgba(238, 240, 245, 0.08)", "--mw-hairline-strong": "rgba(238, 240, 245, 0.14)",
    "--mw-text-1": "#eef0f5", "--mw-text-2": "#a3a9b8", "--mw-text-3": "#848da2",
    "--mw-accent": "#38bdf8", "--mw-accent-soft": "rgba(56, 189, 248, 0.12)", "--mw-accent-border": "rgba(56, 189, 248, 0.34)",
    "--mw-accent-ink": "#7dd3fc", "--mw-accent-on": "#070a10",
    "--mw-pos": "#4cc38a", "--mw-neg": "#e5484d", "--mw-flip": "#d4a259",
};

const FONT_SANS = "'IBM Plex Sans', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif";
const FONT_MONO = "'IBM Plex Mono', ui-monospace, SFMono-Regular, Consolas, monospace";

const CSS = `
.mw-ps-root { min-height: 100svh; display: flex; flex-direction: column; background: #0e1118; color: #eef0f5; font-family: ${FONT_SANS}; color-scheme: dark; }
.mw-ps-root * { box-sizing: border-box; }
.mw-ps-link { font-size: 13px; color: #a3a9b8; text-decoration: none; transition: color 140ms; }
.mw-ps-link:hover, .mw-ps-link[aria-current="page"] { color: #eef0f5; }
.mw-ps-link:focus-visible, .mw-ps-btn:focus-visible { outline: 2px solid #7dd3fc; outline-offset: 2px; }
.mw-ps-btn { display: inline-flex; align-items: center; justify-content: center; height: 32px; padding: 0 12px; border-radius: 8px; font-family: ${FONT_SANS}; font-size: 12.5px; font-weight: 500; text-decoration: none; cursor: pointer; }
.mw-ps-btn-primary { background: #38bdf8; border: 1px solid #38bdf8; color: #070a10; }
.mw-ps-btn-secondary { background: #1b212e; border: 1px solid rgba(238, 240, 245, 0.12); color: #eef0f5; }
.mw-ps-btn:hover { opacity: 0.92; }
@media (max-width: 720px) { .mw-ps-nav { display: none; } }
`;

export default function PortalShell({ active = "", children, maxWidth = 1000 }) {
    const base = appBasePath();
    const [trial, setTrial] = useState({ days: 15, accepting: true });

    useEffect(() => {
        let alive = true;
        fetch(`${API_BASE}/api/v1/public/trial-config`)
            .then((r) => (r.ok ? r.json() : null))
            .then((d) => { if (alive && d) setTrial({ days: Number(d.trial_days) || 15, accepting: d.accepting_trials !== false }); })
            .catch(() => {});
        return () => { alive = false; };
    }, []);

    const link = (key, href, label) => (
        <a key={key} href={`${base}${href}`} className="mw-ps-link" aria-current={active === key ? "page" : undefined}>{label}</a>
    );

    return (
        <div className="mw-ps-root" style={PORTAL_DARK_VARS}>
            <style>{CSS}</style>
            <header style={{ position: "sticky", top: 0, zIndex: 30, background: "#0a0c12", borderBottom: "1px solid rgba(238, 240, 245, 0.08)", padding: "0 24px" }}>
                <div style={{ maxWidth: 1200, minHeight: 56, margin: "0 auto", display: "flex", alignItems: "center", justifyContent: "space-between", gap: 16, flexWrap: "wrap", padding: "8px 0" }}>
                    <a href={`${base}/`} style={{ display: "flex", alignItems: "center", gap: 12, textDecoration: "none", color: "#eef0f5" }}>
                        <MagicWallsMark />
                        <span style={{ fontSize: 16, fontWeight: 600, lineHeight: 1, whiteSpace: "nowrap" }}>Magic Walls</span>
                        <span style={{ fontFamily: FONT_MONO, fontSize: 12, color: "#848da2" }}>WIN × WDO · B3</span>
                    </a>
                    <nav className="mw-ps-nav" aria-label="Navegação" style={{ display: "flex", gap: 20 }}>
                        {link("learn", "/learn/recent-sessions", "Conheça")}
                        {link("plans", "/plans", "Planos")}
                    </nav>
                    <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                        <a href={`${base}/?login=1`} className="mw-ps-btn mw-ps-btn-secondary" data-testid="shell-login">Entrar</a>
                        <a href={`${base}/?trial=1`} className="mw-ps-btn mw-ps-btn-primary" data-testid="shell-trial">
                            {trial.accepting ? `Testar ${trial.days} dias` : "Lista de espera"}
                        </a>
                    </div>
                </div>
            </header>
            <main style={{ flex: 1, width: "100%", maxWidth, margin: "0 auto", padding: "32px 24px 72px" }}>{children}</main>
            <footer style={{ borderTop: "1px solid rgba(238, 240, 245, 0.08)", background: "#0a0c12", padding: "20px 24px" }}>
                <div style={{ maxWidth: 1200, margin: "0 auto", fontSize: 12, lineHeight: 1.6, color: "#848da2" }}>
                    <strong style={{ color: "#a3a9b8", fontWeight: 500 }}>Aviso legal (Resolução CVM nº 20/2021):</strong> a Magic Walls é uma ferramenta de software voltada à análise quantitativa e educacional de dados de mercado. Os níveis, métricas históricas e sinalizações exibidas não constituem recomendação de compra ou venda de ativos mobiliários. Operações em mercados futuros envolvem risco elevado de perda financeira; resultados passados ou simulados não garantem retornos futuros.
                </div>
            </footer>
        </div>
    );
}
