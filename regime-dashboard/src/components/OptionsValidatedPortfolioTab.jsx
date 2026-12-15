import { useEffect, useMemo, useRef, useState } from "react";

function fmtBrl(val, dec = 2) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
    return Number(val).toLocaleString("pt-BR", {
        minimumFractionDigits: dec,
        maximumFractionDigits: dec,
    });
}

function fmtInt(val) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
    return Math.round(Number(val)).toLocaleString("pt-BR");
}

function fmtDateBr(iso) {
    if (!iso || typeof iso !== "string" || !iso.includes("-")) return iso || "—";
    const [y, m, d] = iso.split("-");
    return `${d}/${m}/${y}`;
}

function EquityCurveCanvas({
    points = [],
    overlaySeries = [],
    valueKey = "eq",
    baselineValue = 0,
    lineColor = "#4cc38a",
    height = 240,
    showDrawdown = false,
    yPrefix = "R$ ",
}) {
    const canvasRef = useRef(null);
    const [hoverIdx, setHoverIdx] = useState(null);

    const parsed = useMemo(() => {
        if (!points || !points.length) return [];
        return points.map((p) => ({
            d: p.d,
            y: Number(p[valueKey] ?? p.pnl ?? 0),
            pnl: Number(p.pnl ?? 0),
            dd: Number(p.dd ?? 0),
            dd_pct: Number(p.dd_pct ?? 0),
        }));
    }, [points, valueKey]);

    const mergedOverlay = useMemo(() => {
        if (!overlaySeries.length || !parsed.length) return [];
        const dates = parsed.map((p) => p.d);
        return overlaySeries.map((ser) => {
            const pts = ser.points || [];
            let j = 0;
            let lastVal = Number(pts[0]?.pnl ?? 0);
            const vals = dates.map((dt) => {
                while (j < pts.length && pts[j].d <= dt) {
                    lastVal = Number(pts[j].pnl ?? lastVal);
                    j += 1;
                }
                return lastVal;
            });
            return { ...ser, vals };
        });
    }, [overlaySeries, parsed]);

    useEffect(() => {
        const canvas = canvasRef.current;
        if (!canvas || !parsed.length) return undefined;

        const draw = () => {
            const dpr = window.devicePixelRatio || 1;
            const rect = canvas.getBoundingClientRect();
            const width = Math.max(260, rect.width || 480);
            const totalH = height;
            canvas.width = width * dpr;
            canvas.height = totalH * dpr;
            const ctx = canvas.getContext("2d");
            ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
            ctx.clearRect(0, 0, width, totalH);

            const ddBandH = showDrawdown ? 44 : 0;
            const padL = 58;
            const padR = 14;
            const padT = 14;
            const padB = 24 + ddBandH;
            const plotW = Math.max(40, width - padL - padR);
            const plotH = Math.max(40, totalH - padT - padB);

            const ys = parsed.map((p) => p.y);
            mergedOverlay.forEach((ov) => ov.vals.forEach((v) => ys.push(v)));
            ys.push(baselineValue);

            let yMin = Math.min(...ys);
            let yMax = Math.max(...ys);
            const span = Math.max(yMax - yMin, 100);
            yMin -= span * 0.08;
            yMax += span * 0.08;

            const n = parsed.length;
            const toX = (i) => padL + (n <= 1 ? 0 : (i / (n - 1)) * plotW);
            const toY = (v) => padT + plotH - ((v - yMin) / (yMax - yMin)) * plotH;

            // Grid
            ctx.strokeStyle = "rgba(238, 240, 245, 0.06)";
            ctx.lineWidth = 1;
            ctx.font = '400 10px "IBM Plex Mono", monospace';
            for (let g = 0; g <= 4; g++) {
                const gy = padT + (plotH * g) / 4;
                ctx.beginPath();
                ctx.moveTo(padL, gy);
                ctx.lineTo(width - padR, gy);
                ctx.stroke();

                const yVal = yMax - ((yMax - yMin) * g) / 4;
                ctx.fillStyle = "#7e879c";
                ctx.textAlign = "right";
                const lbl =
                    Math.abs(yVal) >= 1000
                        ? `${yPrefix}${(yVal / 1000).toFixed(Math.abs(yVal) >= 10000 ? 0 : 1)}k`
                        : `${yPrefix}${Math.round(yVal)}`;
                ctx.fillText(lbl, padL - 6, gy + 3);
            }

            // Linha base
            const baseY = toY(baselineValue);
            ctx.save();
            ctx.setLineDash([4, 4]);
            ctx.strokeStyle = "rgba(238, 240, 245, 0.25)";
            ctx.beginPath();
            ctx.moveTo(padL, baseY);
            ctx.lineTo(width - padR, baseY);
            ctx.stroke();
            ctx.restore();

            // Ticks de data no eixo X (marcando anos com espaçamento mínimo)
            ctx.textAlign = "center";
            const seenYears = new Set();
            let lastYearX = -Infinity;
            parsed.forEach((p, i) => {
                const yr = p.d.slice(0, 4);
                if (!seenYears.has(yr)) {
                    seenYears.add(yr);
                    const rawX = toX(i);
                    const drawX = Math.max(padL + 16, Math.min(width - padR - 16, rawX));
                    if (drawX - lastYearX >= 38) {
                        ctx.fillStyle = "#7e879c";
                        ctx.fillText(yr, drawX, totalH - 6);
                        lastYearX = drawX;
                    }
                }
            });

            // Overlay multi-estratégia (se ativo)
            mergedOverlay.forEach((ov) => {
                ctx.strokeStyle = ov.color;
                ctx.lineWidth = 1.35;
                ctx.globalAlpha = 0.85;
                ctx.beginPath();
                ov.vals.forEach((v, i) => {
                    const x = toX(i);
                    const y = toY(v);
                    if (i === 0) ctx.moveTo(x, y);
                    else ctx.lineTo(x, y);
                });
                ctx.stroke();
                ctx.globalAlpha = 1;
            });

            // Área principal
            if (!mergedOverlay.length) {
                const grad = ctx.createLinearGradient(0, padT, 0, padT + plotH);
                grad.addColorStop(0, `${lineColor}33`);
                grad.addColorStop(1, `${lineColor}03`);
                ctx.beginPath();
                ctx.moveTo(toX(0), toY(baselineValue));
                parsed.forEach((p, i) => ctx.lineTo(toX(i), toY(p.y)));
                ctx.lineTo(toX(n - 1), toY(baselineValue));
                ctx.closePath();
                ctx.fillStyle = grad;
                ctx.fill();
            }

            // Linha principal
            ctx.strokeStyle = lineColor;
            ctx.lineWidth = 2.1;
            ctx.beginPath();
            parsed.forEach((p, i) => {
                const x = toX(i);
                const y = toY(p.y);
                if (i === 0) ctx.moveTo(x, y);
                else ctx.lineTo(x, y);
            });
            ctx.stroke();

            // Sub-gráfico de Drawdown
            if (showDrawdown) {
                const ddTop = padT + plotH + 8;
                const ddH = ddBandH - 12;
                const minDd = Math.min(0, ...parsed.map((p) => p.dd));
                const scaleDd = minDd < 0 ? ddH / Math.abs(minDd) : 1;

                ctx.strokeStyle = "rgba(229, 72, 77, 0.25)";
                ctx.beginPath();
                ctx.moveTo(padL, ddTop);
                ctx.lineTo(width - padR, ddTop);
                ctx.stroke();

                ctx.beginPath();
                ctx.moveTo(toX(0), ddTop);
                parsed.forEach((p, i) => {
                    const dy = ddTop + Math.abs(Math.min(0, p.dd)) * scaleDd;
                    ctx.lineTo(toX(i), Math.min(ddTop + ddH, dy));
                });
                ctx.lineTo(toX(n - 1), ddTop);
                ctx.closePath();
                ctx.fillStyle = "rgba(229, 72, 77, 0.28)";
                ctx.fill();

                ctx.strokeStyle = "#e5484d";
                ctx.lineWidth = 1.1;
                ctx.beginPath();
                parsed.forEach((p, i) => {
                    const dy = ddTop + Math.abs(Math.min(0, p.dd)) * scaleDd;
                    if (i === 0) ctx.moveTo(toX(i), Math.min(ddTop + ddH, dy));
                    else ctx.lineTo(toX(i), Math.min(ddTop + ddH, dy));
                });
                ctx.stroke();
            }

            // Crosshair de hover
            if (hoverIdx !== null && hoverIdx >= 0 && hoverIdx < n) {
                const hx = toX(hoverIdx);
                const hy = toY(parsed[hoverIdx].y);
                ctx.save();
                ctx.setLineDash([2, 2]);
                ctx.strokeStyle = "rgba(238, 240, 245, 0.45)";
                ctx.beginPath();
                ctx.moveTo(hx, padT);
                ctx.lineTo(hx, padT + plotH);
                ctx.stroke();
                ctx.restore();

                ctx.fillStyle = lineColor;
                ctx.beginPath();
                ctx.arc(hx, hy, 4, 0, Math.PI * 2);
                ctx.fill();
            }
        };

        draw();
        let ro;
        if (typeof ResizeObserver !== "undefined") {
            ro = new ResizeObserver(() => draw());
            ro.observe(canvas);
        }
        return () => {
            if (ro) ro.disconnect();
        };
    }, [parsed, mergedOverlay, baselineValue, lineColor, height, showDrawdown, yPrefix, hoverIdx]);

    const handleMove = (e) => {
        const canvas = canvasRef.current;
        if (!canvas || !parsed.length) return;
        const rect = canvas.getBoundingClientRect();
        const padL = 58;
        const padR = 14;
        const plotW = Math.max(1, rect.width - padL - padR);
        const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left - padL) / plotW));
        setHoverIdx(Math.round(ratio * (parsed.length - 1)));
    };

    const activePt = hoverIdx !== null && parsed[hoverIdx] ? parsed[hoverIdx] : parsed[parsed.length - 1];

    return (
        <div style={{ position: "relative" }}>
            {activePt && (
                <div
                    className="mw-mono"
                    style={{
                        display: "flex",
                        justifyContent: "space-between",
                        flexWrap: "wrap",
                        gap: 8,
                        fontSize: 10.5,
                        color: "var(--mw-text-3)",
                        marginBottom: 4,
                    }}
                >
                    <span>Data: {fmtDateBr(activePt.d)}</span>
                    <div style={{ display: "flex", gap: 10 }}>
                        <span style={{ color: lineColor, fontWeight: 600 }}>
                            {baselineValue > 0 ? "Banca" : "PnL"}: R$ {fmtBrl(activePt.y, 0)}
                        </span>
                        <span style={{ color: activePt.dd < 0 ? "#e5484d" : "var(--mw-text-3)" }}>
                            DD: R$ {fmtBrl(activePt.dd, 0)}
                            {activePt.dd_pct ? ` (${fmtBrl(activePt.dd_pct, 1)}%)` : ""}
                        </span>
                    </div>
                </div>
            )}
            <canvas
                ref={canvasRef}
                onMouseMove={handleMove}
                onMouseLeave={() => setHoverIdx(null)}
                style={{ width: "100%", height, display: "block", cursor: "crosshair" }}
            />
        </div>
    );
}

