import { useState, useEffect, useCallback } from "react";

const COLLAPSE_KEY = "mw_bova_ctx_collapsed_v1";

function fmtBrl(val, digits = 2) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
    return Number(val).toLocaleString("pt-BR", {
        minimumFractionDigits: digits,
        maximumFractionDigits: digits,
    });
}

function fmtPts(val) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
    return Math.round(Number(val)).toLocaleString("pt-BR");
}

function fmtDateBr(iso) {
    if (!iso || typeof iso !== "string" || !iso.includes("-")) return iso || "—";
    const [, m, d] = iso.split("-");
    return `${d}/${m}`;
}

const RANGE_META = {
    ALTA: { color: "#4cc38a", bg: "#10231b", border: "rgba(76, 195, 138, 0.35)" },
    NORMAL: { color: "#38bdf8", bg: "rgba(56, 189, 248, 0.12)", border: "rgba(56, 189, 248, 0.34)" },
    COMPRIMIDA: { color: "#d4a259", bg: "#211d17", border: "rgba(212, 162, 89, 0.35)" },
};

function plainRangeTargetsText(regime) {
    if (regime === "ALTA") return "Alvos mais longos (até W2/W3)";
    if (regime === "COMPRIMIDA") return "Alvos mais curtos (MidWall)";
    return "Alvos padrão";
}

