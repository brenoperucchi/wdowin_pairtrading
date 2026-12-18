import React, { useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { opsCapital } from "../utils/opsLedger.js";
import { anchorMiddle } from "../utils/anchorMiddle.js";

/** Liga a medição ao elemento: refaz no scroll (inclusive de contêineres), no resize e quando o elemento muda de tamanho. */
function followAnchor(el, setTop) {
    let raf = 0;
    const place = () => {
        raf = 0;
        const v = anchorMiddle(el.getBoundingClientRect(), window.innerHeight);
        setTop((prev) => (v === null || (prev !== null && Math.abs(prev - v) < 0.5) ? prev : v));
    };
    const schedule = () => { if (!raf) raf = window.requestAnimationFrame(place); };
    place();
    window.addEventListener("scroll", schedule, { passive: true, capture: true });
    window.addEventListener("resize", schedule);
    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(schedule) : null;
    if (ro) ro.observe(el);
    return () => {
        if (raf) window.cancelAnimationFrame(raf);
        window.removeEventListener("scroll", schedule, { capture: true });
        window.removeEventListener("resize", schedule);
        if (ro) ro.disconnect();
    };
}

function useAnchorMiddle(anchorRef) {
    const [top, setTop] = useState(null);
    const bound = useRef({ el: null, off: null });
    // o gráfico pode montar depois da gaveta (carregamento) ou ser trocado: confere o elemento a cada renderização
    useLayoutEffect(() => {
        const el = (typeof window !== "undefined" && anchorRef?.current) || null;
        if (el === bound.current.el) return;
        if (bound.current.off) bound.current.off();
        bound.current = { el, off: el ? followAnchor(el, setTop) : null };
    });
    useLayoutEffect(() => () => { if (bound.current.off) bound.current.off(); }, []);
    return top;
}

const fmt = (v, dec = 0) => Number(v || 0).toLocaleString("pt-BR", { minimumFractionDigits: dec, maximumFractionDigits: dec });
const brlTxt = (v) => `${v >= 0 ? "+" : "−"}R$ ${fmt(Math.abs(v), 0)}`;
const ptsTxt = (v, dec) => `${v >= 0 ? "+" : "−"}${fmt(Math.abs(v), dec)}p`;

/**
 * Capital do dia em gaveta presa na borda direita do navegador (a aba fica na margem da página, fora do gráfico, na
 * altura do meio do gráfico: `anchorRef`).
 * Renderizada em portal (`container`, padrão document.body): o cartão do gráfico tem transform da animação de entrada,
 * que prenderia um position: fixed dentro dele. Em tela cheia o container é o próprio elemento da tela cheia.
 * Tudo vem das operações do motor único (core/div_ops_ledger.py) na saída escolhida, as mesmas desenhadas no gráfico.
 */
export default function OpsCapitalDrawer({ open, onToggle, asset, ops, bars, exitLabel, container, anchorRef }) {
    const [contracts, setContracts] = useState(1);
    const tabTop = useAnchorMiddle(anchorRef);
    const dec = asset === "WDO" ? 1 : 0;
    const c = opsCapital(ops || [], bars || [], asset, contracts);
    const col = c.totalBrl >= 0 ? "var(--mw-pos)" : "var(--mw-neg)";

    // curva de capital
    const w = 300;
    const h = 120;
    const padL = 8;
    const padR = 40;
    const padT = 10;
    const padB = 18;
    const vals = c.points.map((p) => p.brl);
    const lo = Math.min(0, ...vals);
    const hi = Math.max(0, ...vals);
    const span = hi - lo || 1;
    const X = (i) => padL + (c.points.length > 1 ? (i / (c.points.length - 1)) * (w - padL - padR) : 0);
    const Y = (v) => padT + (1 - (v - lo) / span) * (h - padT - padB);
    const line = c.points.map((p, i) => `${X(i)},${Y(p.brl)}`).join(" ");

    const target = container || (typeof document !== "undefined" ? document.body : null);
    if (!target) return null;
    return createPortal((
        <>
            <button
                type="button"
                data-testid="ops-capital-tab"
                onClick={onToggle}
                aria-expanded={open}
                title={open ? "Fechar as negociações do dia" : "Abrir as negociações do dia"}
                className="mw-mono"
                style={{
                    position: "fixed",
                    top: tabTop ?? "50%",
                    right: open ? 332 : 0,
                    transform: "translateY(-50%)",
                    zIndex: 1101,
                    width: 22,
                    padding: "10px 0",
                    border: "none",
                    borderRadius: "6px 0 0 6px",
                    // cor de destaque: a aba tem que parecer um botão, não a margem da página (no claro sumia no creme)
                    background: "var(--mw-accent)",
                    color: "var(--mw-accent-on)",
                    boxShadow: "-2px 0 8px rgba(0,0,0,0.18)",
                    fontWeight: 600,
                    cursor: "pointer",
                    display: "flex",
                    flexDirection: "column",
                    alignItems: "center",
                    gap: 6,
                    transition: "right 180ms ease",
                }}
            >
                <span style={{ fontSize: 11 }}>{open ? "›" : "‹"}</span>
                <span style={{ writingMode: "vertical-rl", transform: "rotate(180deg)", fontSize: 10.5, whiteSpace: "nowrap", letterSpacing: 0.3 }}>
                    Negociações
                </span>
            </button>

            <aside
                data-testid="ops-capital-drawer"
                aria-hidden={!open}
                style={{
                    position: "fixed",
                    top: 0,
                    right: 0,
                    bottom: 0,
                    width: 332,
                    zIndex: 1100,
                    transform: open ? "translateX(0)" : "translateX(100%)",
                    transition: "transform 180ms ease",
                    background: "var(--mw-card)",
                    borderLeft: "1px solid var(--mw-hairline)",
                    boxShadow: open ? "-8px 0 24px rgba(0,0,0,0.25)" : "none",
                    padding: "12px 14px",
                    boxSizing: "border-box",
                    display: "flex",
                    flexDirection: "column",
                    gap: 10,
                    overflow: "hidden",
                }}
            >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                    <div>
                        <div style={{ fontSize: 13, fontWeight: 600, color: "var(--mw-text-1)" }}>Capital do dia · {asset}</div>
                        <div className="mw-mono" style={{ fontSize: 10, color: "var(--mw-text-3)" }}>{exitLabel} · antes de custos</div>
                    </div>
                    <div style={{ display: "flex", gap: 4 }}>
                        {[1, 5, 10].map((n) => (
                            <button key={n} type="button" className="mw-btn mw-mono" data-active={contracts === n ? "true" : "false"}
                                onClick={() => setContracts(n)} style={{ height: 24, padding: "0 7px", fontSize: 11 }}>
                                {n}c
                            </button>
                        ))}
                    </div>
                </div>

                <div style={{ display: "grid", gridTemplateColumns: "1.35fr 1fr 0.95fr", gap: 6 }}>
                    {[
                        ["Saldo", brlTxt(c.totalBrl), col, ptsTxt(c.totalPts, dec)],
                        ["Ganho/perda", c.profitFactor === null ? "—" : `${fmt(c.profitFactor, 2)}x`,
                            c.profitFactor === null || c.profitFactor >= 1 ? "var(--mw-pos)" : "var(--mw-neg)", `${c.count} op`],
                        ["DD máx", `−R$ ${fmt(c.maxDdBrl, 0)}`, "var(--mw-neg)", ""],
                    ].map(([lbl, val, color, sub]) => (
                        <div key={lbl} style={{ background: "var(--mw-bg)", border: "1px solid var(--mw-hairline)", borderRadius: 6, padding: "6px 8px" }}>
                            <div style={{ fontSize: 10, color: "var(--mw-text-3)" }}>{lbl}</div>
                            <div className="mw-mono" style={{ fontSize: 13, fontWeight: 600, color, whiteSpace: "nowrap" }}>
                                {val}
                                {sub && <span style={{ fontSize: 10, color: "var(--mw-text-3)", fontWeight: 400, marginLeft: 4 }}>({sub})</span>}
                            </div>
                        </div>
                    ))}
                </div>

                <svg viewBox={`0 0 ${w} ${h}`} style={{ width: "100%", height: "auto", display: "block", background: "var(--mw-bg)", borderRadius: 8, border: "1px solid var(--mw-hairline)" }}>
                    <line x1={padL} y1={Y(0)} x2={w - padR} y2={Y(0)} stroke="var(--mw-text-3)" strokeOpacity="0.35" strokeDasharray="3,3" />
                    <text x={w - padR + 4} y={Y(0) + 3} fill="var(--mw-text-3)" fontSize="8.5" fontFamily="var(--mono)">R$ 0</text>
                    {c.points.length > 1 && <polyline points={line} fill="none" stroke={col} strokeWidth="2" />}
                    {c.points.map((p, i) => (
                        <circle key={i} cx={X(i)} cy={Y(p.brl)} r={i === c.points.length - 1 ? 4 : 3}
                            fill={p.win === null ? "var(--mw-accent)" : p.win ? "var(--mw-pos)" : "var(--mw-neg)"} stroke="var(--mw-bg)" strokeWidth="1" />
                    ))}
                    {c.points.length > 1 && (
                        <text x={w - padR + 4} y={Y(c.totalBrl) + 3} fill={col} fontSize="9" fontWeight="600" fontFamily="var(--mono)">{brlTxt(c.totalBrl)}</text>
                    )}
                    <text x={padL} y={h - 5} fill="var(--mw-text-3)" fontSize="8.5" fontFamily="var(--mono)">09:00</text>
                    {c.points.length > 1 && (
                        <text x={w - padR} y={h - 5} fill="var(--mw-text-3)" fontSize="8.5" fontFamily="var(--mono)" textAnchor="end">{c.points[c.points.length - 1].time}</text>
                    )}
                </svg>

                <div style={{ display: "flex", flexDirection: "column", gap: 5, overflowY: "auto", borderTop: "1px solid var(--mw-hairline)", paddingTop: 8, minHeight: 0 }}>
                    {c.rows.length === 0 ? (
                        <div className="mw-mono" style={{ fontSize: 11, color: "var(--mw-text-3)", textAlign: "center", padding: "12px 0" }}>
                            Nenhuma operação neste pregão.
                        </div>
                    ) : [...c.rows].reverse().map((r) => (
                        <div key={`${r.label}-${r.entryTime}`} className="mw-mono" data-testid="ops-capital-row"
                            style={{ display: "flex", justifyContent: "space-between", alignItems: "center", fontSize: 10.5, padding: "5px 8px", borderRadius: 6, background: "var(--mw-bg)", border: "1px solid var(--mw-hairline)", gap: 8 }}>
                            <div style={{ display: "flex", alignItems: "center", gap: 6, whiteSpace: "nowrap" }}>
                                <span style={{ color: "var(--mw-text-2)", fontWeight: 500 }}>{r.entryTime}</span>
                                <span style={{ color: r.side > 0 ? "var(--mw-pos)" : "var(--mw-neg)", fontWeight: 600 }}>{r.side > 0 ? "▲" : "▼"} {r.label}</span>
                                <span style={{ color: "var(--mw-text-3)" }}>@{fmt(r.entryPrice, dec)}</span>
                            </div>
                            <span style={{ fontWeight: 600, whiteSpace: "nowrap", color: r.open ? "var(--mw-flip)" : (r.pts >= 0 ? "var(--mw-pos)" : "var(--mw-neg)") }}>
                                {brlTxt(r.brl)} ({ptsTxt(r.pts, dec)}){r.open ? " · aberta" : ""}
                            </span>
                        </div>
                    ))}
                </div>
            </aside>
        </>
    ), target);
}
