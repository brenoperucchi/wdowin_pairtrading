import React, { useState, useEffect, useCallback } from "react";

function fmtNum(v, decimals = 0, forceSign = false) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
    const n = Number(v);
    const s = n.toLocaleString("pt-BR", {
        minimumFractionDigits: decimals,
        maximumFractionDigits: decimals,
    });
    return forceSign && n > 0 ? `+${s}` : s;
}

function fmtGex(v, asset) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
    const n = Number(v);
    if (asset === "WIN") return `${(n / 1e9).toFixed(2)}B`;
    return `${(n / 1e6).toFixed(1)}M`;
}

function GexCurveSvg({ asset, curveSeries = [], v1 = {}, v2 = {}, spot = 0 }) {
    if (!Array.isArray(curveSeries) || curveSeries.length < 2) {
        return (
            <div style={{ padding: 20, textAlign: "center", fontSize: 12, color: "var(--mw-text-3)" }}>
                Curva indisponível para {asset}.
            </div>
        );
    }

    const width = 580;
    const height = 220;
    const padL = 52;
    const padR = 16;
    const padT = 18;
    const padB = 28;
    const plotW = width - padL - padR;
    const plotH = height - padT - padB;
    const dec = asset === "WDO" ? 1 : 0;

    const prices = curveSeries.map((pt) => Number(pt.price || 0));
    const minP = Math.min(...prices);
    const maxP = Math.max(...prices);
    const pSpan = Math.max(1e-6, maxP - minP);

    const gexValues = [];
    curveSeries.forEach((pt) => {
        if (pt.gex_v2 !== null && pt.gex_v2 !== undefined) gexValues.push(Number(pt.gex_v2));
        if (pt.gex_v1 !== null && pt.gex_v1 !== undefined) gexValues.push(Number(pt.gex_v1));
    });
    let minG = Math.min(0, ...gexValues);
    let maxG = Math.max(0, ...gexValues);
    if (maxG - minG < 1e-6) {
        maxG += 1;
        minG -= 1;
    }
    const gPad = (maxG - minG) * 0.1;
    minG -= gPad;
    maxG += gPad;
    const gSpan = maxG - minG;

    const toX = (p) => padL + ((Number(p) - minP) / pSpan) * plotW;
    const toY = (g) => padT + plotH - ((Number(g) - minG) / gSpan) * plotH;
    const yZero = toY(0);

    const v2Pts = curveSeries
        .filter((pt) => pt.gex_v2 !== null && pt.gex_v2 !== undefined)
        .map((pt) => `${toX(pt.price).toFixed(1)},${toY(pt.gex_v2).toFixed(1)}`)
        .join(" ");
    const v1Pts = curveSeries
        .filter((pt) => pt.gex_v1 !== null && pt.gex_v1 !== undefined)
        .map((pt) => `${toX(pt.price).toFixed(1)},${toY(pt.gex_v1).toFixed(1)}`)
        .join(" ");

    const markers = [
        { label: "Spot", val: spot, color: "#e2e8f0", dash: "2,2" },
        { label: "Flip v1", val: v1.gamma_flip, color: "#f59e0b", dash: "4,3" },
        { label: "Flip v2", val: v2.gamma_flip, color: "#38bdf8", dash: "" },
        { label: "Max v2", val: v2.max_gamma, color: "#4cc38a", dash: "3,3" },
        { label: "Min v2", val: v2.min_gamma, color: "#e5484d", dash: "3,3" },
    ].filter((m) => m.val !== null && m.val !== undefined && Number(m.val) >= minP && Number(m.val) <= maxP);

    return (
        <div style={{ background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)", borderRadius: 8, padding: "10px 12px" }}>
            <div className="mw-mono" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8, marginBottom: 6, fontSize: 11 }}>
                <span style={{ fontWeight: 600, color: "var(--mw-text-1)" }}>
                    Perfil de Gamma ({asset} · {asset === "WIN" ? "Bi" : "Mi"})
                </span>
                <div style={{ display: "flex", alignItems: "center", gap: 12, color: "var(--mw-text-3)" }}>
                    <span>
                        <span style={{ display: "inline-block", width: 12, height: 2, background: "#38bdf8", verticalAlign: "middle", marginRight: 4 }} />
                        v2 (Cadeia Inteira)
                    </span>
                    <span>
                        <span style={{ display: "inline-block", width: 12, height: 0, borderTop: "2px dashed #f59e0b", verticalAlign: "middle", marginRight: 4 }} />
                        v1 (Janela Local)
                    </span>
                </div>
            </div>
            <svg viewBox={`0 0 ${width} ${height}`} style={{ width: "100%", height: "auto", display: "block" }}>
                <line x1={padL} y1={yZero} x2={width - padR} y2={yZero} stroke="#334155" strokeWidth="1" />
                {markers.map((m, idx) => {
                    const xm = toX(m.val);
                    return (
                        <g key={`${m.label}-${idx}`}>
                            <line
                                x1={xm}
                                y1={padT}
                                x2={xm}
                                y2={height - padB}
                                stroke={m.color}
                                strokeWidth="1.2"
                                strokeDasharray={m.dash || undefined}
                                opacity="0.82"
                            />
                            <text
                                x={xm}
                                y={padT + 9 + (idx % 2) * 10}
                                fill={m.color}
                                fontSize="8.5"
                                fontFamily="IBM Plex Mono, monospace"
                                textAnchor="middle"
                            >
                                {m.label}
                            </text>
                        </g>
                    );
                })}
                {v1Pts && (
                    <polyline
                        fill="none"
                        stroke="#f59e0b"
                        strokeWidth="1.6"
                        strokeDasharray="5,3"
                        points={v1Pts}
                    />
                )}
                {v2Pts && (
                    <polyline
                        fill="none"
                        stroke="#38bdf8"
                        strokeWidth="2.1"
                        points={v2Pts}
                    />
                )}
                <text x={4} y={yZero + 3} fill="#94a3b8" fontSize="9" fontFamily="IBM Plex Mono, monospace">0</text>
                <text x={4} y={padT + 8} fill="#4cc38a" fontSize="9" fontFamily="IBM Plex Mono, monospace">
                    +{fmtNum(maxG, 1)}
                </text>
                <text x={4} y={height - padB} fill="#e5484d" fontSize="9" fontFamily="IBM Plex Mono, monospace">
                    {fmtNum(minG, 1)}
                </text>
                <text x={padL} y={height - 6} fill="#64748b" fontSize="9" fontFamily="IBM Plex Mono, monospace">
                    {fmtNum(minP, dec)}
                </text>
                <text x={padL + plotW / 2} y={height - 6} fill="#94a3b8" fontSize="9" fontFamily="IBM Plex Mono, monospace" textAnchor="middle">
                    Spot {fmtNum(spot, dec)}
                </text>
                <text x={width - padR} y={height - 6} fill="#64748b" fontSize="9" fontFamily="IBM Plex Mono, monospace" textAnchor="end">
                    {fmtNum(maxP, dec)}
                </text>
            </svg>
        </div>
    );
}

