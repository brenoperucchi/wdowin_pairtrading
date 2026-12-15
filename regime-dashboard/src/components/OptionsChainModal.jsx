import { useEffect, useMemo, useState } from "react";

const QUICK_CHAIN_SYMBOLS = ["PETR4", "VALE3", "BOVA11", "BBAS3", "BBDC4", "ITUB4", "B3SA3", "ABEV3", "CSAN3", "MGLU3"];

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

export default function OptionsChainModal({
    open = false,
    onClose,
    data,
    symbol = "PETR4",
    expiry = "",
    loading = false,
    onSelectExpiry,
    onSelectSymbol,
    onSimulateCustom,
    onRegisterCustom,
    defaultLot = 100,
}) {
    const [sideFilter, setSideFilter] = useState("BOTH"); // BOTH | CE | PE
    const [moneynessFilter, setMoneynessFilter] = useState("ALL"); // ALL | ITM | ATM | OTM
    const [onlyLiquid, setOnlyLiquid] = useState(false);
    const [searchText, setSearchText] = useState("");
    const [customLegs, setCustomLegs] = useState([]);
    const [customLot, setCustomLot] = useState(defaultLot || 100);

    useEffect(() => {
        if (!open) return undefined;
        const prevOverflow = document.body.style.overflow;
        document.body.style.overflow = "hidden";
        const onKeyDown = (e) => {
            if (e.key === "Escape" && onClose) onClose();
        };
        window.addEventListener("keydown", onKeyDown);
        return () => {
            document.body.style.overflow = prevOverflow;
            window.removeEventListener("keydown", onKeyDown);
        };
    }, [open, onClose]);

    // Limpa pernas customizadas ao trocar de ativo ou vencimento
    useEffect(() => {
        setCustomLegs([]);
    }, [symbol, expiry]);

    useEffect(() => {
        if (defaultLot > 0) setCustomLot(defaultLot);
    }, [defaultLot]);

    const rawChain = data?.option_chain || [];

    const maxOi = useMemo(() => {
        let m = 1;
        rawChain.forEach((row) => {
            if (row?.ce?.oi > m) m = row.ce.oi;
            if (row?.pe?.oi > m) m = row.pe.oi;
        });
        return m;
    }, [rawChain]);

    const flatRows = useMemo(() => {
        const q = searchText.trim().toUpperCase();
        const rows = [];
        rawChain.forEach((row) => {
            const sides = [];
            if (sideFilter === "BOTH" || sideFilter === "CE") {
                if (row.ce) sides.push({ type: "CE", leg: row.ce });
            }
            if (sideFilter === "BOTH" || sideFilter === "PE") {
                if (row.pe) sides.push({ type: "PE", leg: row.pe });
            }
            sides.forEach(({ type, leg }) => {
                if (moneynessFilter !== "ALL" && leg.moneyness !== moneynessFilter) return;
                const hasPrice = Number(leg.bid || 0) > 0 || Number(leg.ask || 0) > 0 || Number(leg.last || 0) > 0 || Number(leg.mid || 0) > 0;
                if (onlyLiquid && leg.quote_status !== "LIVE_BOOK" && !hasPrice) return;
                if (q && !String(leg.ticker || "").includes(q) && !String(row.strike).includes(q)) return;
                rows.push({
                    strike: row.strike,
                    is_atm: row.is_atm,
                    is_put_wall: row.is_put_wall,
                    is_call_wall: row.is_call_wall,
                    type,
                    ...leg,
                });
            });
        });
        return rows;
    }, [rawChain, sideFilter, moneynessFilter, onlyLiquid, searchText]);

    const toggleCustomLeg = (row, action) => {
        setCustomLegs((prev) => {
            const idx = prev.findIndex((l) => l.ticker === row.ticker && l.action === action);
            if (idx >= 0) {
                return prev.filter((_, i) => i !== idx);
            }
            const oppIdx = prev.findIndex((l) => l.ticker === row.ticker);
            const execPx =
                action === "BUY"
                    ? Number(row.ask > 0 ? row.ask : row.mid || row.last || row.theo || 0.05)
                    : Number(row.bid > 0 ? row.bid : row.mid || row.last || row.theo || 0.05);
            const newLeg = {
                action,
                type: row.type,
                strike: Number(row.strike),
                ticker: row.ticker,
                bid: Number(row.bid || 0),
                ask: Number(row.ask || 0),
                mid: Number(row.mid || execPx),
                price: Number(Math.max(0.01, execPx).toFixed(2)),
                iv: Number(row.iv || data?.atm_iv || 30),
                delta: Number(row.delta || 0),
                theta: Number(row.theta || 0),
                vega: Number(row.vega || 0),
                spread_pct: row.spread_pct,
                quote_status: row.quote_status,
                oi: Number(row.oi || 0),
            };
            if (oppIdx >= 0) {
                const copy = [...prev];
                copy[oppIdx] = newLeg;
                return copy;
            }
            if (prev.length >= 6) return prev;
            return [...prev, newLeg];
        });
    };

    const customSummary = useMemo(() => {
        if (!customLegs.length) return null;
        const signedExec = customLegs.reduce(
            (acc, l) => acc + Number(l.price || 0) * (l.action === "SELL" ? 1 : -1),
            0
        );
        const signedMid = customLegs.reduce(
            (acc, l) => acc + Number(l.mid || l.price || 0) * (l.action === "SELL" ? 1 : -1),
            0
        );
        const isCredit = signedExec >= 0;
        const net = Number(Math.max(0.01, Math.abs(signedExec)).toFixed(2));
        const netMid = Number(Math.max(0.01, Math.abs(signedMid)).toFixed(2));
        const spreadCostUnit = Number(
            customLegs
                .reduce((acc, l) => acc + (l.bid > 0 && l.ask >= l.bid ? l.ask - l.bid : 0), 0)
                .toFixed(2)
        );
        const delta = customLegs.reduce((acc, l) => acc + Number(l.delta || 0) * (l.action === "BUY" ? 1 : -1), 0) * customLot;
        const theta = customLegs.reduce((acc, l) => acc + Number(l.theta || 0) * (l.action === "BUY" ? 1 : -1), 0) * customLot;
        const vega = customLegs.reduce((acc, l) => acc + Number(l.vega || 0) * (l.action === "BUY" ? 1 : -1), 0) * customLot;
        const allBook = customLegs.every((l) => l.quote_status === "LIVE_BOOK" && l.bid > 0 && l.ask > 0);

        const labelParts = customLegs.map((l) => `${l.action === "BUY" ? "+" : "-"}${l.ticker}`);
        const item = {
            simKey: `CHAIN:${symbol}:${expiry}:${labelParts.join("_")}`,
            group: "Grade de Opções (Montagem Customizada)",
            key: `custom_chain_${labelParts.join("_")}`,
            setupId: "CUSTOM_CHAIN",
            name: `Montagem Customizada · ${labelParts.join(" ")}`,
            unit: isCredit ? "CREDIT" : "DEBIT",
            net,
            net_mid: netMid,
            spread_cost_unit: spreadCostUnit,
            book_status: allBook ? "BOOK_OK" : data?.data_source === "MT5_LIVE" ? "SEM_BOOK" : "EOD_REF",
            book_executable: allBook,
            book_reason: allBook ? "Book 2 pontas ativo nas pernas selecionadas" : "Referência sem book 2 pontas completo",
            tpTargetDebit: !isCredit ? Number((net * 1.5).toFixed(2)) : null,
            slTargetDebit: !isCredit ? Number((net * 0.5).toFixed(2)) : null,
            exitDeadlineDate: null,
            exitRule: "Montagem customizada na Grade de Opções",
            legs: customLegs,
            vrp: data?.vrp,
            ivRank: data?.iv_rank60,
            dataSource: data?.data_source,
        };

        return { item, isCredit, net, netMid, totalBrl: net * customLot, delta, theta, vega };
    }, [customLegs, customLot, symbol, expiry, data]);

    if (!open) return null;

    const spot = Number(data?.spot || 0);
    const chg1d = data?.trend?.chg1d;
    const chgStr = chg1d !== null && chg1d !== undefined ? `${chg1d >= 0 ? "+" : ""}${Number(chg1d).toFixed(2).replace(".", ",")}%` : "—";

    return (
        <div
            onClick={(e) => {
                if (e.target === e.currentTarget && onClose) onClose();
            }}
            role="dialog"
            aria-modal="true"
            aria-label={`Grade de Opções ${symbol}`}
            style={{
                position: "fixed",
                inset: 0,
                zIndex: 1010,
                background: "rgba(6, 9, 15, 0.85)",
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                padding: 12,
            }}
        >
            <div
                style={{
                    width: "min(1260px, 97vw)",
                    maxHeight: "93vh",
                    display: "flex",
                    flexDirection: "column",
                    background: "var(--mw-bg)",
                    border: "1px solid var(--mw-hairline-strong)",
                    borderRadius: 10,
                    overflow: "hidden",
                }}
            >
                {/* Cabeçalho da Grade de Opções B3 */}
                <div
                    style={{
                        padding: "10px 14px",
                        background: "var(--mw-chrome)",
                        borderBottom: "1px solid var(--mw-hairline)",
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "center",
                        flexWrap: "wrap",
                        gap: 10,
                    }}
                >
                    <div style={{ display: "flex", alignItems: "center", gap: 14, flexWrap: "wrap" }}>
                        <div style={{ borderLeft: "2px solid #38bdf8", paddingLeft: 10 }}>
                            <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                                <span className="mw-mono" style={{ fontSize: 16, fontWeight: 700, color: "var(--mw-text-1)" }}>
                                    {symbol}
                                </span>
                                <span className="mw-mono" style={{ fontSize: 15, fontWeight: 600, color: "#eef0f5" }}>
                                    R$ {fmtBrl(spot)}
                                </span>
                                <span
                                    className="mw-mono"
                                    style={{
                                        fontSize: 12,
                                        fontWeight: 600,
                                        color: Number(chg1d || 0) >= 0 ? "#4cc38a" : "#e5484d",
                                    }}
                                >
                                    {chgStr}
                                </span>
                            </div>
                            <div className="mw-mono" style={{ fontSize: 11, color: "var(--mw-text-3)" }}>
                                Cadeia de Opções B3 · Vencimentos, Tickers, Gregas &amp; Liquidez
                            </div>
                        </div>

                        <div style={{ display: "flex", gap: 10, flexWrap: "wrap", fontSize: 11 }} className="mw-mono">
                            <div style={{ padding: "4px 8px", borderRadius: 6, background: "var(--mw-bg)", border: "1px solid var(--mw-hairline)" }}>
                                <span style={{ color: "var(--mw-text-3)" }}>IV ATM </span>
                                <strong style={{ color: "#38bdf8" }}>{fmtBrl(data?.atm_iv, 1)}%</strong>
                                <span style={{ color: "var(--mw-text-3)" }}> · RV20 {fmtBrl(data?.rv20, 1)}% · VRP </span>
                                <strong style={{ color: Number(data?.vrp || 0) >= 2 ? "#4cc38a" : "#d4a259" }}>
                                    {Number(data?.vrp || 0) >= 0 ? "+" : ""}
                                    {fmtBrl(data?.vrp, 1)}
                                </strong>
                                <span style={{ color: "var(--mw-text-3)" }}> · IVR {fmtBrl(data?.iv_rank60, 0)}%</span>
                            </div>
                            <div style={{ padding: "4px 8px", borderRadius: 6, background: "var(--mw-bg)", border: "1px solid var(--mw-hairline)" }}>
                                <span style={{ color: "#e5484d" }}>Put Wall {fmtBrl(data?.support)}</span>
                                <span style={{ color: "var(--mw-text-3)" }}> · </span>
                                <span style={{ color: "#4cc38a" }}>Call Wall {fmtBrl(data?.resistance)}</span>
                                <span style={{ color: "var(--mw-text-3)" }}> · Mov. Esp ±{fmtBrl(data?.em_pct, 1)}%</span>
                            </div>
                            <div style={{ padding: "4px 8px", borderRadius: 6, background: "var(--mw-bg)", border: "1px solid var(--mw-hairline)", color: "var(--mw-text-2)" }}>
                                Selic {fmtBrl(Number(data?.selic_rate || 0.1475) * 100, 2)}% a.a.
                            </div>
                        </div>
                    </div>

                    <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                        {onSelectSymbol && (
                            <select
                                className="mw-select mw-mono"
                                value={symbol}
                                onChange={(e) => onSelectSymbol(e.target.value)}
                                aria-label="Trocar ativo na Grade de Opções"
                            >
                                {Array.from(new Set([symbol, ...QUICK_CHAIN_SYMBOLS])).map((s) => (
                                    <option key={s} value={s}>
                                        {s}
                                    </option>
                                ))}
                            </select>
                        )}
                        <button
                            type="button"
                            className="mw-btn mw-btn-secondary"
                            style={{ borderColor: "rgba(229, 72, 77, 0.35)" }}
                            onClick={onClose}
                        >
                            Fechar (Esc)
                        </button>
                    </div>
                </div>

                {/* Faixa de Séries / Vencimentos + Filtros */}
                <div
                    style={{
                        padding: "10px 14px",
                        borderBottom: "1px solid var(--mw-hairline)",
                        display: "flex",
                        flexDirection: "column",
                        gap: 8,
                        background: "var(--mw-bg)",
                    }}
                >
                    <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                        <span style={{ fontSize: 11.5, fontWeight: 600, color: "var(--mw-text-2)", marginRight: 4 }}>
                            Vencimentos ({data?.expiries_meta?.length || 0}):
                        </span>
                        {(data?.expiries_meta || []).map((em) => {
                            const active = em.date === (data?.expiry || expiry);
                            return (
                                <button
                                    key={em.date}
                                    type="button"
                                    className="mw-btn mw-mono"
                                    data-active={active ? "true" : "false"}
                                    disabled={loading}
                                    onClick={() => onSelectExpiry && onSelectExpiry(em.date)}
                                    style={{
                                        padding: "4px 9px",
                                        fontSize: 11,
                                        borderColor: active ? "rgba(56, 189, 248, 0.55)" : "var(--mw-hairline)",
                                        background: active ? "rgba(56, 189, 248, 0.14)" : "var(--mw-chrome)",
                                        color: active ? "#7dd3fc" : "var(--mw-text-2)",
                                    }}
                                >
                                    {active && <span className="mw-dot-accent" />}
                                    <span>
                                        {fmtDateBr(em.date).slice(0, 5)} · {em.bdays} du · {em.kind}
                                    </span>
                                </button>
                            );
                        })}
                    </div>

                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
                        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                            <div className="mw-track">
                                {[
                                    { id: "BOTH", label: "Calls + Puts" },
                                    { id: "CE", label: "Só Calls" },
                                    { id: "PE", label: "Só Puts" },
                                ].map((opt) => (
                                    <button
                                        key={opt.id}
                                        type="button"
                                        className="mw-btn"
                                        data-active={sideFilter === opt.id ? "true" : "false"}
                                        onClick={() => setSideFilter(opt.id)}
                                    >
                                        {opt.label}
                                    </button>
                                ))}
                            </div>

                            <div className="mw-track">
                                {[
                                    { id: "ALL", label: "Todas" },
                                    { id: "ITM", label: "ITM" },
                                    { id: "ATM", label: "ATM" },
                                    { id: "OTM", label: "OTM" },
                                ].map((opt) => (
                                    <button
                                        key={opt.id}
                                        type="button"
                                        className="mw-btn mw-mono"
                                        data-active={moneynessFilter === opt.id ? "true" : "false"}
                                        onClick={() => setMoneynessFilter(opt.id)}
                                    >
                                        {opt.label}
                                    </button>
                                ))}
                            </div>

                            <label style={{ display: "inline-flex", alignItems: "center", gap: 5, fontSize: 11.5, color: "var(--mw-text-2)", cursor: "pointer" }}>
                                <input
                                    type="checkbox"
                                    checked={onlyLiquid}
                                    onChange={(e) => setOnlyLiquid(e.target.checked)}
                                />
                                <span>Somente com preço/book</span>
                            </label>
                        </div>

                        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                            <input
                                type="text"
                                value={searchText}
                                onChange={(e) => setSearchText(e.target.value)}
                                placeholder="Filtrar ticker ou strike..."
                                className="mw-mono"
                                style={{
                                    height: 28,
                                    width: 190,
                                    padding: "0 9px",
                                    borderRadius: 6,
                                    border: "1px solid var(--mw-hairline)",
                                    background: "var(--mw-chrome)",
                                    color: "var(--mw-text-1)",
                                    fontSize: 11.5,
                                }}
                            />
                            <span className="mw-mono" style={{ fontSize: 11, color: "var(--mw-text-3)" }}>
                                {flatRows.length} séries
                            </span>
                        </div>
                    </div>
                </div>

                {/* Grade completa de séries B3 */}
                <div style={{ overflow: "auto", flex: "1 1 auto", maxHeight: "48vh", background: "var(--mw-bg)" }}>
                    <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 11.5 }}>
                        <thead style={{ position: "sticky", top: 0, zIndex: 2, background: "var(--mw-chrome)" }}>
                            <tr style={{ borderBottom: "1px solid var(--mw-hairline-strong)", color: "var(--mw-text-3)", textAlign: "left" }}>
                                <th style={{ padding: "7px 8px", fontWeight: 500 }}>Simular</th>
                                <th style={{ padding: "7px 8px", fontWeight: 500 }}>Código</th>
                                <th style={{ padding: "7px 8px", fontWeight: 500 }}>Tipo</th>
                                <th style={{ padding: "7px 8px", fontWeight: 500 }}>Mod.</th>
                                <th style={{ padding: "7px 8px", fontWeight: 500 }}>Strike</th>
                                <th style={{ padding: "7px 8px", fontWeight: 500 }}>Último</th>
                                <th style={{ padding: "7px 8px", fontWeight: 500 }}>Var.</th>
                                <th style={{ padding: "7px 8px", fontWeight: 500 }}>Bid</th>
                                <th style={{ padding: "7px 8px", fontWeight: 500 }}>Ask</th>
                                <th style={{ padding: "7px 8px", fontWeight: 500 }}>Mid</th>
                                <th style={{ padding: "7px 8px", fontWeight: 500 }}>IV %</th>
                                <th style={{ padding: "7px 8px", fontWeight: 500 }}>Teór.</th>
                                <th style={{ padding: "7px 8px", fontWeight: 500 }}>Delta</th>
                                <th style={{ padding: "7px 8px", fontWeight: 500 }}>Gama</th>
                                <th style={{ padding: "7px 8px", fontWeight: 500 }}>Theta</th>
                                <th style={{ padding: "7px 8px", fontWeight: 500 }}>Vega</th>
                                <th style={{ padding: "7px 8px", fontWeight: 500, minWidth: 110 }}>Liquidez OI</th>
                                <th style={{ padding: "7px 8px", fontWeight: 500, textAlign: "right" }}>Vol</th>
                            </tr>
                        </thead>
                        <tbody className="mw-mono">
                            {!flatRows.length ? (
                                <tr>
                                    <td colSpan={18} style={{ padding: 20, textAlign: "center", color: "var(--mw-text-3)" }}>
                                        {loading ? "Carregando série de opções..." : "Nenhuma opção encontrada para os filtros selecionados."}
                                    </td>
                                </tr>
                            ) : (
                                flatRows.map((row) => {
                                    const picked = customLegs.find((l) => l.ticker === row.ticker);
                                    const oiPct = Math.max(4, Math.min(100, Math.round((Number(row.oi || 0) / maxOi) * 100)));
                                    return (
                                        <tr
                                            key={`${row.ticker}_${row.type}`}
                                            style={{
                                                borderBottom: "1px solid var(--mw-hairline)",
                                                background: picked
                                                    ? "rgba(56, 189, 248, 0.12)"
                                                    : row.is_atm
                                                    ? "rgba(212, 162, 89, 0.08)"
                                                    : undefined,
                                            }}
                                        >
                                            <td style={{ padding: "5px 8px", whiteSpace: "nowrap" }}>
                                                <div style={{ display: "inline-flex", gap: 4 }}>
                                                    <button
                                                        type="button"
                                                        onClick={() => toggleCustomLeg(row, "BUY")}
                                                        title={`Comprar ${row.ticker}`}
                                                        style={{
                                                            width: 22,
                                                            height: 22,
                                                            borderRadius: 4,
                                                            border: `1px solid ${picked?.action === "BUY" ? "#4cc38a" : "rgba(76, 195, 138, 0.35)"}`,
                                                            background: picked?.action === "BUY" ? "#4cc38a" : "#10231b",
                                                            color: picked?.action === "BUY" ? "#09110d" : "#4cc38a",
                                                            fontWeight: 700,
                                                            fontSize: 11,
                                                            cursor: "pointer",
                                                        }}
                                                    >
                                                        C
                                                    </button>
                                                    <button
                                                        type="button"
                                                        onClick={() => toggleCustomLeg(row, "SELL")}
                                                        title={`Vender ${row.ticker}`}
                                                        style={{
                                                            width: 22,
                                                            height: 22,
                                                            borderRadius: 4,
                                                            border: `1px solid ${picked?.action === "SELL" ? "#e5484d" : "rgba(229, 72, 77, 0.35)"}`,
                                                            background: picked?.action === "SELL" ? "#e5484d" : "#261316",
                                                            color: picked?.action === "SELL" ? "#fff" : "#e5484d",
                                                            fontWeight: 700,
                                                            fontSize: 11,
                                                            cursor: "pointer",
                                                        }}
                                                    >
                                                        V
                                                    </button>
                                                </div>
                                            </td>
                                            <td style={{ padding: "5px 8px", fontWeight: 600, color: "var(--mw-text-1)", whiteSpace: "nowrap" }}>
                                                {row.ticker}
                                                {row.american && (
                                                    <span style={{ marginLeft: 4, fontSize: 9.5, color: "var(--mw-text-3)" }}>A</span>
                                                )}
                                            </td>
                                            <td style={{ padding: "5px 8px", color: row.type === "CE" ? "#4cc38a" : "#e5484d" }}>
                                                {row.type === "CE" ? "Call" : "Put"}
                                            </td>
                                            <td style={{ padding: "5px 8px" }}>
                                                <span
                                                    style={{
                                                        fontSize: 10,
                                                        padding: "1px 5px",
                                                        borderRadius: 4,
                                                        color:
                                                            row.moneyness === "ATM"
                                                                ? "#d4a259"
                                                                : row.moneyness === "ITM"
                                                                ? "#38bdf8"
                                                                : "var(--mw-text-3)",
                                                        background: "var(--mw-chrome)",
                                                        border: "1px solid var(--mw-hairline)",
                                                    }}
                                                >
                                                    {row.moneyness}
                                                </span>
                                            </td>
                                            <td style={{ padding: "5px 8px", fontWeight: 600, color: "var(--mw-text-1)", whiteSpace: "nowrap" }}>
                                                {fmtBrl(row.strike)}
                                                {row.is_call_wall && row.type === "CE" && (
                                                    <span style={{ marginLeft: 4, fontSize: 9.5, color: "#4cc38a" }}>CW</span>
                                                )}
                                                {row.is_put_wall && row.type === "PE" && (
                                                    <span style={{ marginLeft: 4, fontSize: 9.5, color: "#e5484d" }}>PW</span>
                                                )}
                                            </td>
                                            <td style={{ padding: "5px 8px", color: "var(--mw-text-2)" }}>{fmtBrl(row.last)}</td>
                                            <td
                                                style={{
                                                    padding: "5px 8px",
                                                    color: Number(row.chg_pct || 0) > 0 ? "#4cc38a" : Number(row.chg_pct || 0) < 0 ? "#e5484d" : "var(--mw-text-3)",
                                                }}
                                            >
                                                {row.chg_pct ? `${row.chg_pct >= 0 ? "+" : ""}${fmtBrl(row.chg_pct, 1)}%` : "—"}
                                            </td>
                                            <td style={{ padding: "5px 8px", color: row.bid > 0 ? "#4cc38a" : "var(--mw-text-3)" }}>
                                                {row.bid > 0 ? fmtBrl(row.bid) : "—"}
                                            </td>
                                            <td style={{ padding: "5px 8px", color: row.ask > 0 ? "#e5484d" : "var(--mw-text-3)" }}>
                                                {row.ask > 0 ? fmtBrl(row.ask) : "—"}
                                            </td>
                                            <td style={{ padding: "5px 8px", color: "#38bdf8", fontWeight: 500 }}>
                                                {row.mid > 0 ? fmtBrl(row.mid) : "—"}
                                            </td>
                                            <td style={{ padding: "5px 8px", color: "var(--mw-text-1)" }}>{fmtBrl(row.iv, 1)}%</td>
                                            <td style={{ padding: "5px 8px", color: "var(--mw-text-3)" }}>{fmtBrl(row.theo)}</td>
                                            <td style={{ padding: "5px 8px", color: "var(--mw-text-2)" }}>{fmtBrl(row.delta, 2)}</td>
                                            <td style={{ padding: "5px 8px", color: "var(--mw-text-3)" }}>{fmtBrl(row.gamma, 3)}</td>
                                            <td style={{ padding: "5px 8px", color: "var(--mw-text-3)" }}>{fmtBrl(row.theta, 3)}</td>
                                            <td style={{ padding: "5px 8px", color: "var(--mw-text-3)" }}>{fmtBrl(row.vega, 3)}</td>
                                            <td style={{ padding: "5px 8px" }}>
                                                <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                                                    <div style={{ width: 46, height: 6, borderRadius: 3, background: "var(--mw-chrome)", overflow: "hidden" }}>
                                                        <div
                                                            style={{
                                                                width: `${row.oi > 0 ? oiPct : 0}%`,
                                                                height: "100%",
                                                                background: row.type === "CE" ? "#4cc38a" : "#38bdf8",
                                                            }}
                                                        />
                                                    </div>
                                                    <span style={{ fontSize: 10.5, color: "var(--mw-text-2)" }}>{fmtInt(row.oi)}</span>
                                                </div>
                                            </td>
                                            <td style={{ padding: "5px 8px", textAlign: "right", color: "var(--mw-text-3)" }}>
                                                {row.volume > 0 ? fmtInt(row.volume) : "—"}
                                            </td>
                                        </tr>
                                    );
                                })
                            )}
                        </tbody>
                    </table>
                </div>

                {/* Bandeja Inferior: Montagem Customizada */}
                <div
                    style={{
                        padding: "10px 14px",
                        background: "var(--mw-chrome)",
                        borderTop: "1px solid var(--mw-hairline)",
                        display: "flex",
                        flexDirection: "column",
                        gap: 8,
                    }}
                >
                    {!customSummary ? (
                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
                            <span style={{ fontSize: 12, color: "var(--mw-text-2)" }}>
                                Clique em <strong style={{ color: "#4cc38a" }}>C</strong> (Compra) ou <strong style={{ color: "#e5484d" }}>V</strong> (Venda) na tabela acima para montar uma trava, borboleta ou strangle personalizada e enviar direto para o Simulador de Payoff.
                            </span>
                            <span className="mw-mono" style={{ fontSize: 11, color: "var(--mw-text-3)" }}>
                                Até 6 pernas por estrutura
                            </span>
                        </div>
                    ) : (
                        <>
                            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
                                <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                                    {customLegs.map((l, idx) => (
                                        <div
                                            key={`${l.ticker}_${l.action}`}
                                            className="mw-mono"
                                            style={{
                                                display: "inline-flex",
                                                alignItems: "center",
                                                gap: 6,
                                                padding: "4px 8px",
                                                borderRadius: 6,
                                                background: "var(--mw-bg)",
                                                border: "1px solid var(--mw-hairline)",
                                                fontSize: 11,
                                            }}
                                        >
                                            <span style={{ fontWeight: 700, color: l.action === "BUY" ? "#4cc38a" : "#e5484d" }}>
                                                {l.action === "BUY" ? "C" : "V"}
                                            </span>
                                            <span style={{ color: "var(--mw-text-1)" }}>{l.ticker}</span>
                                            <span style={{ color: "var(--mw-text-3)" }}>({l.type === "CE" ? "Call" : "Put"} {fmtBrl(l.strike)})</span>
                                            <input
                                                type="number"
                                                step={0.01}
                                                min={0.01}
                                                value={l.price}
                                                onChange={(e) => {
                                                    const val = Math.max(0.01, Number(e.target.value) || 0.01);
                                                    setCustomLegs((prev) =>
                                                        prev.map((item, i) => (i === idx ? { ...item, price: val } : item))
                                                    );
                                                }}
                                                style={{
                                                    width: 56,
                                                    height: 22,
                                                    padding: "0 5px",
                                                    borderRadius: 4,
                                                    border: "1px solid var(--mw-hairline)",
                                                    background: "var(--mw-chrome)",
                                                    color: "#38bdf8",
                                                    fontSize: 11,
                                                }}
                                            />
                                            <button
                                                type="button"
                                                onClick={() => setCustomLegs((prev) => prev.filter((_, i) => i !== idx))}
                                                style={{
                                                    border: "none",
                                                    background: "transparent",
                                                    color: "var(--mw-text-3)",
                                                    cursor: "pointer",
                                                    fontWeight: 700,
                                                    padding: "0 2px",
                                                }}
                                                aria-label={`Remover ${l.ticker}`}
                                            >
                                                ×
                                            </button>
                                        </div>
                                    ))}
                                </div>

                                <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                                    <div className="mw-mono" style={{ fontSize: 11.5, color: "var(--mw-text-2)" }}>
                                        <span>{customSummary.isCredit ? "Crédito" : "Débito"}: </span>
                                        <strong style={{ color: customSummary.isCredit ? "#4cc38a" : "#38bdf8" }}>
                                            R$ {fmtBrl(customSummary.net)}/op (R$ {fmtBrl(customSummary.totalBrl)})
                                        </strong>
                                        <span style={{ color: "var(--mw-text-3)", marginLeft: 8 }}>
                                            Δ {fmtBrl(customSummary.delta, 0)} · Θ R$ {fmtBrl(customSummary.theta, 2)}/du
                                        </span>
                                    </div>

                                    <label className="mw-mono" style={{ display: "inline-flex", alignItems: "center", gap: 4, fontSize: 11, color: "var(--mw-text-3)" }}>
                                        <span>Qtd:</span>
                                        <input
                                            type="number"
                                            min={100}
                                            step={100}
                                            value={customLot}
                                            onChange={(e) => setCustomLot(Math.max(100, Number(e.target.value) || 100))}
                                            style={{
                                                width: 62,
                                                height: 26,
                                                padding: "0 6px",
                                                borderRadius: 5,
                                                border: "1px solid var(--mw-hairline)",
                                                background: "var(--mw-bg)",
                                                color: "var(--mw-text-1)",
                                                fontSize: 11,
                                            }}
                                        />
                                    </label>

                                    <button type="button" className="mw-btn mw-btn-secondary" onClick={() => setCustomLegs([])}>
                                        Limpar
                                    </button>
                                    {onRegisterCustom && (
                                        <button
                                            type="button"
                                            className="mw-btn mw-btn-secondary"
                                            style={{ borderColor: "rgba(76, 195, 138, 0.45)", color: "#4cc38a" }}
                                            onClick={() => onRegisterCustom(customSummary.item, customLot)}
                                        >
                                            Registrar no Diário
                                        </button>
                                    )}
                                    {onSimulateCustom && (
                                        <button
                                            type="button"
                                            className="mw-btn mw-btn-secondary"
                                            style={{
                                                borderColor: "rgba(56, 189, 248, 0.55)",
                                                background: "rgba(56, 189, 248, 0.14)",
                                                color: "#7dd3fc",
                                            }}
                                            onClick={() => onSimulateCustom(customSummary.item, customLot)}
                                        >
                                            Simular no Gráfico
                                        </button>
                                    )}
                                </div>
                            </div>
                        </>
                    )}
                </div>
            </div>
        </div>
    );
}
