import React, { useState, memo } from "react";

function fmtPx(val, dec = 0) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
    const num = Number(val);
    return num.toLocaleString("pt-BR", {
        minimumFractionDigits: dec,
        maximumFractionDigits: dec,
    });
}

function fmtSigned(val, dec = 0) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
    const num = Number(val);
    const absStr = Math.abs(num).toLocaleString("pt-BR", {
        minimumFractionDigits: dec,
        maximumFractionDigits: dec,
    });
    return `${num >= 0 ? "+" : "−"}${absStr}`;
}

function verdictPalette(action, bias) {
    const a = String(action || "").toUpperCase();
    if (a.includes("COMPRA")) {
        return { bg: "rgba(76, 195, 138, 0.16)", border: "rgba(76, 195, 138, 0.55)", text: "#4cc38a", bar: "#4cc38a" };
    }
    if (a.includes("VENDA")) {
        return { bg: "rgba(229, 72, 77, 0.16)", border: "rgba(229, 72, 77, 0.55)", text: "#e5484d", bar: "#e5484d" };
    }
    if (a.includes("FORA DA JANELA")) {
        return { bg: "rgba(212, 162, 89, 0.10)", border: "rgba(212, 162, 89, 0.34)", text: "#d4a259", bar: "#64748b" };
    }
    const bCol = bias === "COMPRA" ? "#4cc38a" : (bias === "VENDA" ? "#e5484d" : "#848da2");
    return { bg: "rgba(132, 141, 162, 0.10)", border: "rgba(132, 141, 162, 0.28)", text: "#d6dbe7", bar: bCol };
}

function crossBadgeStyle(severity) {
    if (severity === "warn") {
        return { bg: "rgba(212, 162, 89, 0.16)", border: "rgba(212, 162, 89, 0.5)", text: "#d4a259" };
    }
    if (severity === "bull") {
        return { bg: "rgba(76, 195, 138, 0.14)", border: "rgba(76, 195, 138, 0.45)", text: "#4cc38a" };
    }
    if (severity === "bear") {
        return { bg: "rgba(229, 72, 77, 0.14)", border: "rgba(229, 72, 77, 0.45)", text: "#e5484d" };
    }
    if (severity === "info") {
        return { bg: "rgba(56, 189, 248, 0.12)", border: "rgba(56, 189, 248, 0.35)", text: "#38bdf8" };
    }
    return { bg: "var(--mw-chrome)", border: "var(--mw-hairline)", text: "var(--mw-text-2)" };
}

function wallTagStyle(tier) {
    if (tier >= 3) return { border: "rgba(238, 240, 245, 0.5)", color: "#ffffff", weight: 700 };
    if (tier >= 2) return { border: "rgba(212, 162, 89, 0.45)", color: "#d4a259", weight: 600 };
    return { border: "var(--mw-hairline)", color: "var(--mw-text-2)", weight: 500 };
}

function gammaBadgeStyle(regime) {
    if (regime === "POS") {
        return { bg: "rgba(56, 189, 248, 0.10)", border: "rgba(56, 189, 248, 0.34)", text: "#7dd3fc" };
    }
    if (regime === "NEG") {
        return { bg: "rgba(212, 162, 89, 0.10)", border: "rgba(212, 162, 89, 0.34)", text: "#d4a259" };
    }
    return { bg: "rgba(132, 141, 162, 0.08)", border: "var(--mw-hairline)", text: "var(--mw-text-3)" };
}

