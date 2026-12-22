import React from "react";
import { combinedOpsDay } from "../utils/combinedOps.js";

const fmt = (v, dec = 0) => Number(v || 0).toLocaleString("pt-BR", { minimumFractionDigits: dec, maximumFractionDigits: dec });
const brlTxt = (v) => `${v >= 0 ? "+" : "−"}R$ ${fmt(Math.abs(v), 0)}`;

export default function CombinedOpsDayCard({ winLedger, wdoLedger, winBars, wdoBars }) {
    const d = combinedOpsDay(winLedger, wdoLedger, winBars, wdoBars);
    const isPos = d.totalBrl >= 0;
    const col = isPos ? "#4cc38a" : "#e5484d";

    const w = 900, h = 84, padL = 14, padR = 76, padT = 10, padB = 16;
    const plotW = w - padL - padR, plotH = h - padT - padB;
    let minV = 0, maxV = 0;
    d.points.forEach((p) => { minV = Math.min(minV, p.brl); maxV = Math.max(maxV, p.brl); });
    const span = Math.max(100, maxV - minV);
    minV -= span * 0.12;
    maxV += span * 0.12;
    const rng = Math.max(1e-6, maxV - minV);
    const toX = (i) => padL + (i / Math.max(1, d.points.length - 1)) * plotW;
    const toY = (v) => padT + plotH - ((v - minV) / rng) * plotH;
    const yZero = toY(0);
    const poly = d.points.map((p, i) => `${toX(i).toFixed(1)},${toY(p.brl).toFixed(1)}`).join(" ");
    const area = `${toX(0).toFixed(1)},${yZero.toFixed(1)} ${poly} ${toX(d.points.length - 1).toFixed(1)},${yZero.toFixed(1)}`;

    return (
        <div className="mw-card" data-testid="combined-ops-card"
            style={{ borderLeft: `2px solid ${col}`, padding: "14px 20px", display: "flex", flexDirection: "column", gap: 10 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 12 }}>
                <div style={{ display: "flex", alignItems: "baseline", gap: 12, flexWrap: "wrap" }}>
                    <span style={{ fontSize: 14, fontWeight: 600, color: "var(--mw-text-1)" }}>Carteira combinada do dia</span>
                    <span className="mw-mono" style={{ fontSize: 12, color: "var(--mw-text-3)" }}>
                        WIN Estratégias 1 e 2 + WDO Estratégia 1 · 1 contrato · antes de custos
                    </span>
                </div>
                <div className="mw-mono" style={{ display: "flex", alignItems: "center", gap: 16, fontSize: 12, flexWrap: "wrap" }}>
                    <span style={{ color: "var(--mw-text-3)" }}>
                        WIN <strong style={{ color: d.winBrl >= 0 ? "var(--mw-accent-ink)" : "var(--mw-neg)", fontWeight: 500 }}>{brlTxt(d.winBrl)}</strong>
                    </span>
                    <span style={{ color: "var(--mw-text-3)" }}>
                        WDO <strong style={{ color: d.wdoBrl >= 0 ? "var(--mw-flip)" : "var(--mw-neg)", fontWeight: 500 }}>{brlTxt(d.wdoBrl)}</strong>
                    </span>
                    <span data-testid="combined-ops-total" style={{
                        color: col, fontSize: 13, fontWeight: 600,
                        background: isPos ? "var(--mw-pos-bg)" : "var(--mw-neg-bg)",
                        padding: "4px 10px", borderRadius: 6,
                        border: `1px solid ${isPos ? "rgba(76, 195, 138, 0.28)" : "rgba(229, 72, 77, 0.28)"}`, whiteSpace: "nowrap",
                    }}>
                        {brlTxt(d.totalBrl)}
                        <span style={{ color: "var(--mw-text-2)", fontWeight: 400, marginLeft: 8, fontSize: 11.5 }}>
                            {d.count} ops{d.open ? ` (${d.open} aberta${d.open > 1 ? "s" : ""})` : ""}
                            {d.profitFactor !== null ? ` · PF ${fmt(d.profitFactor, 2)}x` : ""} · DD −R$ {fmt(d.maxDdBrl, 0)}
                        </span>
                    </span>
                </div>
            </div>
            <svg viewBox={`0 0 ${w} ${h}`} style={{ width: "100%", height: "auto", display: "block", background: "var(--mw-bg)", borderRadius: 8, border: "1px solid var(--mw-hairline)" }}>
                <line x1={padL} y1={yZero} x2={padL + plotW} y2={yZero} stroke="rgba(238,240,245,0.12)" strokeWidth="1" strokeDasharray="3,3" />
                <polygon points={area} fill={col} fillOpacity="0.12" />
                <polyline fill="none" stroke={col} strokeWidth="2" points={poly} />
                {d.points.map((p, i) => (
                    <circle key={`comb-${i}`} cx={toX(i)} cy={toY(p.brl)} r={i === d.points.length - 1 ? "3.8" : "2.8"}
                        fill={i === 0 ? "#848da2" : p.asset === "WIN" ? "#38bdf8" : "#d4a259"} stroke="#0e1118" strokeWidth="1">
                        <title>{i === 0 ? "09:00 · início" : `${p.time} · ${p.asset} ${p.label}${p.open ? " (aberta)" : ""} → acumulado ${brlTxt(p.brl)}`}</title>
                    </circle>
                ))}
                <text x={padL + plotW + 8} y={toY(d.totalBrl) + 3.5} fill={col} fontSize="10.5" fontWeight="600" fontFamily="var(--mono)">
                    {brlTxt(d.totalBrl)}
                </text>
            </svg>
        </div>
    );
}
