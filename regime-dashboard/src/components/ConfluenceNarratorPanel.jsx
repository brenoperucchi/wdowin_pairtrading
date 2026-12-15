import React, { useState, memo } from "react";

function fmtPx(val, dec = 0) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
    return Number(val).toLocaleString("pt-BR", {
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

function resolveTankColor(item) {
    if (!item) return "#64748b";
    const act = String(item.action || "").toUpperCase();
    const bias = String(item.bias || "").toUpperCase();
    if (act.includes("COMPRA") || bias === "COMPRA") return "#4cc38a";
    if (act.includes("VENDA") || bias === "VENDA") return "#e5484d";
    if (item.in_op_window === false) return "#64748b";
    const met = Number(item.criteria_met ?? item.score ?? 0);
    return met > 0 ? "#38bdf8" : "#64748b";
}

function shortStatusLabel(item) {
    if (!item) return "NEUTRO";
    const act = String(item.action || "").toUpperCase();
    if (act.includes("COMPRA")) return "COMPRA";
    if (act.includes("VENDA")) return "VENDA";
    if (item.in_op_window === false || act.includes("FORA")) return "FORA";
    const bias = String(item.bias || "").toUpperCase();
    if (bias === "COMPRA" || bias === "VENDA") return bias;
    return "NEUTRO";
}

function shortFactorLabel(f) {
    const k = String(f?.key || "").toLowerCase();
    if (k.includes("trig") || k.includes("gatilho") || k.includes("wall_div")) return "Gatilho";
    if (k.includes("pair") || k.includes("cross") || k.includes("oposta")) return "Par";
    if (k.includes("abs") || k.includes("delta")) return "Absorção";
    if (k.includes("vwap") || k.includes("space")) return "VWAP";
    const raw = String(f?.label || "");
    return raw.split(/[ (/]/)[0] || raw;
}

function TankMeter({ met = 0, color = "#38bdf8", compact = false, factors = [] }) {
    const safeMet = Math.max(0, Math.min(4, Number(met) || 0));
    const full = safeMet >= 4;
    return (
        <div
            style={{
                display: "grid",
                gridTemplateColumns: "repeat(4, 1fr)",
                gap: compact ? 2 : 3,
                padding: compact ? 2 : 3,
                width: compact ? 54 : "100%",
                height: compact ? 12 : 18,
                borderRadius: compact ? 5 : 6,
                background: "rgba(255,255,255,0.035)",
                border: `1px solid ${full ? `${color}88` : "rgba(255,255,255,0.10)"}`,
                boxShadow: full ? `0 0 10px ${color}33` : "none",
                boxSizing: "border-box",
            }}
        >
            {[0, 1, 2, 3].map((idx) => {
                const factor = factors[idx];
                const filled = factor ? Boolean(factor.active) : idx < safeMet;
                return (
                    <div
                        key={idx}
                        title={factor ? `${factor.label}: ${factor.detail || (filled ? "OK" : "Pendente")}` : `Parte ${idx + 1}/4`}
                        style={{
                            borderRadius: compact ? 2 : 3,
                            background: filled ? color : "rgba(255,255,255,0.06)",
                            opacity: filled ? (0.72 + idx * 0.09) : 0.45,
                            transition: "background 220ms ease, opacity 220ms ease",
                        }}
                    />
                );
            })}
        </div>
    );
}

function AssetTankCard({ symKey, item }) {
    if (!item) return null;
    const dec = symKey === "WDO" ? 1 : 0;
    const met = Number(item.criteria_met ?? item.score ?? 0);
    const color = resolveTankColor(item);
    const status = shortStatusLabel(item);
    const factors = Array.isArray(item.factors) ? item.factors : [];
    const showLevels = met >= 3 && item.in_op_window !== false;

    return (
        <div
            style={{
                background: "var(--mw-chrome, #0e1118)",
                border: `1px solid ${met >= 4 ? `${color}66` : "var(--mw-hairline, rgba(238,240,245,0.09))"}`,
                borderRadius: 9,
                padding: "10px 12px",
                display: "flex",
                flexDirection: "column",
                gap: 8,
                minWidth: 0,
            }}
        >
            <div className="mw-mono" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                    <span style={{ fontSize: 12, fontWeight: 700, color: "var(--mw-text-1)" }}>
                        {item.contract || symKey}
                    </span>
                    <span
                        style={{
                            fontSize: 10,
                            fontWeight: 700,
                            padding: "1px 6px",
                            borderRadius: 4,
                            background: `${color}1f`,
                            border: `1px solid ${color}55`,
                            color,
                        }}
                    >
                        {status}
                    </span>
                </div>
                <span style={{ fontSize: 11.5, fontWeight: 700, color: met >= 3 ? color : "var(--mw-text-2)" }}>
                    {met}/4
                </span>
            </div>

            <TankMeter met={met} color={color} compact={false} factors={factors} />

            {factors.length > 0 && (
                <div className="mw-mono" style={{ display: "grid", gridTemplateColumns: `repeat(${Math.min(4, factors.length)}, 1fr)`, gap: 4 }}>
                    {factors.slice(0, 4).map((f) => (
                        <span
                            key={f.key}
                            title={f.detail || f.label}
                            style={{
                                fontSize: 10,
                                textAlign: "center",
                                color: f.active ? color : "var(--mw-text-3)",
                                fontWeight: f.active ? 600 : 400,
                                whiteSpace: "nowrap",
                                overflow: "hidden",
                                textOverflow: "ellipsis",
                            }}
                        >
                            {f.active ? "● " : "○ "}
                            {shortFactorLabel(f)}
                        </span>
                    ))}
                </div>
            )}

            {showLevels && (
                <div
                    className="mw-mono"
                    style={{
                        display: "flex",
                        justifyContent: "space-between",
                        gap: 8,
                        fontSize: 10.5,
                        paddingTop: 4,
                        borderTop: "1px solid var(--mw-hairline)",
                        color: "var(--mw-text-2)",
                        flexWrap: "wrap",
                    }}
                >
                    <span>
                        Ent <strong style={{ color: "#38bdf8" }}>{fmtPx(item.entry_px, dec)}</strong>
                    </span>
                    <span>
                        Stop <strong style={{ color: "#e5484d" }}>{fmtPx(item.stop_px, dec)}</strong>
                    </span>
                    <span>
                        Alvo <strong style={{ color: "#4cc38a" }}>{fmtPx(item.target1_px, dec)}</strong>
                    </span>
                </div>
            )}
        </div>
    );
}

function ConfluenceNarratorPanel({ data, selectedAsset = "DUAL" }) {
    const [expanded, setExpanded] = useState(() => {
        try { return window.localStorage.getItem("mw_narrator_v2_expanded") === "1"; } catch { return false; }
    });
    const [showTimeline, setShowTimeline] = useState(false);
    const [showAllEvents, setShowAllEvents] = useState(false);

    if (!data || !data.ok) return null;

    const assets = data.assets || {};
    const dayStats = data.day_stats || null;
    const timeline = Array.isArray(data.timeline) ? data.timeline : [];
    const actionableTimeline = timeline.filter((ev) => ev.actionable === true);
    const visibleTimeline = showAllEvents ? timeline : actionableTimeline;

    const visibleKeys = selectedAsset === "WIN"
        ? (assets.WIN ? ["WIN"] : [])
        : selectedAsset === "WDO"
            ? (assets.WDO ? ["WDO"] : [])
            : ["WIN", "WDO"].filter((k) => Boolean(assets[k]));

    if (visibleKeys.length === 0) return null;

    const toggleExpand = () => {
        setExpanded((v) => {
            const next = !v;
            try { window.localStorage.setItem("mw_narrator_v2_expanded", next ? "1" : "0"); } catch { /* ignore */ }
            return next;
        });
    };

    return (
        <section
            className="mw-card"
            style={{
                padding: expanded ? "10px 12px" : "8px 12px",
                display: "flex",
                flexDirection: "column",
                gap: expanded ? 10 : 0,
                marginBottom: 12,
            }}
        >
            {/* Cabeçalho Compacto com Mini-Tanques de 4 Partes */}
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap", minWidth: 0 }}>
                    <span style={{ fontSize: 12.5, fontWeight: 600, color: "var(--mw-text-1)" }}>
                        Confluência
                    </span>

                    {visibleKeys.map((k) => {
                        const it = assets[k];
                        const met = Number(it?.criteria_met ?? it?.score ?? 0);
                        const col = resolveTankColor(it);
                        const st = shortStatusLabel(it);
                        const isLiveSignal = met >= 4 && it?.in_op_window !== false && (st === "COMPRA" || st === "VENDA");
                        return (
                            <div
                                key={k}
                                className="mw-mono"
                                title={`${it?.contract || k}: ${met}/4 (${st})`}
                                style={{ display: "inline-flex", alignItems: "center", gap: 5 }}
                            >
                                <span style={{ fontSize: 10.5, fontWeight: 600, color: "var(--mw-text-2)" }}>{k}</span>
                                <TankMeter met={met} color={col} compact={true} factors={it?.factors || []} />
                                <span style={{ fontSize: 10.5, fontWeight: 700, color: met >= 3 ? col : "var(--mw-text-2)" }}>
                                    {met}/4
                                </span>
                                {isLiveSignal && (
                                    <span
                                        style={{
                                            fontSize: 9.5,
                                            fontWeight: 700,
                                            padding: "1px 5px",
                                            borderRadius: 4,
                                            background: `${col}22`,
                                            border: `1px solid ${col}66`,
                                            color: col,
                                        }}
                                    >
                                        {st}
                                    </span>
                                )}
                            </div>
                        );
                    })}
                </div>

                <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                    {(expanded || actionableTimeline.length > 0) && (
                        <button
                            type="button"
                            className="mw-btn"
                            data-active={showTimeline ? "true" : "false"}
                            onClick={() => {
                                if (!expanded) setExpanded(true);
                                setShowTimeline((v) => !v);
                            }}
                            style={{ height: 24, padding: "0 8px", fontSize: 10.5 }}
                        >
                            <span>Sinais ({actionableTimeline.length})</span>
                        </button>
                    )}
                    <button
                        type="button"
                        className="mw-btn"
                        onClick={toggleExpand}
                        style={{ height: 24, padding: "0 8px", fontSize: 10.5 }}
                    >
                        <span>{expanded ? "Minimizar" : "Expandir"}</span>
                    </button>
                </div>
            </div>

            {expanded && (
                <>
                    <div
                        style={{
                            display: "grid",
                            gridTemplateColumns: visibleKeys.length > 1 ? "repeat(auto-fit, minmax(250px, 1fr))" : "1fr",
                            gap: 10,
                        }}
                    >
                        {visibleKeys.map((k) => (
                            <AssetTankCard key={k} symKey={k} item={assets[k]} />
                        ))}
                    </div>

                    {showTimeline && (
                        <div
                            style={{
                                borderTop: "1px solid var(--mw-hairline)",
                                paddingTop: 8,
                                display: "flex",
                                flexDirection: "column",
                                gap: 6,
                            }}
                        >
                            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                                <div className="mw-mono" style={{ fontSize: 10.5, color: "var(--mw-text-2)" }}>
                                    {dayStats && dayStats.count > 0 ? (
                                        <span>
                                            Hoje 4/4: <strong>{dayStats.count}</strong> ({dayStats.wins}W/{dayStats.losses}L) ·{" "}
                                            <strong style={{ color: dayStats.pnl_brl_1c >= 0 ? "#4cc38a" : "#e5484d" }}>
                                                {dayStats.pnl_brl_1c >= 0 ? "+" : "−"}R$ {fmtPx(Math.abs(dayStats.pnl_brl_1c), 0)}
                                            </strong>{" "}
                                            · WIN {fmtSigned(dayStats.win_pts, 0)} · WDO {fmtSigned(dayStats.wdo_pts, 1)}
                                        </span>
                                    ) : (
                                        <span>0 sinais 4/4 confirmados até a barra {data.updated_bar || "atual"}</span>
                                    )}
                                </div>
                                <div style={{ display: "flex", alignItems: "center", gap: 4 }}>
                                    <button
                                        type="button"
                                        className="mw-btn"
                                        data-active={!showAllEvents ? "true" : "false"}
                                        onClick={() => setShowAllEvents(false)}
                                        style={{ height: 22, padding: "0 7px", fontSize: 10.5 }}
                                    >
                                        <span>4/4 ({actionableTimeline.length})</span>
                                    </button>
                                    <button
                                        type="button"
                                        className="mw-btn"
                                        data-active={showAllEvents ? "true" : "false"}
                                        onClick={() => setShowAllEvents(true)}
                                        style={{ height: 22, padding: "0 7px", fontSize: 10.5 }}
                                    >
                                        <span>Todos ({timeline.length})</span>
                                    </button>
                                </div>
                            </div>

                            {visibleTimeline.length > 0 && (
                                <div style={{ display: "flex", flexDirection: "column", gap: 4, maxHeight: 220, overflowY: "auto" }}>
                                    {visibleTimeline.map((ev, idx) => {
                                        const gCol = ev.actionable ? "#4cc38a" : "#d4a259";
                                        const stCol = ev.is_positive === true ? "#4cc38a"
                                            : ev.is_positive === false ? "#e5484d"
                                                : "var(--mw-text-2)";
                                        return (
                                            <div
                                                key={`${ev.time}-${ev.sym}-${idx}`}
                                                className="mw-mono"
                                                style={{
                                                    display: "grid",
                                                    gridTemplateColumns: "46px 46px 1fr auto",
                                                    gap: 8,
                                                    alignItems: "center",
                                                    padding: "4px 8px",
                                                    borderRadius: 6,
                                                    background: "rgba(255,255,255,0.02)",
                                                    fontSize: 10.5,
                                                    opacity: showAllEvents && !ev.actionable ? 0.6 : 1,
                                                }}
                                            >
                                                <span style={{ color: "var(--mw-text-2)", fontWeight: 600 }}>{ev.time}</span>
                                                <span style={{ color: gCol, fontWeight: 700 }}>{ev.grade}</span>
                                                <span style={{ color: "var(--mw-text-1)", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                                                    {ev.title}
                                                </span>
                                                <span style={{ color: stCol, fontWeight: 600 }}>{ev.status_label}</span>
                                            </div>
                                        );
                                    })}
                                </div>
                            )}
                        </div>
                    )}
                </>
            )}
        </section>
    );
}

export default memo(ConfluenceNarratorPanel);