function AssetNarratorCard({ symKey, item }) {
    if (!item) return null;
    const dec = symKey === "WDO" ? 1 : 0;
    const pal = verdictPalette(item.action, item.bias);
    const resW = item.res_wall;
    const supW = item.sup_wall;
    const biasColor = item.bias === "COMPRA" ? "#4cc38a" : (item.bias === "VENDA" ? "#e5484d" : "var(--mw-text-2)");
    const met = Number(item.criteria_met ?? item.score ?? 0);
    const gamma = item.gamma_regime || {};
    const gStyle = gammaBadgeStyle(gamma.regime);

    return (
        <div
            style={{
                background: "var(--mw-chrome, #0e1118)",
                border: "1px solid var(--mw-hairline, rgba(238,240,245,0.09))",
                borderLeft: `3px solid ${pal.bar}`,
                borderRadius: 10,
                padding: "12px 14px",
                display: "flex",
                flexDirection: "column",
                gap: 10,
                minWidth: 0,
            }}
        >
            {/* Topo do Card: Ativo + Janela + Gamma + Veredito + Critérios X/4 */}
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                <div style={{ display: "flex", alignItems: "center", gap: 7, flexWrap: "wrap", minWidth: 0 }}>
                    <span
                        className="mw-mono"
                        style={{
                            fontSize: 11,
                            fontWeight: 600,
                            padding: "2px 7px",
                            borderRadius: 5,
                            background: "var(--mw-accent-soft, rgba(56,189,248,0.12))",
                            border: "1px solid var(--mw-accent-border, rgba(56,189,248,0.3))",
                            color: "var(--mw-accent-ink, #7dd3fc)",
                        }}
                    >
                        {item.contract || symKey}
                    </span>
                    {item.op_window && (
                        <span
                            className="mw-mono"
                            title={item.in_op_window === false ? "Fora da janela operacional" : "Dentro da janela operacional"}
                            style={{
                                display: "inline-flex",
                                alignItems: "center",
                                gap: 5,
                                fontSize: 10.5,
                                fontWeight: 600,
                                padding: "2px 7px",
                                borderRadius: 5,
                                background: item.in_op_window === false ? "rgba(212, 162, 89, 0.08)" : "rgba(76, 195, 138, 0.08)",
                                border: `1px solid ${item.in_op_window === false ? "rgba(212, 162, 89, 0.30)" : "rgba(76, 195, 138, 0.32)"}`,
                                color: item.in_op_window === false ? "#d4a259" : "#4cc38a",
                            }}
                        >
                            <span
                                style={{
                                    width: 5,
                                    height: 5,
                                    borderRadius: "50%",
                                    background: item.in_op_window === false ? "#d4a259" : "#4cc38a",
                                }}
                            />
                            {item.op_window}
                        </span>
                    )}
                    {gamma.label && (
                        <span
                            className="mw-mono"
                            title={gamma.detail || gamma.label}
                            style={{
                                fontSize: 10.5,
                                fontWeight: 600,
                                padding: "2px 7px",
                                borderRadius: 5,
                                background: gStyle.bg,
                                border: `1px solid ${gStyle.border}`,
                                color: gStyle.text,
                            }}
                        >
                            {gamma.label}
                        </span>
                    )}
                    <span
                        className="mw-mono"
                        style={{
                            fontSize: 12,
                            fontWeight: 700,
                            letterSpacing: "0.02em",
                            padding: "3px 9px",
                            borderRadius: 6,
                            background: pal.bg,
                            border: `1px solid ${pal.border}`,
                            color: pal.text,
                        }}
                    >
                        {item.action}
                    </span>
                    <span className="mw-mono" style={{ fontSize: 11.5, color: "var(--mw-text-3)" }}>
                        Viés <strong style={{ color: biasColor }}>{item.bias}</strong>
                    </span>
                </div>

                <div className="mw-mono" style={{ display: "flex", alignItems: "center", gap: 8 }}>
                    <span style={{ fontSize: 12.5, fontWeight: 600, color: "var(--mw-text-1)" }}>
                        {fmtPx(item.last_price, dec)}
                    </span>
                    <span
                        style={{
                            fontSize: 11,
                            fontWeight: 700,
                            padding: "2px 7px",
                            borderRadius: 5,
                            background: met >= 4 ? "rgba(76, 195, 138, 0.16)" : (met === 3 ? "rgba(56, 189, 248, 0.14)" : "rgba(255,255,255,0.04)"),
                            border: `1px solid ${met >= 4 ? "rgba(76, 195, 138, 0.45)" : (met === 3 ? "rgba(56, 189, 248, 0.35)" : "var(--mw-hairline)")}`,
                            color: met >= 4 ? "#4cc38a" : (met === 3 ? "#7dd3fc" : "var(--mw-text-2)"),
                        }}
                        title="Critérios de confluência atingidos na última barra M5 fechada (0 a 4)"
                    >
                        {met}/4
                    </span>
                </div>
            </div>

            {/* Frase objetiva + instrução de posição */}
            <div style={{ display: "flex", flexDirection: "column", gap: 3 }}>
                <div style={{ fontSize: 12.5, fontWeight: 500, color: "var(--mw-text-1)", lineHeight: 1.4 }}>
                    {item.headline}
                </div>
                {item.position_advice && (
                    <div style={{ fontSize: 11.5, color: "var(--mw-text-2)", lineHeight: 1.4 }}>
                        {item.position_advice}
                    </div>
                )}
            </div>

            {/* Ficha Operacional Direta: Entrada / Stop 1 ATR / Alvo Wall / Ref 1,5R */}
            <div
                className="mw-mono"
                style={{
                    display: "grid",
                    gridTemplateColumns: "minmax(145px, 1.4fr) repeat(3, minmax(92px, 1fr))",
                    gap: 6,
                    opacity: item.in_op_window === false ? 0.68 : 1,
                }}
            >
                <div style={{ background: "rgba(255,255,255,0.025)", border: "1px solid var(--mw-hairline)", borderRadius: 7, padding: "6px 8px", minWidth: 0 }}>
                    <div style={{ fontSize: 9.5, color: "var(--mw-text-3)", letterSpacing: "0.04em" }}>ENTRADA</div>
                    <div style={{ fontSize: 12, fontWeight: 600, color: "#38bdf8", marginTop: 2, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }} title={item.entry_label}>
                        {item.entry_label || fmtPx(item.entry_px, dec)}
                    </div>
                </div>
                <div style={{ background: "rgba(229, 72, 77, 0.06)", border: "1px solid rgba(229, 72, 77, 0.25)", borderRadius: 7, padding: "6px 8px", minWidth: 0 }}>
                    <div style={{ fontSize: 9.5, color: "var(--mw-text-3)", letterSpacing: "0.04em" }}>STOP (1 ATR)</div>
                    <div style={{ fontSize: 12, fontWeight: 600, color: "#e5484d", marginTop: 2 }}>
                        {fmtPx(item.stop_px, dec)}
                    </div>
                </div>
                <div style={{ background: "rgba(76, 195, 138, 0.08)", border: "1px solid rgba(76, 195, 138, 0.30)", borderRadius: 7, padding: "6px 8px", minWidth: 0 }}>
                    <div style={{ fontSize: 9.5, color: "var(--mw-text-3)", letterSpacing: "0.04em" }}>ALVO WALL</div>
                    <div style={{ fontSize: 12, fontWeight: 700, color: "#4cc38a", marginTop: 2 }}>
                        {fmtPx(item.target1_px, dec)}
                    </div>
                    {item.target1_label && (
                        <div style={{ fontSize: 9.5, color: "var(--mw-text-3)", marginTop: 1, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }} title={item.target1_label}>
                            {item.target1_label}
                        </div>
                    )}
                </div>
                <div style={{ background: "rgba(76, 195, 138, 0.04)", border: "1px solid rgba(76, 195, 138, 0.18)", borderRadius: 7, padding: "6px 8px", minWidth: 0 }}>
                    <div style={{ fontSize: 9.5, color: "var(--mw-text-3)", letterSpacing: "0.04em" }}>REF 1,5R</div>
                    <div style={{ fontSize: 12, fontWeight: 600, color: "#4cc38a", marginTop: 2 }}>
                        {fmtPx(item.target2_px, dec)}
                    </div>
                </div>
            </div>

            {/* Checklist dos 4 Critérios + Walls Adjacentes */}
            <div style={{ display: "flex", flexWrap: "wrap", gap: 5, alignItems: "center" }}>
                {(item.factors || []).map((f) => (
                    <span
                        key={f.key}
                        className="mw-mono"
                        title={f.detail}
                        style={{
                            fontSize: 10.5,
                            padding: "2px 7px",
                            borderRadius: 5,
                            background: f.active ? "rgba(76, 195, 138, 0.12)" : "rgba(255,255,255,0.02)",
                            border: `1px solid ${f.active ? "rgba(76, 195, 138, 0.36)" : "var(--mw-hairline)"}`,
                            color: f.active ? "#eef0f5" : "var(--mw-text-3)",
                            fontWeight: f.active ? 600 : 400,
                        }}
                    >
                        {f.active ? "● " : "○ "}
                        {f.label}
                    </span>
                ))}
                {supW && (
                    <span
                        className="mw-mono"
                        style={{
                            fontSize: 10.5,
                            padding: "2px 7px",
                            borderRadius: 5,
                            background: "rgba(76, 195, 138, 0.06)",
                            border: `1px solid ${wallTagStyle(supW.tier).border}`,
                            color: "#4cc38a",
                            fontWeight: wallTagStyle(supW.tier).weight,
                        }}
                        title={`Suporte mais próximo (${supW.type})`}
                    >
                        Sup {fmtPx(supW.price, dec)} ({supW.tier_label})
                    </span>
                )}
                {resW && (
                    <span
                        className="mw-mono"
                        style={{
                            fontSize: 10.5,
                            padding: "2px 7px",
                            borderRadius: 5,
                            background: "rgba(229, 72, 77, 0.06)",
                            border: `1px solid ${wallTagStyle(resW.tier).border}`,
                            color: "#e5484d",
                            fontWeight: wallTagStyle(resW.tier).weight,
                        }}
                        title={`Resistência mais próxima (${resW.type})`}
                    >
                        Res {fmtPx(resW.price, dec)} ({resW.tier_label})
                    </span>
                )}
            </div>
        </div>
    );
}