export default function OptionsValidatedPortfolioTab({
    apiBase = "",
    authFetch,
    data,
    cockpitCfg,
    mergedOpenTrades = [],
    activeMode = "PAPER",
    currentRiskBudget = 1000,
    onSelectExpiry,
    onSimulateSetup,
    onRegisterSetup,
    onCopyOrder,
    copiedKey = "",
    onOpenChain,
    calcSuggestedLot,
    checkCapGuardrail,
    formatOrderTicket,
}) {
    const [curvesData, setCurvesData] = useState(null);
    const [curvesLoading, setCurvesLoading] = useState(true);
    const [curvesError, setCurvesError] = useState("");
    const [portMode, setPortMode] = useState("compound_5pct"); // "compound_5pct" | "fixed_1k"
    const [showDrawdown, setShowDrawdown] = useState(true);
    const [overlayStrats, setOverlayStrats] = useState(false);

    useEffect(() => {
        let alive = true;
        const fetcher = authFetch || fetch;
        setCurvesLoading(true);
        fetcher(`${apiBase}/api/options-strategy-radar/equity-curves`)
            .then((r) => r.json())
            .then((json) => {
                if (!alive) return;
                if (json?.ok) {
                    setCurvesData(json);
                    setCurvesError("");
                } else {
                    setCurvesError(json?.error || "Falha ao carregar curvas de capital.");
                }
            })
            .catch((e) => {
                if (!alive) return;
                setCurvesError(e?.message || "Erro ao buscar curvas de capital.");
            })
            .finally(() => {
                if (alive) setCurvesLoading(false);
            });
        return () => {
            alive = false;
        };
    }, [apiBase, authFetch]);

    const portStats = curvesData?.portfolio?.[portMode] || null;
    const strategiesCurves = curvesData?.strategies || [];

    const overlayData = useMemo(() => {
        if (!overlayStrats || !strategiesCurves.length) return [];
        const key = portMode === "compound_5pct" ? "curve_cap6_compound_5pct" : "curve_cap6_fixed_1k";
        return strategiesCurves.map((s) => ({
            id: s.id,
            label: s.short_label,
            color: s.color || "#38bdf8",
            points: s[key] || [],
        }));
    }, [overlayStrats, strategiesCurves, portMode]);

    const liveById = useMemo(() => {
        const m = new Map();
        (data?.validated_setups || []).forEach((vs) => {
            if (vs?.id) m.set(vs.id, vs);
        });
        return m;
    }, [data]);

    return (
        <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
            {/* Bloco 1: Portfólio Completo (Cap-6 · 2023–2026) */}
            <section className="mw-card" style={{ padding: "14px 16px", display: "flex", flexDirection: "column", gap: 12 }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
                    <div style={{ borderLeft: "2px solid #4cc38a", paddingLeft: 10 }}>
                        <h2 style={{ margin: 0, fontSize: 15, fontWeight: 600, color: "var(--mw-text-1)" }}>
                            Portfólio Completo · 5 Setups Validados (Cap-6 · 2023–2026)
                        </h2>
                        <span style={{ fontSize: 12, color: "var(--mw-text-3)" }}>
                            Simulação causal dia a dia após custos reais · teto de 6 posições simultâneas (máx. 2/ativo) · banca base R$ 20.000
                        </span>
                    </div>

                    <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                        <div className="mw-track">
                            <button
                                type="button"
                                className="mw-btn"
                                data-active={portMode === "fixed_1k" ? "true" : "false"}
                                onClick={() => setPortMode("fixed_1k")}
                            >
                                Lote Fixo (R$ 1k/op)
                            </button>
                            <button
                                type="button"
                                className="mw-btn"
                                data-active={portMode === "compound_5pct" ? "true" : "false"}
                                onClick={() => setPortMode("compound_5pct")}
                            >
                                Juros Compostos (5%/op)
                            </button>
                        </div>

                        <button
                            type="button"
                            className="mw-btn mw-btn-secondary"
                            data-active={showDrawdown ? "true" : "false"}
                            onClick={() => setShowDrawdown((v) => !v)}
                        >
                            Drawdown
                        </button>
                        <button
                            type="button"
                            className="mw-btn mw-btn-secondary"
                            data-active={overlayStrats ? "true" : "false"}
                            onClick={() => setOverlayStrats((v) => !v)}
                        >
                            Sobrepor 5 setups
                        </button>
                    </div>
                </div>

                {curvesLoading ? (
                    <div style={{ padding: 24, fontSize: 12, color: "var(--mw-text-3)" }}>
                        Carregando curvas de capital reais (2023–2026)...
                    </div>
                ) : curvesError || !portStats ? (
                    <div style={{ padding: 14, fontSize: 12, color: "#e5484d", background: "#261316", borderRadius: 6 }}>
                        {curvesError || "Dados do portfólio indisponíveis."}
                    </div>
                ) : (
                    <>
                        {/* KPI Strip */}
                        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))", gap: 8 }}>
                            {[
                                {
                                    label: "PnL Acumulado",
                                    val: `+R$ ${fmtBrl(portStats.pnl_real_brl, 0)}`,
                                    sub: `Banca final R$ ${fmtBrl((curvesData.ref_bankroll_brl || 20000) + portStats.pnl_real_brl, 0)}`,
                                    color: "#4cc38a",
                                },
                                {
                                    label: "CAGR Anual",
                                    val: `${fmtBrl(portStats.cagr_pct, 1)}%`,
                                    sub: `${portStats.pos_months}/${portStats.total_months} meses positivos`,
                                    color: "#38bdf8",
                                },
                                {
                                    label: "Profit Factor",
                                    val: fmtBrl(portStats.pf_real, 2),
                                    sub: `OOS ${fmtBrl(portStats.pf_oos, 2)} · Stress ${fmtBrl(portStats.pf_stress, 2)}`,
                                    color: "#eef0f5",
                                },
                                {
                                    label: "Drawdown Máx.",
                                    val: `R$ ${fmtBrl(portStats.max_dd_brl, 0)}`,
                                    sub: `${fmtBrl(portStats.max_dd_pct, 1)}% da banca`,
                                    color: "#e5484d",
                                },
                                {
                                    label: "Retorno / DD",
                                    val: `${fmtBrl(portStats.ret_dd, 2)}x`,
                                    sub: `Sharpe ${fmtBrl(portStats.sharpe, 2)}`,
                                    color: "#d4a259",
                                },
                                {
                                    label: "Operações Cap-6",
                                    val: `${fmtInt(portStats.trades_taken)}`,
                                    sub: `WR ${fmtBrl(portStats.wr, 1)}% · Pico ${portStats.max_conc} slots`,
                                    color: "#eef0f5",
                                },
                            ].map((kpi) => (
                                <div
                                    key={kpi.label}
                                    style={{
                                        padding: "8px 10px",
                                        borderRadius: 8,
                                        background: "var(--mw-chrome)",
                                        border: "1px solid var(--mw-hairline)",
                                    }}
                                >
                                    <div style={{ fontSize: 10.5, color: "var(--mw-text-3)" }}>{kpi.label}</div>
                                    <div className="mw-mono" style={{ fontSize: 15, fontWeight: 700, color: kpi.color, marginTop: 2 }}>
                                        {kpi.val}
                                    </div>
                                    <div className="mw-mono" style={{ fontSize: 10, color: "var(--mw-text-3)", marginTop: 2 }}>
                                        {kpi.sub}
                                    </div>
                                </div>
                            ))}
                        </div>

                        {/* Gráfico Principal do Portfólio */}
                        <div style={{ padding: "10px 12px", borderRadius: 8, background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)" }}>
                            <EquityCurveCanvas
                                points={portStats.curve}
                                overlaySeries={overlayData}
                                valueKey={overlayStrats ? "pnl" : "eq"}
                                baselineValue={overlayStrats ? 0 : curvesData.ref_bankroll_brl || 20000}
                                lineColor="#4cc38a"
                                height={275}
                                showDrawdown={showDrawdown}
                            />
                            {overlayStrats && (
                                <div className="mw-mono" style={{ display: "flex", gap: 12, flexWrap: "wrap", fontSize: 10.5, marginTop: 6 }}>
                                    <span style={{ color: "#4cc38a", fontWeight: 600 }}>— Portfólio Cap-6 (PnL)</span>
                                    {strategiesCurves.map((s) => (
                                        <span key={s.id} style={{ color: s.color }}>
                                            — {s.short_label} (+R$ {fmtBrl(portMode === "compound_5pct" ? s.cap6_share.pnl_compound_5pct : s.cap6_share.pnl_fixed_1k, 0)})
                                        </span>
                                    ))}
                                </div>
                            )}
                        </div>

                        {/* Resultado Ano a Ano */}
                        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(140px, 1fr))", gap: 8 }}>
                            {["2023", "2024", "2025", "2026"].map((yr) => {
                                const val = Number(portStats.by_year?.[yr] || 0);
                                return (
                                    <div
                                        key={yr}
                                        className="mw-mono"
                                        style={{
                                            padding: "6px 10px",
                                            borderRadius: 6,
                                            background: "var(--mw-chrome)",
                                            border: "1px solid var(--mw-hairline)",
                                            display: "flex",
                                            justifyContent: "space-between",
                                            alignItems: "center",
                                            fontSize: 11.5,
                                        }}
                                    >
                                        <span style={{ color: "var(--mw-text-3)" }}>
                                            {yr} {Number(yr) >= 2025 ? "(OOS)" : "(Treino)"}
                                        </span>
                                        <strong style={{ color: val >= 0 ? "#4cc38a" : "#e5484d" }}>
                                            {val >= 0 ? "+" : ""}R$ {fmtBrl(val, 0)}
                                        </strong>
                                    </div>
                                );
                            })}
                        </div>
                    </>
                )}
            </section>

            {/* Bloco 2: Os 5 Setups Validados (Curva Individual + Regras + Checklist ao Vivo) */}
            <section style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
                    <div style={{ borderLeft: "2px solid #38bdf8", paddingLeft: 10 }}>
                        <h2 style={{ margin: 0, fontSize: 15, fontWeight: 600, color: "var(--mw-text-1)" }}>
                            Curva de Capital por Estratégia + Gatilho ao Vivo ({data?.symbol || "B3"})
                        </h2>
                        <span style={{ fontSize: 12, color: "var(--mw-text-3)" }}>
                            Cada gráfico abaixo mostra a curva real de 4 anos (lote R$ 1k/op após slippage de book), suas regras e o status atual em {data?.symbol || "—"}
                        </span>
                    </div>
                    {onOpenChain && (
                        <button
                            type="button"
                            className="mw-btn mw-btn-secondary"
                            style={{ borderColor: "rgba(56, 189, 248, 0.45)", color: "#7dd3fc" }}
                            onClick={onOpenChain}
                        >
                            Abrir Grade de Opções ({data?.symbol || "B3"})
                        </button>
                    )}
                </div>

                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 440px), 1fr))", gap: 12 }}>
                    {strategiesCurves.map((sc) => {
                        const liveVs = liveById.get(sc.id);
                        const stMeta =
                            liveVs?.status === "ACTIVE"
                                ? { label: "Setup Ativo", color: "#4cc38a", bg: "#10231b", border: "rgba(76, 195, 138, 0.45)" }
                                : liveVs?.status === "WATCH"
                                ? { label: "Aguardando filtro", color: "#d4a259", bg: "#211d17", border: "rgba(212, 162, 89, 0.35)" }
                                : { label: "Outro vencimento", color: "var(--mw-text-3)", bg: "var(--mw-chrome)", border: "var(--mw-hairline)" };

                        const sizing = calcSuggestedLot && liveVs?.debit ? calcSuggestedLot(liveVs.debit, currentRiskBudget) : null;
                        const cap = checkCapGuardrail && data?.symbol ? checkCapGuardrail(mergedOpenTrades, activeMode, data.symbol, cockpitCfg) : null;
                        const copyKey = `val_${data?.symbol || ""}_${sc.id}_${data?.expiry || ""}`;

                        return (
                            <article
                                key={sc.id}
                                className="mw-card"
                                style={{
                                    padding: 14,
                                    display: "flex",
                                    flexDirection: "column",
                                    gap: 10,
                                    borderLeft: `3px solid ${sc.color || "#38bdf8"}`,
                                }}
                            >
                                {/* Título & Status ao Vivo */}
                                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 8 }}>
                                    <div>
                                        <div className="mw-mono" style={{ fontSize: 11, color: "var(--mw-text-3)" }}>
                                            Prioridade #{sc.priority} · {sc.category} · Janela {sc.dte_window}
                                        </div>
                                        <h3 style={{ margin: "2px 0 0", fontSize: 14, fontWeight: 600, color: "var(--mw-text-1)" }}>
                                            {sc.name}
                                        </h3>
                                    </div>
                                    {liveVs && (
                                        <span
                                            style={{
                                                fontSize: 11,
                                                fontWeight: 500,
                                                color: stMeta.color,
                                                background: stMeta.bg,
                                                border: `1px solid ${stMeta.border}`,
                                                padding: "2px 8px",
                                                borderRadius: 5,
                                                whiteSpace: "nowrap",
                                            }}
                                        >
                                            {stMeta.label}
                                        </span>
                                    )}
                                </div>

                                <p style={{ margin: 0, fontSize: 11.5, color: "var(--mw-text-2)", lineHeight: 1.45 }}>
                                    {sc.summary_pt}
                                </p>

                                {/* Gráfico Individual 4 Anos */}
                                <div style={{ padding: "8px 10px", borderRadius: 8, background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)" }}>
                                    <EquityCurveCanvas
                                        points={sc.curve_fixed_1k}
                                        valueKey="pnl"
                                        baselineValue={0}
                                        lineColor={sc.color || "#4cc38a"}
                                        height={148}
                                        showDrawdown={true}
                                    />
                                </div>

                                {/* Métricas 4A + Participação no Cap-6 */}
                                <div
                                    className="mw-mono"
                                    style={{
                                        display: "grid",
                                        gridTemplateColumns: "repeat(4, minmax(0, 1fr))",
                                        gap: 6,
                                        fontSize: 11,
                                        padding: "7px 9px",
                                        borderRadius: 6,
                                        background: "var(--mw-chrome)",
                                        border: "1px solid var(--mw-hairline)",
                                    }}
                                >
                                    <div>
                                        <div style={{ color: "var(--mw-text-3)", fontSize: 10 }}>Trades · WR</div>
                                        <div style={{ color: "var(--mw-text-1)", fontWeight: 600 }}>
                                            {sc.trades} · {fmtBrl(sc.wr, 1)}%
                                        </div>
                                    </div>
                                    <div>
                                        <div style={{ color: "var(--mw-text-3)", fontSize: 10 }}>PF 4A / OOS</div>
                                        <div style={{ color: sc.color || "#4cc38a", fontWeight: 600 }}>
                                            {fmtBrl(sc.pf_real, 2)} / {fmtBrl(sc.pf_oos, 2)}
                                        </div>
                                    </div>
                                    <div>
                                        <div style={{ color: "var(--mw-text-3)", fontSize: 10 }}>PnL 1k · DD</div>
                                        <div style={{ color: "#4cc38a", fontWeight: 600 }}>
                                            +{fmtBrl(sc.pnl_real_brl, 0)} ({fmtBrl(sc.max_dd_brl, 0)})
                                        </div>
                                    </div>
                                    <div>
                                        <div style={{ color: "var(--mw-text-3)", fontSize: 10 }}>No Cap-6</div>
                                        <div style={{ color: "var(--mw-text-2)", fontWeight: 600 }}>
                                            {sc.cap6_share?.trades_taken || 0} tr · +R$ {fmtBrl(portMode === "compound_5pct" ? sc.cap6_share?.pnl_compound_5pct : sc.cap6_share?.pnl_fixed_1k, 0)}
                                        </div>
                                    </div>
                                </div>

                                {/* PnL por ano */}
                                <div className="mw-mono" style={{ display: "flex", gap: 6, flexWrap: "wrap", fontSize: 10.5 }}>
                                    {["2023", "2024", "2025", "2026"].map((yr) => {
                                        const v = Number(sc.by_year?.[yr] || 0);
                                        return (
                                            <span
                                                key={yr}
                                                style={{
                                                    padding: "2px 7px",
                                                    borderRadius: 4,
                                                    background: "var(--mw-chrome)",
                                                    border: "1px solid var(--mw-hairline)",
                                                    color: v >= 0 ? "#4cc38a" : "#e5484d",
                                                }}
                                            >
                                                {yr.slice(2)}: {v >= 0 ? "+" : ""}
                                                {fmtBrl(v, 0)}
                                            </span>
                                        );
                                    })}
                                    <span style={{ color: "var(--mw-text-3)", marginLeft: "auto" }}>Saída: {sc.exit_rule}</span>
                                </div>

                                {/* Checklist Ao Vivo para o ativo selecionado */}
                                {liveVs && (
                                    <div style={{ paddingTop: 6, borderTop: "1px solid var(--mw-hairline)", display: "flex", flexDirection: "column", gap: 6 }}>
                                        <div style={{ fontSize: 11, fontWeight: 600, color: "var(--mw-text-2)" }}>
                                            Checklist ao vivo em {data?.symbol} ({fmtDateBr(data?.expiry).slice(0, 5)} · {data?.bdays} du)
                                        </div>
                                        <div style={{ display: "flex", flexDirection: "column", gap: 3 }}>
                                            {(liveVs.criteria || []).map((cr, idx) => (
                                                <div key={idx} style={{ display: "flex", justifyContent: "space-between", fontSize: 11, gap: 8 }}>
                                                    <span style={{ color: cr.ok ? "var(--mw-text-1)" : "var(--mw-text-3)" }}>
                                                        {cr.ok ? "✓ " : "✕ "}
                                                        {cr.label}
                                                    </span>
                                                    <span className="mw-mono" style={{ color: cr.ok ? "#4cc38a" : "var(--mw-text-3)" }}>
                                                        {cr.actual}
                                                    </span>
                                                </div>
                                            ))}
                                        </div>

                                        {liveVs.status === "OTHER_DTE" && liveVs.suggested_expiry ? (
                                            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, marginTop: 4 }}>
                                                <span className="mw-mono" style={{ fontSize: 11, color: "var(--mw-text-3)" }}>
                                                    Compatível em {fmtDateBr(liveVs.suggested_expiry)} ({liveVs.suggested_bdays} du)
                                                </span>
                                                <button
                                                    type="button"
                                                    className="mw-btn mw-btn-secondary"
                                                    onClick={() => onSelectExpiry && onSelectExpiry(liveVs.suggested_expiry)}
                                                >
                                                    Abrir venc. {fmtDateBr(liveVs.suggested_expiry).slice(0, 5)}
                                                </button>
                                            </div>
                                        ) : (
                                            liveVs.legs?.length > 0 && (
                                                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 6, marginTop: 4 }}>
                                                    <span className="mw-mono" style={{ fontSize: 11, color: "var(--mw-accent-ink)" }}>
                                                        Book R$ {fmtBrl(liveVs.debit)}/op · {(liveVs.legs || []).map((l) => `${l.action === "BUY" ? "+" : "-"}${l.ticker}`).join(" ")}
                                                    </span>
                                                    <div style={{ display: "inline-flex", gap: 6 }}>
                                                        {onSimulateSetup && (
                                                            <button
                                                                type="button"
                                                                className="mw-btn mw-btn-secondary"
                                                                onClick={() => onSimulateSetup(`VS:${liveVs.id}`)}
                                                            >
                                                                Simular
                                                            </button>
                                                        )}
                                                        {onCopyOrder && sizing && formatOrderTicket && (
                                                            <button
                                                                type="button"
                                                                className="mw-btn mw-btn-secondary"
                                                                onClick={() => onCopyOrder(formatOrderTicket(liveVs, data.symbol, data.expiry, sizing), copyKey)}
                                                            >
                                                                {copiedKey === copyKey ? "Copiado" : "Copiar"}
                                                            </button>
                                                        )}
                                                        {onRegisterSetup && sizing && (
                                                            <button
                                                                type="button"
                                                                className="mw-btn mw-btn-secondary"
                                                                style={{
                                                                    borderColor: cap?.blocked ? "rgba(229, 72, 77, 0.35)" : "rgba(76, 195, 138, 0.45)",
                                                                    color: cap?.blocked ? "var(--mw-text-2)" : "#4cc38a",
                                                                }}
                                                                onClick={() =>
                                                                    onRegisterSetup(
                                                                        {
                                                                            key: liveVs.id,
                                                                            setupId: liveVs.id,
                                                                            symbol: data.symbol,
                                                                            expiry: data.expiry,
                                                                            bdays: data.bdays,
                                                                            spotEntry: data.spot,
                                                                            ivEntry: data.atm_iv,
                                                                            vrpEntry: data.vrp,
                                                                            ivRankEntry: data.iv_rank60,
                                                                            dataSource: data.data_source,
                                                                            bookStatus: liveVs.book_status,
                                                                            bookExecutable: liveVs.book_executable,
                                                                            bookReason: liveVs.book_reason,
                                                                            netMid: liveVs.net_mid,
                                                                            spreadCostUnit: liveVs.spread_cost_unit,
                                                                            name: liveVs.name,
                                                                            unit: "DEBIT",
                                                                            net: liveVs.debit,
                                                                            tpTargetDebit: liveVs.tp_target_debit,
                                                                            slTargetDebit: liveVs.sl_target_debit,
                                                                            exitDeadlineDate: liveVs.exit_deadline_date,
                                                                            exitRule: liveVs.exit_rule,
                                                                            legs: liveVs.legs,
                                                                        },
                                                                        sizing.lot
                                                                    )
                                                                }
                                                            >
                                                                + {activeMode} ({fmtInt(sizing.lot)})
                                                            </button>
                                                        )}
                                                    </div>
                                                </div>
                                            )
                                        )}
                                    </div>
                                )}
                            </article>
                        );
                    })}
                </div>
            </section>

            {/* Bloco 3: Caminhos Descartados no Walk-Forward */}
            {curvesData?.discarded_notes?.length > 0 && (
                <section className="mw-card" style={{ padding: "12px 16px", display: "flex", flexDirection: "column", gap: 8 }}>
                    <div style={{ fontSize: 13, fontWeight: 600, color: "var(--mw-text-1)" }}>
                        Modelos testados e mantidos fora do disparo automático
                    </div>
                    <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: 8 }}>
                        {curvesData.discarded_notes.map((dn) => (
                            <div
                                key={dn.name}
                                style={{
                                    padding: "8px 10px",
                                    borderRadius: 6,
                                    background: "var(--mw-chrome)",
                                    border: "1px solid var(--mw-hairline)",
                                    fontSize: 11.5,
                                    color: "var(--mw-text-2)",
                                }}
                            >
                                <div style={{ fontWeight: 600, color: "#d4a259", marginBottom: 2 }}>{dn.name}</div>
                                <div style={{ color: "var(--mw-text-3)", lineHeight: 1.4 }}>{dn.reason}</div>
                            </div>
                        ))}
                    </div>
                </section>
            )}
        </div>
    );
}
