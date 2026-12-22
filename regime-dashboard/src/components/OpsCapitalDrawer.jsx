import React, { useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { EXIT_REASON_TXT, opsCapitalDay, opsExitsFor } from "../utils/opsLedger.js";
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
const shortName = (label) => `E${String(label || "").replace(/\D+/g, "") || "?"}`;
const DRAWER_W = 356;

/**
 * Capital do dia em gaveta presa na borda direita do navegador (a aba fica na margem da página, fora do gráfico, na
 * altura do meio do gráfico: `anchorRef`).
 * Renderizada em portal (`container`, padrão document.body): o cartão do gráfico tem transform da animação de entrada,
 * que prenderia um position: fixed dentro dele. Em tela cheia o container é o próprio elemento da tela cheia.
 * Tudo vem do registro do motor único (core/div_ops_ledger.py), as mesmas operações desenhadas no gráfico. Começa com
 * todas as estratégias juntas e deixa escolher uma só (pedido do Breno, 18/12/2026); cada operação traz MFE e MAE.
 */
/** Conteúdo do capital do dia (escolha de estratégia, contratos, curva e lista), usado na gaveta e na coluna lateral. */
function OpsCapitalBody({ asset, ledger, bars, header = null }) {
    const [contracts, setContracts] = useState(1);
    const [choice, setChoice] = useState("todas");
    const [order, setOrder] = useState("desc");
    const dec = asset === "WDO" ? 1 : 0;
    const exits = opsExitsFor(asset);
    const pick = exits.some((x) => x.id === choice) ? choice : "todas";
    const c = opsCapitalDay(ledger, bars || [], asset, contracts, pick, order);
    const col = c.totalBrl >= 0 ? "var(--mw-pos)" : "var(--mw-neg)";
    const pickLabel = pick === "todas" ? (exits.length > 1 ? "Todas as estratégias" : exits[0].label)
        : (exits.find((x) => x.id === pick) || {}).label;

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
    const cardStyle = { background: "var(--mw-bg)", border: "1px solid var(--mw-hairline)", borderRadius: 6, padding: "6px 8px" };

    return (
        <>
                {/* leitura do fluxo (janela Smart Money e agressão da sessão), acima do capital; sem operações */}
                {header}
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                    <div>
                        <div style={{ fontSize: 13, fontWeight: 600, color: "var(--mw-text-1)" }}>Capital do dia · {asset}</div>
                        <div className="mw-mono" style={{ fontSize: 10, color: "var(--mw-text-3)" }}>{pickLabel} · antes de custos</div>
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

                {exits.length > 1 && (
                    <div className="mw-track" role="group" aria-label="Estratégia do capital do dia" data-testid="ops-capital-choice"
                        style={{ alignSelf: "flex-start" }}>
                        {[{ id: "todas", label: "Todas" }, ...exits].map((x) => (
                            <button key={x.id} type="button" className="mw-btn" data-active={pick === x.id ? "true" : "false"}
                                onClick={() => setChoice(x.id)} title={x.rule || "Estratégia 1 e Estratégia 2 juntas"}
                                style={{ height: 26, fontSize: 11.5 }}>
                                {pick === x.id && <span className="mw-dot-accent" />}
                                <span>{x.label}</span>
                            </button>
                        ))}
                    </div>
                )}

                <div style={{ display: "grid", gridTemplateColumns: "1.3fr 1fr 1fr", gap: 6 }}>
                    {[
                        ["Saldo", brlTxt(c.totalBrl), col, ptsTxt(c.totalPts, dec)],
                        ["Ganho/perda", c.profitFactor === null ? "—" : `${fmt(c.profitFactor, 2)}x`,
                            c.profitFactor === null || c.profitFactor >= 1 ? "var(--mw-pos)" : "var(--mw-neg)", `${c.count} op`],
                        ["DD máx", `−R$ ${fmt(c.maxDdBrl, 0)}`, "var(--mw-neg)", c.winRate === null ? "" : `acerto ${fmt(c.winRate * 100, 0)}%`],
                    ].map(([lbl, val, color, sub]) => (
                        <div key={lbl} style={cardStyle}>
                            <div style={{ fontSize: 10, color: "var(--mw-text-3)" }}>{lbl}</div>
                            <div className="mw-mono" style={{ fontSize: 13, fontWeight: 600, color, whiteSpace: "nowrap" }}>{val}</div>
                            {sub && <div className="mw-mono" style={{ fontSize: 9.5, color: "var(--mw-text-3)", whiteSpace: "nowrap" }}>{sub}</div>}
                        </div>
                    ))}
                </div>

                {pick === "todas" && exits.length > 1 && (
                    <div className="mw-mono" data-testid="ops-capital-by-strategy"
                        style={{ display: "flex", gap: 6, fontSize: 10.5, color: "var(--mw-text-2)" }}>
                        {exits.map((x) => {
                            const st = c.byStrategy[x.id] || { brl: 0, pts: 0, count: 0 };
                            return (
                                <div key={x.id} style={{ ...cardStyle, flex: 1, padding: "4px 8px", display: "flex", justifyContent: "space-between", gap: 6 }}>
                                    <span>{x.label}</span>
                                    <span style={{ color: st.brl >= 0 ? "var(--mw-pos)" : "var(--mw-neg)", fontWeight: 600, whiteSpace: "nowrap" }}>
                                        {brlTxt(st.brl)}
                                    </span>
                                </div>
                            );
                        })}
                    </div>
                )}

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

                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", borderTop: "1px solid var(--mw-hairline)", paddingTop: 8 }}>
                    <span style={{ fontSize: 11.5, fontWeight: 600, color: "var(--mw-text-2)" }}>Operações · {c.count}</span>
                    <button type="button" className="mw-btn mw-mono" data-testid="ops-capital-order"
                        onClick={() => setOrder(order === "desc" ? "asc" : "desc")}
                        title="Ordem pelo horário de entrada" style={{ height: 22, padding: "0 8px", fontSize: 10.5 }}>
                        {order === "desc" ? "Mais novas primeiro ↓" : "Mais antigas primeiro ↑"}
                    </button>
                </div>

                <div style={{ display: "flex", flexDirection: "column", gap: 5, overflowY: "auto", minHeight: 0, flex: "1 1 auto" }}>
                    {c.rows.length === 0 ? (
                        <div className="mw-mono" style={{ fontSize: 11, color: "var(--mw-text-3)", textAlign: "center", padding: "12px 0" }}>
                            Nenhuma operação neste pregão.
                        </div>
                    ) : c.rows.map((r) => (
                        <div key={r.key} className="mw-mono" data-testid="ops-capital-row"
                            style={{ display: "flex", flexDirection: "column", gap: 3, fontSize: 10.5, padding: "5px 8px", borderRadius: 6, background: "var(--mw-bg)", border: "1px solid var(--mw-hairline)" }}>
                            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                                <div style={{ display: "flex", alignItems: "center", gap: 6, whiteSpace: "nowrap" }}>
                                    <span style={{ color: "var(--mw-text-2)", fontWeight: 500 }}>{r.entryTime}→{r.open ? "…" : r.exitTime}</span>
                                    <span style={{ color: r.side > 0 ? "var(--mw-pos)" : "var(--mw-neg)", fontWeight: 600 }}>{r.side > 0 ? "▲" : "▼"} {r.label}</span>
                                    {pick === "todas" && exits.length > 1 && (
                                        <span title={r.strategy} style={{ fontSize: 9.5, color: "var(--mw-accent-ink)", border: "1px solid var(--mw-accent-border)", borderRadius: 4, padding: "0 4px" }}>
                                            {shortName(r.strategy)}
                                        </span>
                                    )}
                                    <span style={{ color: "var(--mw-text-3)" }}>@{fmt(r.entryPrice, dec)}</span>
                                </div>
                                <span style={{ fontWeight: 600, whiteSpace: "nowrap", color: r.open ? "var(--mw-flip)" : (r.pts >= 0 ? "var(--mw-pos)" : "var(--mw-neg)") }}>
                                    {brlTxt(r.brl)} ({ptsTxt(r.pts, dec)})
                                </span>
                            </div>
                            <div style={{ display: "flex", justifyContent: "space-between", gap: 8, fontSize: 9.5, color: "var(--mw-text-3)", whiteSpace: "nowrap" }}>
                                <span title="MFE: o máximo que a operação chegou a favor · MAE: o máximo contra (barras de 5 min)">
                                    MFE <span style={{ color: "var(--mw-pos)" }}>{r.mfe === null ? "—" : ptsTxt(r.mfe, dec)}</span>
                                    {" · "}MAE <span style={{ color: "var(--mw-neg)" }}>{r.mae === null ? "—" : ptsTxt(r.mae, dec)}</span>
                                </span>
                                <span>{r.open ? "em operação" : (EXIT_REASON_TXT[r.exitReason] || r.exitReason || "")}</span>
                            </div>
                        </div>
                    ))}
                </div>

                {c.rows.length > 0 && (
                    <div className="mw-mono" data-testid="ops-capital-total"
                        style={{ display: "flex", justifyContent: "space-between", alignItems: "center", fontSize: 11.5, fontWeight: 600, padding: "6px 8px", borderRadius: 6, border: "1px solid var(--mw-hairline-strong)", background: "var(--mw-bg)" }}>
                        <span style={{ color: "var(--mw-text-2)" }}>Total · {c.count} op</span>
                        <span style={{ color: col, whiteSpace: "nowrap" }}>{brlTxt(c.totalBrl)} ({ptsTxt(c.totalPts, dec)})</span>
                    </div>
                )}
        </>
    );
}

/** Coluna lateral do cockpit (visual do Miqueias): o mesmo conteúdo da gaveta, dentro do grid ao lado do gráfico. */
export function OpsCapitalPanel({ asset, ledger, bars, header = null }) {
    return (
        <div className="mw-card" data-testid="ops-capital-panel" style={{ display: "flex", flexDirection: "column", gap: 10, padding: "12px 14px", minWidth: 0, minHeight: 0, overflow: "auto" }}>
            <OpsCapitalBody asset={asset} ledger={ledger} bars={bars} header={header} />
        </div>
    );
}

export default function OpsCapitalDrawer({ open, onToggle, asset, ledger, bars, container, anchorRef, header = null }) {
    const tabTop = useAnchorMiddle(anchorRef);
    // resumo da aba (como a faixa recolhida do Miqueias): sempre as duas estratégias juntas, 1 contrato
    const sum = opsCapitalDay(ledger, bars || [], asset, 1, "todas");
    const sumClosed = sum.rows.filter((r) => !r.open);
    const sumWins = sumClosed.filter((r) => r.pts > 0).length;
    const sumOpen = sum.rows.length - sumClosed.length;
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
                    right: open ? DRAWER_W : 0,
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
                <span data-testid="ops-capital-summary"
                    style={{ writingMode: "vertical-rl", transform: "rotate(180deg)", fontSize: 10.5, whiteSpace: "nowrap", letterSpacing: 0.3,
                        display: "flex", alignItems: "center", gap: 8 }}>
                    <span>Capital {asset}</span>
                    <span style={{ fontWeight: 700 }}>{brlTxt(sum.totalBrl)}</span>
                    <span style={{ fontWeight: 500, opacity: 0.85 }}>
                        {sumWins}W/{sumClosed.length - sumWins}L{sumOpen ? ` · ${sumOpen} aberta${sumOpen > 1 ? "s" : ""}` : ""}
                    </span>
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
                    width: DRAWER_W,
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
                <OpsCapitalBody asset={asset} ledger={ledger} bars={bars} header={header} />
            </aside>
        </>
    ), target);
}