function ConfluenceNarratorPanel({ data, selectedAsset = "DUAL" }) {
    const [collapsed, setCollapsed] = useState(() => {
        try { return window.localStorage.getItem("mw_narrator_collapsed") === "1"; } catch { return false; }
    });
    const [showTimeline, setShowTimeline] = useState(false);
    const [showAllEvents, setShowAllEvents] = useState(false);

    if (!data || !data.ok) return null;

    const assets = data.assets || {};
    const cross = data.cross_asset || {};
    const policy = data.policy || {};
    const dayStats = data.day_stats || null;
    const timeline = Array.isArray(data.timeline) ? data.timeline : [];
    const actionableTimeline = timeline.filter((ev) => ev.actionable === true);
    const visibleTimeline = showAllEvents ? timeline : actionableTimeline;
    const crossStyle = crossBadgeStyle(cross.severity);

    const visibleKeys = selectedAsset === "WIN"
        ? (assets.WIN ? ["WIN"] : [])
        : selectedAsset === "WDO"
            ? (assets.WDO ? ["WDO"] : [])
            : ["WIN", "WDO"].filter((k) => Boolean(assets[k]));

    if (visibleKeys.length === 0) return null;

    const toggleCollapse = () => {
        setCollapsed((v) => {
            try { window.localStorage.setItem("mw_narrator_collapsed", v ? "0" : "1"); } catch { /* ignore */ }
            return !v;
        });
    };

    return (
        <section
            className="mw-card"
            style={{
                padding: "12px 14px",
                display: "flex",
                flexDirection: "column",
                gap: collapsed ? 0 : 12,
                marginBottom: 14,
            }}
        >
            {/* Barra de Cabeçalho do Painel */}
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
                <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap", minWidth: 0 }}>
                    <span style={{ fontSize: 13, fontWeight: 600, color: "var(--mw-text-1)" }}>
                        Confluência ao Vivo · WIN × WDO
                    </span>
                    <span
                        className="mw-mono"
                        title="100% causal · Fluxo 80% Wyckoff + 20% Delta · Gatilho (Wall >=1 ou Divergência) + Par Wall >=2 (30m) + Absorção Delta + VWAP >=0,8 ATR · Saída na próxima Wall/MidWall"
                        style={{
                            fontSize: 10.5,
                            fontWeight: 700,
                            padding: "2px 8px",
                            borderRadius: 6,
                            background: "rgba(76, 195, 138, 0.14)",
                            border: "1px solid rgba(76, 195, 138, 0.42)",
                            color: "#4cc38a",
                        }}
                    >
                        Fluxo 80/20 · Saída Wall/MidWall · M5 Fechado
                    </span>
                    {data.updated_bar && (
                        <span className="mw-mono" style={{ fontSize: 11, color: "var(--mw-text-3)" }}>
                            Barra fechada {data.updated_bar}
                        </span>
                    )}
                    {cross.short_label && (
                        <span
                            className="mw-mono"
                            title={cross.detail || cross.title}
                            style={{
                                fontSize: 11,
                                fontWeight: 600,
                                padding: "2px 8px",
                                borderRadius: 6,
                                background: crossStyle.bg,
                                border: `1px solid ${crossStyle.border}`,
                                color: crossStyle.text,
                            }}
                        >
                            {cross.short_label}
                        </span>
                    )}
                </div>

                <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                    {!collapsed && (
                        <button
                            type="button"
                            className="mw-btn"
                            data-active={showTimeline ? "true" : "false"}
                            onClick={() => setShowTimeline((v) => !v)}
                            style={{ height: 28, padding: "0 10px", fontSize: 11.5 }}
                        >
                            {showTimeline && <span className="mw-dot-accent" />}
                            <span>Sinais 4/4 ({actionableTimeline.length})</span>
                        </button>
                    )}
                    <button
                        type="button"
                        className="mw-btn"
                        onClick={toggleCollapse}
                        style={{ height: 28, padding: "0 10px", fontSize: 11.5 }}
                    >
                        <span>{collapsed ? "Expandir" : "Recolher"}</span>
                    </button>
                </div>
            </div>

            {!collapsed && (
                <>
                    {/* Alerta cruzado quando há sinal ativo ou armado */}
                    {(cross.severity === "warn" || cross.severity === "bull" || cross.severity === "bear" || cross.severity === "info") && cross.detail && (
                        <div
                            style={{
                                fontSize: 11.5,
                                color: crossStyle.text,
                                background: crossStyle.bg,
                                border: `1px solid ${crossStyle.border}`,
                                borderRadius: 8,
                                padding: "7px 10px",
                                lineHeight: 1.4,
                            }}
                        >
                            <strong>{cross.title}:</strong> <span style={{ color: "var(--mw-text-1)" }}>{cross.detail}</span>
                        </div>
                    )}

                    {/* Cards WIN / WDO */}
                    <div
                        style={{
                            display: "grid",
                            gridTemplateColumns: visibleKeys.length > 1 ? "repeat(auto-fit, minmax(320px, 1fr))" : "1fr",
                            gap: 12,
                        }}
                    >
                        {visibleKeys.map((k) => (
                            <AssetNarratorCard key={k} symKey={k} item={assets[k]} />
                        ))}
                    </div>

                    {/* Timeline do Pregão (Sinais 4/4 + Alertas 3/4) */}
                    {showTimeline && (
                        <div
                            style={{
                                borderTop: "1px solid var(--mw-hairline)",
                                paddingTop: 10,
                                display: "flex",
                                flexDirection: "column",
                                gap: 8,
                            }}
                        >
                            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                                <div className="mw-mono" style={{ fontSize: 11, color: "var(--mw-text-2)" }}>
                                    {dayStats && dayStats.count > 0 ? (
                                        <span>
                                            Hoje (4/4): <strong>{dayStats.count}</strong> {dayStats.count === 1 ? "sinal" : "sinais"} ({dayStats.wins}W/{dayStats.losses}L
                                            {dayStats.open_count > 0 ? ` · ${dayStats.open_count} aberto` : ""}) · WIN{" "}
                                            <strong style={{ color: dayStats.win_pts >= 0 ? "#4cc38a" : "#e5484d" }}>{fmtSigned(dayStats.win_pts, 0)}</strong> pts · WDO{" "}
                                            <strong style={{ color: dayStats.wdo_pts >= 0 ? "#4cc38a" : "#e5484d" }}>{fmtSigned(dayStats.wdo_pts, 1)}</strong> pts ·{" "}
                                            <strong style={{ color: dayStats.pnl_brl_1c >= 0 ? "#4cc38a" : "#e5484d" }}>
                                                {dayStats.pnl_brl_1c >= 0 ? "+" : "−"}R$ {fmtPx(Math.abs(dayStats.pnl_brl_1c), 0)}
                                            </strong>{" "}
                                            (líq 1c)
                                        </span>
                                    ) : (
                                        <span>Hoje (4/4): 0 sinais confirmados até a barra {data.updated_bar || "atual"}</span>
                                    )}
                                </div>
                                <div style={{ display: "flex", alignItems: "center", gap: 4 }}>
                                    <button
                                        type="button"
                                        className="mw-btn"
                                        data-active={!showAllEvents ? "true" : "false"}
                                        onClick={() => setShowAllEvents(false)}
                                        style={{ height: 24, padding: "0 8px", fontSize: 11 }}
                                    >
                                        <span>Só 4/4 ({actionableTimeline.length})</span>
                                    </button>
                                    <button
                                        type="button"
                                        className="mw-btn"
                                        data-active={showAllEvents ? "true" : "false"}
                                        onClick={() => setShowAllEvents(true)}
                                        style={{ height: 24, padding: "0 8px", fontSize: 11 }}
                                    >
                                        <span>Todos ({timeline.length})</span>
                                    </button>
                                </div>
                            </div>

                            <div
                                style={{
                                    display: "flex",
                                    flexDirection: "column",
                                    gap: 6,
                                    maxHeight: 280,
                                    overflowY: "auto",
                                }}
                            >
                                {visibleTimeline.length === 0 ? (
                                    <div className="mw-mono" style={{ fontSize: 11.5, color: "var(--mw-text-3)" }}>
                                        Nenhum sinal 4/4 dentro da janela ({policy?.window || "09:05–16:45"}) até o momento.
                                        {timeline.length > 0 && " Clique em Todos para ver alertas parciais (3/4)."}
                                    </div>
                                ) : (
                                    visibleTimeline.map((ev, idx) => {
                                        const gCol = ev.actionable ? "#4cc38a" : "#d4a259";
                                        const stCol = ev.is_positive === true ? "#4cc38a"
                                            : ev.is_positive === false ? "#e5484d"
                                                : "var(--mw-text-2)";
                                        const isFiltered = showAllEvents && !ev.actionable;
                                        return (
                                            <div
                                                key={`${ev.time}-${ev.sym}-${idx}`}
                                                style={{
                                                    display: "grid",
                                                    gridTemplateColumns: "52px 58px 1fr auto",
                                                    gap: 10,
                                                    alignItems: "center",
                                                    padding: "6px 8px",
                                                    borderRadius: 7,
                                                    background: "rgba(255,255,255,0.02)",
                                                    border: "1px solid rgba(255,255,255,0.04)",
                                                    fontSize: 11.5,
                                                    opacity: isFiltered ? 0.62 : 1,
                                                }}
                                            >
                                                <span className="mw-mono" style={{ color: "var(--mw-text-2)", fontWeight: 600 }}>
                                                    {ev.time}
                                                </span>
                                                <span
                                                    className="mw-mono"
                                                    style={{
                                                        fontSize: 10.5,
                                                        fontWeight: 700,
                                                        textAlign: "center",
                                                        padding: "2px 6px",
                                                        borderRadius: 5,
                                                        background: `${gCol}1a`,
                                                        border: `1px solid ${gCol}55`,
                                                        color: gCol,
                                                    }}
                                                >
                                                    {ev.grade}
                                                </span>
                                                <div style={{ minWidth: 0 }}>
                                                    <div style={{ color: "var(--mw-text-1)", fontWeight: 500 }}>{ev.title}</div>
                                                    <div className="mw-mono" style={{ fontSize: 10.5, color: "var(--mw-text-3)" }}>
                                                        {ev.detail}
                                                    </div>
                                                </div>
                                                <div style={{ display: "flex", alignItems: "center", gap: 6, whiteSpace: "nowrap" }}>
                                                    <span className="mw-mono" style={{ fontSize: 11, fontWeight: 600, color: stCol, whiteSpace: "nowrap" }}>
                                                        {ev.status_label}
                                                    </span>
                                                </div>
                                            </div>
                                        );
                                    })
                                )}
                            </div>
                        </div>
                    )}
                </>
            )}
        </section>
    );
}

export default memo(ConfluenceNarratorPanel);
