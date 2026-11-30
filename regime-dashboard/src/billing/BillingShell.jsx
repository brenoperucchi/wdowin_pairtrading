import MagicWallsMark from "../components/MagicWallsMark";

const FONT_SANS = "'IBM Plex Sans', 'Inter', -apple-system, BlinkMacSystemFont, sans-serif";

/** Moldura comum das telas de assinatura (usa as variáveis do tema, então vale no claro e no escuro). */
export default function BillingShell({ testId, title, children, wide = false }) {
    return (
        <main
            data-testid={testId}
            style={{
                minHeight: "100svh",
                background: "var(--mw-bg)",
                color: "var(--mw-text-1)",
                fontFamily: FONT_SANS,
                display: "flex",
                justifyContent: "center",
                padding: "40px 16px",
            }}
        >
            <div style={{ width: "100%", maxWidth: wide ? 880 : 520, display: "flex", flexDirection: "column", gap: 20 }}>
                <header style={{ display: "flex", alignItems: "center", gap: 10 }}>
                    <MagicWallsMark size={18} variant="small" />
                    <h1 style={{ margin: 0, fontSize: 22, fontWeight: 500, letterSpacing: "-0.015em" }}>{title}</h1>
                </header>
                {children}
            </div>
        </main>
    );
}

export function Notice({ tone = "info", children, testId }) {
    const palette = {
        info: ["var(--mw-accent-soft)", "var(--mw-accent-border)", "var(--mw-accent-ink)"],
        error: ["var(--mw-neg-bg)", "var(--mw-neg)", "var(--mw-neg)"],
        ok: ["var(--mw-pos-bg)", "var(--mw-pos)", "var(--mw-pos)"],
    }[tone];
    return (
        <div
            role={tone === "error" ? "alert" : "status"}
            data-testid={testId}
            style={{ background: palette[0], border: `1px solid ${palette[1]}`, color: palette[2], borderRadius: 8, padding: "10px 14px", fontSize: 14, lineHeight: 1.45 }}
        >
            {children}
        </div>
    );
}