export default function BovaOptionsContextBar({ apiBase = "", authFetch, winPrice = 0, onOpenRadar, simpleMode = true }) {
    const fetcher = authFetch || fetch;
    const [ctx, setCtx] = useState(null);
    const [showTechDetails, setShowTechDetails] = useState(false);
    const [collapsed, setCollapsed] = useState(() => {
        try {
            return localStorage.getItem(COLLAPSE_KEY) === "1";
        } catch {
            return false;
        }
    });

    const toggleCollapsed = () => {
        setCollapsed((prev) => {
            const next = !prev;
            try {
                localStorage.setItem(COLLAPSE_KEY, next ? "1" : "0");
            } catch {
                // ignore storage errors
            }
            return next;
        });
    };

    const loadContext = useCallback(async () => {
        try {
            const res = await fetcher(`${apiBase}/api/options-strategy-radar/win-context`);
            if (!res.ok) return;
            const json = await res.json();
            if (json && json.ok) {
                setCtx(json);
            }
        } catch {
            // non-fatal background telemetry
        }
    }, [apiBase, fetcher]);

    useEffect(() => {
        let active = true;
        const run = async () => {
            if (!active) return;
            await loadContext();
        };
        run();
        const timer = setInterval(run, 300000);
        return () => {
            active = false;
            clearInterval(timer);
        };
    }, [loadContext]);

    if (!ctx) return null;

    const rMeta = RANGE_META[ctx.range_regime] || RANGE_META.NORMAL;
    const isVrpNeg = ctx.vrp_regime === "NEGATIVO";
    const impPct = Number(ctx.implied_daily_range_pct || 0);
    const baseWin = Number(winPrice) > 0 ? Number(winPrice) : Number(ctx.bova_spot || 0) * 1000;
    const impliedWinPts = baseWin > 0 && impPct > 0 ? Math.round(baseWin * (impPct / 100)) : 0;
    const simpleTargetsTxt = plainRangeTargetsText(ctx.range_regime);
    const showDetailsRow = simpleMode ? showTechDetails : !collapsed;

    return (
        <section
            className="mw-card"
            aria-label="Contexto de Opções BOVA11 para o WIN"
            style={{
                padding: simpleMode ? "7px 14px" : (collapsed ? "7px 14px" : "9px 14px"),
                borderLeft: `2px solid ${rMeta.color}`,
                display: "flex",
                flexDirection: "column",
                gap: showDetailsRow ? 8 : 0,
            }}
        >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
                <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke={rMeta.color} strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                        <path d="M12 20V10" />
                        <path d="M18 20V4" />
                        <path d="M6 20v-4" />
                    </svg>
                    <span style={{ fontSize: 12, fontWeight: 600, color: "var(--mw-text-1)" }}>
                        {simpleMode ? "Opções BOVA11 · WIN" : "Contexto Opções BOVA11 · WIN"}
                    </span>

                    {simpleMode ? (
                        <>
                            <span
                                className="mw-mono"
                                style={{
                                    fontSize: 11,
                                    fontWeight: 600,
                                    color: rMeta.color,
                                    background: rMeta.bg,
                                    border: `1px solid ${rMeta.border}`,
                                    padding: "2px 8px",
                                    borderRadius: 4,
                                }}
                            >
                                {ctx.range_label} · ±{impliedWinPts > 0 ? `${fmtPts(impliedWinPts)} pts` : "—"} (±{fmtBrl(impPct, 2)}%)
                            </span>
                            <span style={{ fontSize: 11.5, color: "var(--mw-text-2)" }}>
                                {simpleTargetsTxt}
                            </span>
                            {ctx.skew_alert && (
                                <span
                                    style={{
                                        fontSize: 10.5,
                                        fontWeight: 500,
                                        color: "#d4a259",
                                        background: "#211d17",
                                        border: "1px solid rgba(212, 162, 89, 0.35)",
                                        padding: "1px 6px",
                                        borderRadius: 4,
                                    }}
                                >
                                    Movimento serrado
                                </span>
                            )}
                        </>
                    ) : (
                        <>
                            <span className="mw-mono" style={{ fontSize: 11, color: "var(--mw-text-3)" }}>
                                Venc. {fmtDateBr(ctx.expiry)} ({ctx.bdays} du)
                            </span>
                            <span
                                className="mw-mono"
                                style={{
                                    fontSize: 10.5,
                                    fontWeight: 500,
                                    color: "var(--mw-accent-ink)",
                                    background: "var(--mw-chrome)",
                                    border: "1px solid var(--mw-hairline)",
                                    padding: "1px 6px",
                                    borderRadius: 4,
                                }}
                            >
                                Apoio visual · KEEP_BASE
                            </span>
                            {collapsed && (
                                <span className="mw-mono" style={{ fontSize: 11.5, color: rMeta.color, fontWeight: 500 }}>
                                    ±{fmtBrl(impPct, 2)}% ({impliedWinPts > 0 ? `${fmtPts(impliedWinPts)} pts` : "—"}) · {ctx.range_label}
                                </span>
                            )}
                        </>
                    )}
                </div>

                <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                    {typeof onOpenRadar === "function" && (
                        <button type="button" className="mw-btn mw-btn-secondary" style={{ height: 24, fontSize: 11, padding: "0 8px" }} onClick={onOpenRadar}>
                            Radar Opções
                        </button>
                    )}
                    {simpleMode ? (
                        <button
                            type="button"
                            className="mw-btn mw-btn-secondary"
                            style={{ height: 24, fontSize: 11, padding: "0 8px" }}
                            onClick={() => setShowTechDetails((v) => !v)}
                        >
                            {showTechDetails ? "Detalhes ▴" : "Detalhes ▾"}
                        </button>
                    ) : (
                        <button
                            type="button"
                            className="mw-btn mw-btn-secondary"
                            style={{ height: 24, fontSize: 11, padding: "0 8px" }}
                            onClick={toggleCollapsed}
                        >
                            {collapsed ? "Mostrar" : "Ocultar"}
                        </button>
                    )}
                </div>
            </div>

            {showDetailsRow && (
                <div style={{ display: "flex", alignItems: "center", flexWrap: "wrap", gap: 10, paddingTop: simpleMode ? 2 : 0 }}>
                    {simpleMode && (
                        <span className="mw-mono" style={{ fontSize: 11, color: "var(--mw-text-3)" }}>
                            Venc. {fmtDateBr(ctx.expiry)} ({ctx.bdays} du)
                        </span>
                    )}

                    {/* 1. Range Implícito WIN */}
                    <div style={{ display: "inline-flex", alignItems: "center", gap: 8, padding: "4px 9px", borderRadius: 6, background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)" }}>
                        <span style={{ fontSize: 11, color: "var(--mw-text-3)" }}>Range Implícito</span>
                        <span className="mw-mono" style={{ fontSize: 12, fontWeight: 600, color: "var(--mw-text-1)" }}>
                            ±{fmtBrl(impPct, 2)}% {impliedWinPts > 0 ? `(~${fmtPts(impliedWinPts)} pts)` : ""}
                        </span>
                        <span
                            style={{
                                fontSize: 10.5,
                                fontWeight: 500,
                                color: rMeta.color,
                                background: rMeta.bg,
                                border: `1px solid ${rMeta.border}`,
                                padding: "1px 6px",
                                borderRadius: 4,
                            }}
                        >
                            {ctx.range_label}
                        </span>
                    </div>

                    {/* 2. VRP */}
                    <div style={{ display: "inline-flex", alignItems: "center", gap: 8, padding: "4px 9px", borderRadius: 6, background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)" }}>
                        <span style={{ fontSize: 11, color: "var(--mw-text-3)" }}>VRP</span>
                        <span className="mw-mono" style={{ fontSize: 12, fontWeight: 600, color: isVrpNeg ? "#4cc38a" : "var(--mw-text-1)" }}>
                            {ctx.vrp >= 0 ? "+" : ""}{fmtBrl(ctx.vrp, 1)}
                        </span>
                        <span className="mw-mono" style={{ fontSize: 10.5, color: "var(--mw-text-3)" }}>
                            IV {fmtBrl(ctx.iv_atm, 1)}% / RV {fmtBrl(ctx.rv20, 1)}% (IVR {Math.round(ctx.iv_rank60 ?? 50)}%)
                        </span>
                        <span
                            style={{
                                fontSize: 10.5,
                                fontWeight: 500,
                                color: isVrpNeg ? "#4cc38a" : "var(--mw-text-2)",
                                background: isVrpNeg ? "#10231b" : "var(--mw-card)",
                                border: `1px solid ${isVrpNeg ? "rgba(76, 195, 138, 0.35)" : "var(--mw-hairline)"}`,
                                padding: "1px 6px",
                                borderRadius: 4,
                            }}
                        >
                            {ctx.vrp_label}
                        </span>
                    </div>

                    {/* 3. Skew 5% */}
                    <div style={{ display: "inline-flex", alignItems: "center", gap: 8, padding: "4px 9px", borderRadius: 6, background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)" }}>
                        <span style={{ fontSize: 11, color: "var(--mw-text-3)" }}>Skew 5%</span>
                        <span className="mw-mono" style={{ fontSize: 12, fontWeight: 600, color: ctx.skew_alert ? "#d4a259" : "var(--mw-text-1)" }}>
                            {ctx.skew_pct60 !== null && ctx.skew_pct60 !== undefined ? `P${Math.round(ctx.skew_pct60)}%` : "—"}
                        </span>
                        {ctx.skew_5pct !== null && ctx.skew_5pct !== undefined && (
                            <span className="mw-mono" style={{ fontSize: 10.5, color: "var(--mw-text-3)" }}>
                                ({ctx.skew_5pct >= 0 ? "+" : ""}{fmtBrl(ctx.skew_5pct, 1)} pts)
                            </span>
                        )}
                        {ctx.skew_alert && (
                            <span
                                style={{
                                    fontSize: 10.5,
                                    fontWeight: 500,
                                    color: "#d4a259",
                                    background: "#211d17",
                                    border: "1px solid rgba(212, 162, 89, 0.35)",
                                    padding: "1px 6px",
                                    borderRadius: 4,
                                }}
                            >
                                Skew &gt;= P75 (serrado)
                            </span>
                        )}
                    </div>

                    {/* 4. Leitura de alvos */}
                    <div style={{ fontSize: 11.5, color: "var(--mw-text-2)", flex: "1 1 260px" }}>
                        <strong style={{ fontWeight: 500, color: "var(--mw-text-1)" }}>Alvos:</strong> {ctx.range_note}
                        {ctx.skew_alert && ctx.skew_note ? ` · ${ctx.skew_note}` : ""}
                    </div>
                </div>
            )}
        </section>
    );
}