function AssetCompareCard({ title, data, asset }) {
    if (!data || !data.ok) {
        return (
            <div className="mw-card" style={{ padding: 16, color: "var(--mw-neg)" }}>
                {title}: {data?.error || "Dados indisponíveis"}
            </div>
        );
    }

    const v1 = data.v1 || {};
    const v2 = data.v2 || {};
    const dec = asset === "WDO" ? 1 : 0;
    const spotVal = asset === "WIN" ? data.spot_win : data.spot_wdo;

    return (
        <div className="mw-card" style={{ padding: "14px 16px", display: "flex", flexDirection: "column", gap: 12 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8, borderBottom: "1px solid var(--mw-hairline)", paddingBottom: 8 }}>
                <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                    <span className="mw-mono" style={{
                        fontSize: 12, fontWeight: 600, padding: "2px 8px", borderRadius: 6,
                        background: "var(--mw-accent-soft)", border: "1px solid var(--mw-accent-border)", color: "var(--mw-accent-ink)",
                    }}>
                        {asset}
                    </span>
                    <span style={{ fontSize: 14, fontWeight: 600, color: "var(--mw-text-1)" }}>{title}</span>
                    {asset === "WDO" && data.iv_is_default && (
                        <span className="mw-mono" style={{
                            fontSize: 10.5, padding: "2px 8px", borderRadius: 5,
                            background: "rgba(212, 162, 89, 0.14)", border: "1px solid rgba(212, 162, 89, 0.35)", color: "#d4a259",
                        }}>
                            {data.iv_label || "IV padrão 12%"}
                        </span>
                    )}
                </div>
                <span className="mw-mono" style={{ fontSize: 11.5, color: "var(--mw-text-2)" }}>
                    Spot {fmtNum(spotVal, dec)}
                    {asset === "WIN" && data.spot_ibov ? ` · IBOV ${fmtNum(data.spot_ibov, 0)} → Fwd ${fmtNum(data.forward_ibov, 0)} (DI ${fmtNum(data.r_di_pct, 2)}%)` : ""}
                </span>
            </div>

            <div style={{ overflowX: "auto" }}>
                <table className="mw-mono" style={{ width: "100%", borderCollapse: "collapse", fontSize: 11.5 }}>
                    <thead>
                        <tr style={{ color: "var(--mw-text-3)", borderBottom: "1px solid var(--mw-hairline)", textAlign: "right" }}>
                            <th style={{ textAlign: "left", padding: "5px 6px" }}>Métrica</th>
                            <th style={{ padding: "5px 6px" }}>Motor v1 (Publicado)</th>
                            <th style={{ padding: "5px 6px", color: "#38bdf8" }}>Motor v2 (Padrão Mercado)</th>
                            <th style={{ padding: "5px 6px" }}>Diferença / Nota</th>
                        </tr>
                    </thead>
                    <tbody>
                        <tr style={{ borderBottom: "1px solid rgba(255,255,255,0.05)", textAlign: "right" }}>
                            <td style={{ textAlign: "left", padding: "6px", color: "var(--mw-text-2)" }}>Gamma Flip</td>
                            <td style={{ padding: "6px", color: "#f59e0b", fontWeight: 600 }}>{fmtNum(v1.gamma_flip, dec)}</td>
                            <td style={{ padding: "6px", color: "#38bdf8", fontWeight: 700 }}>{fmtNum(v2.gamma_flip, dec)}</td>
                            <td style={{ padding: "6px", color: (v2.flip_diff_pts || 0) < 0 ? "#4cc38a" : "#d4a259" }}>
                                {fmtNum(v2.flip_diff_pts, dec, true)} pts
                                {asset === "WIN" && v2.gamma_flip_45d ? ` · ≤45d: ${fmtNum(v2.gamma_flip_45d, 0)}` : ""}
                            </td>
                        </tr>
                        <tr style={{ borderBottom: "1px solid rgba(255,255,255,0.05)", textAlign: "right" }}>
                            <td style={{ textAlign: "left", padding: "6px", color: "var(--mw-text-2)" }}>MaxGamma</td>
                            <td style={{ padding: "6px" }}>
                                {fmtNum(v1.max_gamma, dec)}
                                {v1.max_gamma_edge_artifact && (
                                    <span style={{
                                        marginLeft: 6, fontSize: 9.5, padding: "1px 5px", borderRadius: 4,
                                        background: "rgba(229, 72, 77, 0.16)", color: "#e5484d", border: "1px solid rgba(229,72,77,0.35)",
                                    }}>
                                        Artefato borda
                                    </span>
                                )}
                            </td>
                            <td style={{ padding: "6px", color: "#4cc38a", fontWeight: 600 }}>{fmtNum(v2.max_gamma, dec)}</td>
                            <td style={{ padding: "6px", color: "var(--mw-text-3)" }}>
                                {asset === "WIN" ? "Varredura ±15% vs ±4,5%" : "Varredura ±12% vs ±4%"}
                            </td>
                        </tr>
                        <tr style={{ borderBottom: "1px solid rgba(255,255,255,0.05)", textAlign: "right" }}>
                            <td style={{ textAlign: "left", padding: "6px", color: "var(--mw-text-2)" }}>MinGamma</td>
                            <td style={{ padding: "6px" }}>{fmtNum(v1.min_gamma, dec)}</td>
                            <td style={{ padding: "6px", color: "#e5484d", fontWeight: 600 }}>{fmtNum(v2.min_gamma, dec)}</td>
                            <td style={{ padding: "6px", color: "var(--mw-text-3)" }}>Vale líquido de Gamma negativo</td>
                        </tr>
                        <tr style={{ borderBottom: "1px solid rgba(255,255,255,0.05)", textAlign: "right" }}>
                            <td style={{ textAlign: "left", padding: "6px", color: "var(--mw-text-2)" }}>IV / Prazo (DU)</td>
                            <td style={{ padding: "6px" }}>
                                {fmtNum(v1.iv_pct, 2)}% · {v1.du} DU
                                {asset === "WDO" && v1.expiry ? ` (${v1.expiry})` : ""}
                            </td>
                            <td style={{ padding: "6px", color: "#38bdf8" }}>
                                {fmtNum(v2.iv_pct, 2)}% · {v2.du_b3} DU B3
                                {asset === "WDO" && v2.expiry ? ` (${v2.expiry})` : ` (${data.front_expiry})`}
                            </td>
                            <td style={{ padding: "6px", color: "var(--mw-text-3)", fontSize: 10.5 }}>
                                {v2.iv_source || data.iv_label || ""}
                            </td>
                        </tr>
                        <tr style={{ textAlign: "right" }}>
                            <td style={{ textAlign: "left", padding: "6px", color: "var(--mw-text-2)" }}>Regime no Spot / Call-Put Wall</td>
                            <td style={{ padding: "6px", color: v1.regime === "POSITIVE_GAMMA" ? "#4cc38a" : "#e5484d" }}>{v1.regime}</td>
                            <td style={{ padding: "6px", color: v2.regime === "POSITIVE_GAMMA" ? "#4cc38a" : "#e5484d", fontWeight: 600 }}>{v2.regime}</td>
                            <td style={{ padding: "6px", color: "var(--mw-text-2)", fontSize: 10.5 }}>
                                {v2.call_wall ? `CallWall ${fmtNum(v2.call_wall.price, dec)}` : "—"} · {v2.put_wall ? `PutWall ${fmtNum(v2.put_wall.price, dec)}` : "—"}
                            </td>
                        </tr>
                    </tbody>
                </table>
            </div>

            <GexCurveSvg asset={asset} curveSeries={data.curve_series} v1={v1} v2={v2} spot={spotVal} />

            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
                <div style={{ background: "var(--mw-chrome)", borderRadius: 8, border: "1px solid var(--mw-hairline)", padding: "8px 10px" }}>
                    <div style={{ fontSize: 11, fontWeight: 600, color: "#f59e0b", marginBottom: 6 }}>Top Walls v1 (Janela Local)</div>
                    <table className="mw-mono" style={{ width: "100%", borderCollapse: "collapse", fontSize: 10.5 }}>
                        <tbody>
                            {(v1.top_walls || []).slice(0, 6).map((w, i) => (
                                <tr key={i} style={{ borderBottom: "1px solid rgba(255,255,255,0.04)", textAlign: "right" }}>
                                    <td style={{ textAlign: "left", padding: "3px 4px", color: w.gex >= 0 ? "#4cc38a" : "#e5484d" }}>{w.gex_side}</td>
                                    <td style={{ padding: "3px 4px", fontWeight: 600 }}>{fmtNum(w.price, dec)}</td>
                                    <td style={{ padding: "3px 4px", color: "var(--mw-text-3)" }}>({w.strike})</td>
                                    <td style={{ padding: "3px 4px", color: "var(--mw-text-2)" }}>{fmtGex(w.gex, asset)}</td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                </div>
                <div style={{ background: "var(--mw-chrome)", borderRadius: 8, border: "1px solid var(--mw-hairline)", padding: "8px 10px" }}>
                    <div style={{ fontSize: 11, fontWeight: 600, color: "#38bdf8", marginBottom: 6 }}>Top Walls v2 (Cadeia Inteira)</div>
                    <table className="mw-mono" style={{ width: "100%", borderCollapse: "collapse", fontSize: 10.5 }}>
                        <tbody>
                            {(v2.top_walls || []).slice(0, 6).map((w, i) => (
                                <tr key={i} style={{ borderBottom: "1px solid rgba(255,255,255,0.04)", textAlign: "right" }}>
                                    <td style={{ textAlign: "left", padding: "3px 4px", color: w.gex >= 0 ? "#4cc38a" : "#e5484d" }}>{w.gex_side}</td>
                                    <td style={{ padding: "3px 4px", fontWeight: 600 }}>{fmtNum(w.price, dec)}</td>
                                    <td style={{ padding: "3px 4px", color: "var(--mw-text-3)" }}>({w.strike})</td>
                                    <td style={{ padding: "3px 4px", color: "var(--mw-text-2)" }}>{fmtGex(w.gex, asset)}</td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                </div>
            </div>
        </div>
    );
}

export default function GexV2LabPanel({ apiBase = "", authFetch }) {
    const [payload, setPayload] = useState(null);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState("");

    const loadAudit = useCallback(async (force = false) => {
        setLoading(true);
        setError("");
        try {
            const url = `${apiBase}/api/gex-v2-audit${force ? "?force=1" : ""}`;
            const fn = authFetch || fetch;
            const res = await fn(url, { cache: "no-store" });
            const json = await res.json();
            if (!res.ok || !json?.ok) {
                throw new Error(json?.error || `HTTP ${res.status}`);
            }
            setPayload(json);
        } catch (err) {
            setError(err?.message || "Falha ao carregar auditoria GEX v2");
        } finally {
            setLoading(false);
        }
    }, [apiBase, authFetch]);

    useEffect(() => {
        loadAudit(false);
    }, [loadAudit]);

    const winData = payload?.WIN || {};
    const wdoData = payload?.WDO || {};
    const etfAudit = payload?.global_etf_audit || {};
    const conventions = payload?.conventions || [];

    return (
        <div className="rb-fade-up" style={{ display: "flex", flexDirection: "column", gap: 16 }}>
            {/* Banner Somente Local + Regra 5 */}
            <div className="mw-card" style={{
                padding: "12px 16px",
                borderLeft: "3px solid #38bdf8",
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                flexWrap: "wrap",
                gap: 12,
            }}>
                <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                        <span className="mw-mono" style={{
                            fontSize: 11, fontWeight: 700, padding: "2px 8px", borderRadius: 5,
                            background: "rgba(56, 189, 248, 0.14)", border: "1px solid rgba(56, 189, 248, 0.35)", color: "#38bdf8",
                        }}>
                            GEX v2 · SOMENTE LOCAL
                        </span>
                        <span style={{ fontSize: 14, fontWeight: 600, color: "var(--mw-text-1)" }}>
                            Laboratório Comparativo v1 vs v2 (G-1..G-7)
                        </span>
                    </div>
                    <span className="mw-mono" style={{ fontSize: 11.5, color: "var(--mw-text-3)" }}>
                        Regra 5: os robôs MT5 e Common\Files continuam lendo GEX v1 até validação em BT.
                        {payload?.csv_file ? ` · OI B3: ${payload.csv_file} (ref ${payload.ref_oi_date})` : ""}
                        {payload?.generated_at ? ` · Atualizado ${payload.generated_at}` : ""}
                    </span>
                </div>
                <button
                    type="button"
                    className="mw-btn mw-btn-primary"
                    disabled={loading}
                    onClick={() => loadAudit(true)}
                >
                    {loading ? "Calculando…" : "Recalcular agora"}
                </button>
            </div>

            {error && (
                <div className="mw-card" style={{ padding: 14, color: "var(--mw-neg)", border: "1px solid rgba(229,72,77,0.35)" }}>
                    Erro ao calcular GEX v2: {error}
                </div>
            )}

            {payload && (
                <>
                    {/* WIN vs WDO Lado a Lado */}
                    <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(520px, 1fr))", gap: 16 }}>
                        <AssetCompareCard title="Índice Futuro · IBOV/WIN" data={winData} asset="WIN" />
                        <AssetCompareCard title="Dólar Futuro · DOL/WDO" data={wdoData} asset="WDO" />
                    </div>

                    {/* Decomposição do Flip WIN + Amostras OTM IV + Sensibilidade WDO */}
                    <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(360px, 1fr))", gap: 16 }}>
                        <div className="mw-card" style={{ padding: "14px 16px" }}>
                            <div style={{ fontSize: 13.5, fontWeight: 600, color: "var(--mw-text-1)", marginBottom: 10 }}>
                                Decomposição do Gamma Flip WIN (v1 → v2)
                            </div>
                            <table className="mw-mono" style={{ width: "100%", borderCollapse: "collapse", fontSize: 11.5 }}>
                                <thead>
                                    <tr style={{ color: "var(--mw-text-3)", borderBottom: "1px solid var(--mw-hairline)", textAlign: "right" }}>
                                        <th style={{ textAlign: "left", padding: "5px 4px" }}>Etapa</th>
                                        <th style={{ padding: "5px 4px" }}>Flip</th>
                                        <th style={{ padding: "5px 4px" }}>Δ Efeito</th>
                                    </tr>
                                </thead>
                                <tbody>
                                    {(winData.flip_decomposition || []).map((row, idx) => (
                                        <tr key={idx} style={{ borderBottom: "1px solid rgba(255,255,255,0.04)", textAlign: "right" }}>
                                            <td style={{ textAlign: "left", padding: "6px 4px", color: idx === 3 ? "#38bdf8" : "var(--mw-text-2)" }}>
                                                {row.step}
                                            </td>
                                            <td style={{ padding: "6px 4px", fontWeight: 600 }}>{fmtNum(row.flip, 0)}</td>
                                            <td style={{ padding: "6px 4px", color: (row.delta_pts || 0) < 0 ? "#4cc38a" : (row.delta_pts || 0) > 0 ? "#d4a259" : "var(--mw-text-3)" }}>
                                                {idx === 0 ? "base" : `${fmtNum(row.delta_pts, 0, true)} pts`}
                                            </td>
                                        </tr>
                                    ))}
                                </tbody>
                            </table>
                        </div>

                        <div className="mw-card" style={{ padding: "14px 16px" }}>
                            <div style={{ fontSize: 13.5, fontWeight: 600, color: "var(--mw-text-1)", marginBottom: 10 }}>
                                WIN OTM Forward IV ({(winData.iv_samples || []).length} amostras) & WDO Sensibilidade
                            </div>
                            {(winData.iv_samples || []).length > 0 ? (
                                <div style={{ maxHeight: 190, overflowY: "auto", marginBottom: 10 }}>
                                    <table className="mw-mono" style={{ width: "100%", borderCollapse: "collapse", fontSize: 10.5 }}>
                                        <thead>
                                            <tr style={{ color: "var(--mw-text-3)", borderBottom: "1px solid var(--mw-hairline)", textAlign: "right" }}>
                                                <th style={{ textAlign: "left", padding: "4px" }}>Ticker</th>
                                                <th style={{ padding: "4px" }}>Tipo</th>
                                                <th style={{ padding: "4px" }}>Strike</th>
                                                <th style={{ padding: "4px" }}>Preço</th>
                                                <th style={{ padding: "4px" }}>OI</th>
                                                <th style={{ padding: "4px" }}>IV Fwd</th>
                                            </tr>
                                        </thead>
                                        <tbody>
                                            {winData.iv_samples.map((s, idx) => (
                                                <tr key={idx} style={{ borderBottom: "1px solid rgba(255,255,255,0.04)", textAlign: "right" }}>
                                                    <td style={{ textAlign: "left", padding: "3px 4px", color: s.is_otm ? "#38bdf8" : "var(--mw-text-3)" }}>
                                                        {s.ticker}{s.is_otm ? " · OTM" : ""}
                                                    </td>
                                                    <td style={{ padding: "3px 4px" }}>{s.type}</td>
                                                    <td style={{ padding: "3px 4px" }}>{fmtNum(s.strike, 0)}</td>
                                                    <td style={{ padding: "3px 4px" }}>{fmtNum(s.price, 2)}</td>
                                                    <td style={{ padding: "3px 4px" }}>{fmtNum(s.oi, 0)}</td>
                                                    <td style={{ padding: "3px 4px", fontWeight: 600 }}>{fmtNum(s.iv_pct, 2)}%</td>
                                                </tr>
                                            ))}
                                        </tbody>
                                    </table>
                                </div>
                            ) : (
                                <div className="mw-mono" style={{ fontSize: 11, color: "var(--mw-text-3)", marginBottom: 10 }}>
                                    Sem cotações ATM MT5 capturadas nesta consulta ({winData.v2?.iv_source}).
                                </div>
                            )}
                            <div style={{ fontSize: 11.5, fontWeight: 600, color: "#d4a259", marginBottom: 6 }}>
                                WDO · Sensibilidade do Gamma Flip por IV (padrão 12%)
                            </div>
                            <div className="mw-mono" style={{ display: "grid", gridTemplateColumns: "repeat(4, minmax(0, 1fr))", gap: 6, fontSize: 11 }}>
                                {(wdoData.iv_sensitivity || []).map((s) => (
                                    <div key={s.iv_pct} style={{
                                        background: "var(--mw-chrome)",
                                        border: s.iv_pct === 12 ? "1px solid rgba(56,189,248,0.45)" : "1px solid var(--mw-hairline)",
                                        borderRadius: 6,
                                        padding: "6px 8px",
                                    }}>
                                        <div style={{ color: s.iv_pct === 12 ? "#38bdf8" : "var(--mw-text-3)", fontSize: 10 }}>IV {s.iv_pct}%</div>
                                        <div style={{ fontWeight: 600, color: "var(--mw-text-1)" }}>Flip {fmtNum(s.gamma_flip, 1)}</div>
                                    </div>
                                ))}
                            </div>
                        </div>
                    </div>

                    {/* Auditoria Global ETFs (G-6) */}
                    <div className="mw-card" style={{ padding: "14px 16px" }}>
                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8, marginBottom: 10 }}>
                            <span style={{ fontSize: 13.5, fontWeight: 600, color: "var(--mw-text-1)" }}>
                                Auditoria Globais · CBOE / yfinance &amp; Ratios ETF→CFD (G-6)
                            </span>
                            <span className="mw-mono" style={{
                                fontSize: 11, padding: "2px 8px", borderRadius: 5,
                                background: "rgba(76, 195, 138, 0.14)", border: "1px solid rgba(76, 195, 138, 0.35)", color: "#4cc38a",
                            }}>
                                yfinance min_oi_for_default_iv = {etfAudit.yfinance_min_oi_for_default_iv || 100} (alinhado CBOE) · {etfAudit.alerts_count || 0} alerta(s)
                            </span>
                        </div>
                        <div style={{ overflowX: "auto" }}>
                            <table className="mw-mono" style={{ width: "100%", borderCollapse: "collapse", fontSize: 11 }}>
                                <thead>
                                    <tr style={{ color: "var(--mw-text-3)", borderBottom: "1px solid var(--mw-hairline)", textAlign: "right" }}>
                                        <th style={{ textAlign: "left", padding: "5px 6px" }}>Ativo</th>
                                        <th style={{ padding: "5px 6px" }}>ETF Spot</th>
                                        <th style={{ padding: "5px 6px" }}>Ratio</th>
                                        <th style={{ padding: "5px 6px" }}>CFD Spot</th>
                                        <th style={{ padding: "5px 6px" }}>MinGamma</th>
                                        <th style={{ padding: "5px 6px" }}>Flip</th>
                                        <th style={{ padding: "5px 6px" }}>MaxGamma</th>
                                        <th style={{ padding: "5px 6px" }}>Atualizado</th>
                                        <th style={{ textAlign: "left", padding: "5px 6px" }}>Status / Alertas</th>
                                    </tr>
                                </thead>
                                <tbody>
                                    {(etfAudit.items || []).map((it) => {
                                        const isAlert = it.status === "ALERTA";
                                        return (
                                            <tr key={it.symbol} style={{ borderBottom: "1px solid rgba(255,255,255,0.04)", textAlign: "right" }}>
                                                <td style={{ textAlign: "left", padding: "5px 6px", fontWeight: 600 }}>{it.symbol}</td>
                                                <td style={{ padding: "5px 6px" }}>{fmtNum(it.etf_spot, 2)}</td>
                                                <td style={{ padding: "5px 6px", color: "var(--mw-text-3)" }}>{fmtNum(it.ratio, 4)}</td>
                                                <td style={{ padding: "5px 6px" }}>{fmtNum(it.cfd_spot, 2)}</td>
                                                <td style={{ padding: "5px 6px", color: "#e5484d" }}>{fmtNum(it.min_gamma, 2)}</td>
                                                <td style={{ padding: "5px 6px", color: "#d4a259" }}>{fmtNum(it.gamma_flip, 2)}</td>
                                                <td style={{ padding: "5px 6px", color: "#4cc38a" }}>{fmtNum(it.max_gamma, 2)}</td>
                                                <td style={{ padding: "5px 6px", color: "var(--mw-text-3)", fontSize: 10 }}>{it.saved_at}</td>
                                                <td style={{ textAlign: "left", padding: "5px 6px", color: isAlert ? "#e5484d" : "#4cc38a", fontWeight: 600 }}>
                                                    {isAlert ? `ALERTA: ${(it.flags || []).join(", ")}` : "OK"}
                                                </td>
                                            </tr>
                                        );
                                    })}
                                </tbody>
                            </table>
                        </div>
                    </div>

                    {/* Convenções e Metodologia (G-7) */}
                    <div className="mw-card" style={{ padding: "14px 16px" }}>
                        <div style={{ fontSize: 13.5, fontWeight: 600, color: "var(--mw-text-1)", marginBottom: 10 }}>
                            Convenções e Metodologia GEX v2 (G-7)
                        </div>
                        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(300px, 1fr))", gap: 10 }}>
                            {conventions.map((c) => (
                                <div key={c.id} style={{ background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)", borderRadius: 8, padding: "10px 12px" }}>
                                    <div style={{ fontSize: 12, fontWeight: 600, color: "var(--mw-accent-ink)", marginBottom: 4 }}>
                                        {c.id} · {c.title}
                                    </div>
                                    <div style={{ fontSize: 11.5, color: "var(--mw-text-2)", lineHeight: 1.5 }}>{c.detail}</div>
                                </div>
                            ))}
                        </div>
                    </div>
                </>
            )}
        </div>
    );
}
