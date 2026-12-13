import { useState, useEffect, useRef, useCallback, useMemo } from "react";

const QUICK_SYMBOLS = ["PETR4", "VALE3", "BOVA11", "BBAS3", "BBDC4", "ITUB4", "B3SA3", "MGLU3", "ABEV3", "CSAN3"];
const PAPER_STORAGE_KEY = "mw_options_radar_paper_v1";
const CLOSED_STORAGE_KEY = "mw_options_radar_closed_v1";
const COCKPIT_CFG_KEY = "mw_options_cockpit_cfg_v1";

const DEFAULT_COCKPIT_CFG = {
    initialBankroll: 20000,
    riskMode: "compound_5pct", // "compound_5pct" | "fixed_brl"
    riskPct: 5,
    compoundMaxRisk: 2500,
    fixedRiskBrl: 1000,
    maxTotalSlots: 6,
    maxPerSymbol: 2,
    includeStraddle: true,
    trackMode: "REAL", // "REAL" | "PAPER"
};

const FIT_META = {
    recommended: { label: "Recomendada", color: "#4cc38a", bg: "#10231b", border: "rgba(76, 195, 138, 0.35)" },
    viable: { label: "Viável", color: "#38bdf8", bg: "rgba(56, 189, 248, 0.12)", border: "rgba(56, 189, 248, 0.34)" },
    caution: { label: "Cautela", color: "#d4a259", bg: "#211d17", border: "rgba(212, 162, 89, 0.35)" },
    avoid: { label: "Evitar", color: "#e5484d", bg: "#261316", border: "rgba(229, 72, 77, 0.35)" },
};

const VIEW_META = {
    bullish: { color: "#4cc38a", bg: "#10231b", label: "Altista" },
    bearish: { color: "#e5484d", bg: "#261316", label: "Baixista" },
    neutral: { color: "#38bdf8", bg: "rgba(56, 189, 248, 0.12)", label: "Neutro" },
    volatile: { color: "#d4a259", bg: "#211d17", label: "Volátil" },
};

const GROUP_PT = {
    bullish: "Altista",
    bearish: "Baixista",
    neutral: "Neutra",
    volatile: "Volatilidade",
};

const PLAYBOOK = [
    {
        id: "bullish",
        title: "Regime Altista",
        items: [
            ["Trava de Alta", "Risco travado, reduz custo de IV"],
            ["Compra de Call", "IV descontada + impulso rápido"],
            ["Lançamento Coberto", "Gera renda sobre ação em carteira"],
        ],
    },
    {
        id: "bearish",
        title: "Regime Baixista",
        items: [
            ["Trava de Baixa", "Captura queda com risco definido"],
            ["Trava Crédito Call", "Recebe prêmio abaixo da Call Wall"],
            ["Put Protetora", "Seguro de carteira comprada"],
        ],
    },
    {
        id: "neutral",
        title: "Regime Neutro / Lateral",
        items: [
            ["Iron Condor", "Aluga faixa entre Put Wall e Call Wall"],
            ["Iron Butterfly", "Crédito denso no ATM com risco travado"],
            ["Short Strangle", "Prêmio alto, risco ilimitado (cautela)"],
        ],
    },
    {
        id: "volatile",
        title: "Regime Volátil / Breakout",
        items: [
            ["Long Straddle", "Compra explosão bidirecional no ATM"],
            ["Long Strangle", "Menor desembolso para romper faixa"],
            ["Trava Vertical", "Alternativa se IV já estiver cara"],
        ],
    },
];

function fmtBrl(val, digits = 2) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
    return Number(val).toLocaleString("pt-BR", {
        minimumFractionDigits: digits,
        maximumFractionDigits: digits,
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

function getTodayBrtIso() {
    try {
        return new Intl.DateTimeFormat("en-CA", { timeZone: "America/Sao_Paulo" }).format(new Date());
    } catch {
        return new Date().toISOString().slice(0, 10);
    }
}

function sourceBadge(src) {
    if (src === "MT5_LIVE") {
        return { label: "MT5 Ao vivo", color: "#4cc38a", bg: "#10231b", border: "rgba(76, 195, 138, 0.35)" };
    }
    if (src === "MT5_EOD") {
        return { label: "MT5 Fechamento", color: "#38bdf8", bg: "rgba(56, 189, 248, 0.12)", border: "rgba(56, 189, 248, 0.34)" };
    }
    return { label: "Fallback EOD B3", color: "#d4a259", bg: "#211d17", border: "rgba(212, 162, 89, 0.35)" };
}

function calcCurrentEquity(cfg, closedTrades, mode) {
    const realized = (closedTrades || [])
        .filter((t) => (t.mode || "PAPER") === mode)
        .reduce((acc, t) => acc + Number(t.realizedPnl || 0), 0);
    return Math.max(0, Number(cfg.initialBankroll || 20000) + realized);
}

function calcRiskBudget(cfg, currentEquity) {
    if (cfg.riskMode === "compound_5pct") {
        const raw = Number(currentEquity) * (Number(cfg.riskPct || 5) / 100);
        const cap = Math.max(250, Number(cfg.compoundMaxRisk || 2500));
        return Math.min(cap, Math.max(250, Math.round(raw)));
    }
    return Math.max(100, Math.round(Number(cfg.fixedRiskBrl || 1000)));
}

function calcSuggestedLot(unitDebit, riskBudget) {
    const d = Number(unitDebit || 0);
    if (d <= 0) return { lot: 100, actualRisk: 0, exceedsBudget: false };
    const costPer100 = d * 100;
    const rawQty = Math.floor(riskBudget / costPer100) * 100;
    const lot = Math.max(100, rawQty);
    const actualRisk = Number((lot * d).toFixed(2));
    return { lot, actualRisk, exceedsBudget: rawQty < 100 };
}

function checkCapGuardrail(openPositions, mode, symbol, cfg) {
    const inMode = (openPositions || []).filter((p) => (p.mode || "PAPER") === mode);
    const openCount = inMode.length;
    const symbolCount = inMode.filter((p) => p.symbol === symbol).length;
    if (openCount >= cfg.maxTotalSlots) {
        return { blocked: true, openCount, symbolCount, reason: `Teto ${openCount}/${cfg.maxTotalSlots} cheio` };
    }
    if (symbolCount >= cfg.maxPerSymbol) {
        return { blocked: true, openCount, symbolCount, reason: `Limite ${symbolCount}/${cfg.maxPerSymbol} em ${symbol}` };
    }
    return { blocked: false, openCount, symbolCount, reason: `Livre (${openCount}/${cfg.maxTotalSlots})` };
}

function formatOrderTicket(setupObj, symbol, expiry, sizing) {
    const legsTxt = (setupObj.legs || [])
        .map((l) => `  ${l.action === "BUY" ? "COMPRA" : "VENDA"} ${fmtInt(sizing.lot)} ${l.ticker} (${l.type} K=${fmtBrl(l.strike)}) @ R$ ${fmtBrl(l.price)}`)
        .join("\n");
    const tpTxt = setupObj.tp_target_debit ? `R$ ${fmtBrl(setupObj.tp_target_debit)}/op (TP 50%)` : "—";
    const slTxt = setupObj.sl_target_debit ? ` | Stop: R$ ${fmtBrl(setupObj.sl_target_debit)}/op (-50%)` : "";
    return [
        `[${setupObj.short_label || setupObj.name}] ${symbol} · Venc. ${fmtDateBr(expiry)} (${setupObj.bdays ?? "—"} du)`,
        legsTxt,
        `Lote: ${fmtInt(sizing.lot)} | Débito est.: R$ ${fmtBrl(setupObj.debit)}/op (Risco R$ ${fmtBrl(sizing.actualRisk)})`,
        `Alvo: ${tpTxt}${slTxt} | Prazo máx.: ${fmtDateBr(setupObj.exit_deadline_date)}`,
    ].join("\n");
}

function StrategyPayoffCanvas({ strategy, spot }) {
    const canvasRef = useRef(null);

    useEffect(() => {
        const cv = canvasRef.current;
        if (!cv || !strategy || !spot) return;

        const dpr = window.devicePixelRatio || 1;
        const width = cv.clientWidth || 320;
        const height = 104;
        cv.width = width * dpr;
        cv.height = height * dpr;

        const ctx = cv.getContext("2d");
        ctx.scale(dpr, dpr);
        ctx.clearRect(0, 0, width, height);

        // Superfície fosca Ink Azul
        ctx.fillStyle = "#0a0c12";
        ctx.fillRect(0, 0, width, height);

        const strikes = strategy.legs.map((l) => l.strike);
        const minK = Math.min(...strikes, spot);
        const maxK = Math.max(...strikes, spot);
        const padSpan = Math.max((maxK - minK) * 0.45, spot * 0.08);
        const xMin = Math.max(0.1, minK - padSpan);
        const xMax = maxK + padSpan;

        const steps = 90;
        const pts = [];
        for (let i = 0; i <= steps; i++) {
            const px = xMin + ((xMax - xMin) * i) / steps;
            let pnl = 0;
            for (const leg of strategy.legs) {
                const intr = leg.type === "CE" ? Math.max(0, px - leg.strike) : Math.max(0, leg.strike - px);
                if (leg.action === "BUY") {
                    pnl += intr - leg.price;
                } else {
                    pnl += leg.price - intr;
                }
            }
            if (strategy.key === "covered_call") {
                pnl += px - spot;
            }
            pts.push({ x: px, y: pnl });
        }

        const ys = pts.map((p) => p.y);
        const yMinRaw = Math.min(...ys, 0);
        const yMaxRaw = Math.max(...ys, 0);
        const ySpan = Math.max(yMaxRaw - yMinRaw, 0.25);
        const yMin = yMinRaw - ySpan * 0.14;
        const yMax = yMaxRaw + ySpan * 0.14;

        const padX = 8;
        const padY = 10;
        const toX = (v) => padX + ((v - xMin) / (xMax - xMin)) * (width - padX * 2);
        const toY = (v) => height - padY - ((v - yMin) / (yMax - yMin)) * (height - padY * 2);
        const y0 = toY(0);

        // Linha de zero
        ctx.strokeStyle = "rgba(238, 240, 245, 0.14)";
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(padX, y0);
        ctx.lineTo(width - padX, y0);
        ctx.stroke();

        // Marcador do spot
        const sx = toX(spot);
        ctx.save();
        ctx.setLineDash([3, 3]);
        ctx.strokeStyle = "rgba(56, 189, 248, 0.55)";
        ctx.beginPath();
        ctx.moveTo(sx, padY);
        ctx.lineTo(sx, height - padY);
        ctx.stroke();
        ctx.restore();

        // Preenchimento positivo / negativo fosco por segmentos
        for (let i = 0; i < pts.length - 1; i++) {
            const p1 = pts[i];
            const p2 = pts[i + 1];
            const x1 = toX(p1.x);
            const y1 = toY(p1.y);
            const x2 = toX(p2.x);
            const y2 = toY(p2.y);
            const midY = (p1.y + p2.y) * 0.5;
            const isPos = midY >= 0;

            ctx.fillStyle = isPos ? "rgba(76, 195, 138, 0.16)" : "rgba(229, 72, 77, 0.16)";
            ctx.beginPath();
            ctx.moveTo(x1, y0);
            ctx.lineTo(x1, y1);
            ctx.lineTo(x2, y2);
            ctx.lineTo(x2, y0);
            ctx.closePath();
            ctx.fill();

            ctx.strokeStyle = isPos ? "#4cc38a" : "#e5484d";
            ctx.lineWidth = 1.75;
            ctx.beginPath();
            ctx.moveTo(x1, y1);
            ctx.lineTo(x2, y2);
            ctx.stroke();
        }

        // Pontos de breakeven
        (strategy.breakevens || []).forEach((be) => {
            if (be >= xMin && be <= xMax) {
                const bx = toX(be);
                ctx.fillStyle = "#eef0f5";
                ctx.beginPath();
                ctx.arc(bx, y0, 3, 0, Math.PI * 2);
                ctx.fill();
            }
        });

        // Rótulo discreto Spot
        ctx.fillStyle = "#7dd3fc";
        ctx.font = '500 10px "IBM Plex Mono", monospace';
        ctx.fillText(`Spot ${spot.toFixed(2)}`, Math.min(Math.max(sx + 4, padX), width - 74), padY + 9);
    }, [strategy, spot]);

    return (
        <canvas
            ref={canvasRef}
            style={{
                width: "100%",
                height: 104,
                display: "block",
                borderRadius: 8,
                border: "1px solid var(--mw-hairline)",
            }}
        />
    );
}

export default function OptionsStrategyRadarPanel({ apiBase = "", authFetch }) {
    const fetcher = authFetch || fetch;

    const [symbol, setSymbol] = useState("PETR4");
    const [customInput, setCustomInput] = useState("");
    const [expiry, setExpiry] = useState("");
    const [lot, setLot] = useState(100);
    const [autoRefresh, setAutoRefresh] = useState(false);
    const [definedRiskOnly, setDefinedRiskOnly] = useState(false);
    const [fitFilter, setFitFilter] = useState("ALL"); // ALL | ACTIONABLE
    const [showScreener, setShowScreener] = useState(true);

    const [data, setData] = useState(null);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState("");

    const [screener, setScreener] = useState(null);
    const [screenerLoading, setScreenerLoading] = useState(false);

    const [cockpitCfg, setCockpitCfg] = useState(() => {
        try {
            const raw = localStorage.getItem(COCKPIT_CFG_KEY);
            return raw ? { ...DEFAULT_COCKPIT_CFG, ...JSON.parse(raw) } : DEFAULT_COCKPIT_CFG;
        } catch {
            return DEFAULT_COCKPIT_CFG;
        }
    });

    const [paperTrades, setPaperTrades] = useState(() => {
        try {
            const raw = localStorage.getItem(PAPER_STORAGE_KEY);
            const parsed = raw ? JSON.parse(raw) : [];
            return Array.isArray(parsed) ? parsed.map((p) => ({ ...p, mode: p.mode || "PAPER" })) : [];
        } catch {
            return [];
        }
    });

    const [closedTrades, setClosedTrades] = useState(() => {
        try {
            const raw = localStorage.getItem(CLOSED_STORAGE_KEY);
            const parsed = raw ? JSON.parse(raw) : [];
            return Array.isArray(parsed) ? parsed : [];
        } catch {
            return [];
        }
    });

    const [liveQuotes, setLiveQuotes] = useState({});
    const [quotesTimestamp, setQuotesTimestamp] = useState("");
    const [journalFilter, setJournalFilter] = useState("ALL"); // ALL | REAL | PAPER
    const [journalTab, setJournalTab] = useState("OPEN"); // OPEN | CLOSED
    const [closingId, setClosingId] = useState(null);
    const [closeForm, setCloseForm] = useState({ exitDebit: "", reason: "TP 50%" });
    const [copiedKey, setCopiedKey] = useState("");

    useEffect(() => {
        try {
            localStorage.setItem(COCKPIT_CFG_KEY, JSON.stringify(cockpitCfg));
        } catch {
            // ignore storage errors
        }
    }, [cockpitCfg]);

    useEffect(() => {
        try {
            localStorage.setItem(PAPER_STORAGE_KEY, JSON.stringify(paperTrades));
        } catch {
            // ignore storage errors
        }
    }, [paperTrades]);

    useEffect(() => {
        try {
            localStorage.setItem(CLOSED_STORAGE_KEY, JSON.stringify(closedTrades));
        } catch {
            // ignore storage errors
        }
    }, [closedTrades]);

    const openTickersKey = useMemo(() => {
        const set = new Set();
        paperTrades.forEach((pt) => {
            (pt.legs || []).forEach((l) => {
                if (l?.ticker) set.add(String(l.ticker).toUpperCase());
            });
        });
        return Array.from(set).sort().join(",");
    }, [paperTrades]);

    const loadOpenQuotes = useCallback(
        async (tickersStr) => {
            if (!tickersStr) return;
            try {
                const res = await fetcher(`${apiBase}/api/options-strategy-radar/quotes?tickers=${encodeURIComponent(tickersStr)}`);
                const json = await res.json();
                if (json?.ok && json.quotes) {
                    setLiveQuotes(json.quotes);
                    setQuotesTimestamp(json.timestamp || "");
                }
            } catch {
                // non-fatal quote refresh failure
            }
        },
        [apiBase, fetcher]
    );

    const loadAnalyze = useCallback(
        async (targetSym, targetExp = "", force = false) => {
            setLoading(true);
            setError("");
            try {
                const params = new URLSearchParams({ symbol: targetSym });
                if (targetExp) params.set("expiry", targetExp);
                if (force) params.set("force", "1");
                const res = await fetcher(`${apiBase}/api/options-strategy-radar/analyze?${params.toString()}`);
                const json = await res.json();
                if (!json.ok) {
                    throw new Error(json.error || `Falha ao analisar ${targetSym}`);
                }
                setData(json);
                setExpiry(json.expiry || "");
            } catch (err) {
                setError(err?.message || "Erro ao consultar radar de opções.");
            } finally {
                setLoading(false);
            }
        },
        [apiBase, fetcher]
    );

    const loadScreener = useCallback(
        async (force = false) => {
            setScreenerLoading(true);
            try {
                const qs = force ? "?force=1" : "";
                const res = await fetcher(`${apiBase}/api/options-strategy-radar/screener${qs}`);
                const json = await res.json();
                if (json && json.ok) {
                    setScreener(json);
                }
            } catch {
                // screener errors are non-fatal
            } finally {
                setScreenerLoading(false);
            }
        },
        [apiBase, fetcher]
    );

    useEffect(() => {
        loadAnalyze("PETR4", "", false);
        loadScreener(false);
    }, [loadAnalyze, loadScreener]);

    useEffect(() => {
        if (openTickersKey) {
            loadOpenQuotes(openTickersKey);
        }
    }, [openTickersKey, loadOpenQuotes]);

    useEffect(() => {
        if (!autoRefresh) return undefined;
        const timer = setInterval(() => {
            loadAnalyze(symbol, expiry, true);
            if (openTickersKey) loadOpenQuotes(openTickersKey);
        }, 60000);
        return () => clearInterval(timer);
    }, [autoRefresh, symbol, expiry, openTickersKey, loadAnalyze, loadOpenQuotes]);

    const handleSelectSymbol = (sym, targetExp = "") => {
        const clean = sym.toUpperCase().trim();
        if (!clean) return;
        setSymbol(clean);
        setExpiry(targetExp);
        loadAnalyze(clean, targetExp, false);
    };

    const handleSelectExpiry = (newExp) => {
        setExpiry(newExp);
        loadAnalyze(symbol, newExp, false);
    };

    const handleCopyOrder = async (text, keyId) => {
        try {
            if (navigator?.clipboard?.writeText) {
                await navigator.clipboard.writeText(text);
            }
            setCopiedKey(keyId);
            setTimeout(() => setCopiedKey((cur) => (cur === keyId ? "" : cur)), 2000);
        } catch {
            // ignore clipboard errors
        }
    };

    const handleRegisterPosition = (payload, overrideLot = null) => {
        const chosenLot = Math.max(1, Number(overrideLot || lot) || 100);
        const mode = cockpitCfg.trackMode || "REAL";
        const entry = {
            id: `${payload.symbol}_${payload.expiry}_${payload.key}_${Date.now()}`,
            mode,
            createdAt: new Date().toLocaleString("pt-BR"),
            symbol: payload.symbol,
            expiry: payload.expiry,
            spotEntry: payload.spotEntry,
            setupId: payload.setupId || payload.key,
            name: payload.name,
            unit: payload.unit || "DEBIT",
            netEntry: Number(payload.net || 0),
            lot: chosenLot,
            tpTargetDebit: payload.tpTargetDebit ?? null,
            slTargetDebit: payload.slTargetDebit ?? null,
            exitDeadlineDate: payload.exitDeadlineDate ?? null,
            exitRule: payload.exitRule || "",
            legs: (payload.legs || []).map((l) => ({
                action: l.action,
                type: l.type,
                strike: l.strike,
                ticker: l.ticker,
                entryPrice: l.price,
            })),
        };
        setPaperTrades((prev) => [entry, ...prev]);
        setJournalTab("OPEN");
    };

    const handleAddPaperTrade = (strat) => {
        if (!data) return;
        handleRegisterPosition(
            {
                key: strat.key,
                setupId: strat.key,
                symbol: data.symbol,
                expiry: data.expiry,
                spotEntry: data.spot,
                name: strat.name,
                unit: strat.unit,
                net: strat.net,
                legs: strat.legs,
            },
            lot
        );
    };

    const handleRemovePaper = (id) => {
        setPaperTrades((prev) => prev.filter((p) => p.id !== id));
    };

    const handleStartClose = (pt, curVal) => {
        const defaultExit = curVal !== null && curVal !== undefined ? Number(curVal).toFixed(2) : Number(pt.netEntry || 0).toFixed(2);
        let defaultReason = "Manual";
        if (pt.tpTargetDebit && curVal >= pt.tpTargetDebit) defaultReason = "TP 50%";
        else if (pt.slTargetDebit && curVal <= pt.slTargetDebit) defaultReason = "SL -50%";
        else if (pt.exitDeadlineDate && getTodayBrtIso() >= pt.exitDeadlineDate) defaultReason = "Prazo D-1 / 5du";
        setClosingId(pt.id);
        setCloseForm({ exitDebit: defaultExit, reason: defaultReason });
    };

    const handleConfirmClose = (pt) => {
        const exitPx = Math.max(0, Number(String(closeForm.exitDebit).replace(",", ".")) || 0);
        const realizedPnl =
            pt.unit === "CREDIT"
                ? (Number(pt.netEntry) - exitPx) * pt.lot
                : (exitPx - Number(pt.netEntry)) * pt.lot;

        const closedRec = {
            ...pt,
            closedAt: new Date().toLocaleString("pt-BR"),
            exitDebit: Number(exitPx.toFixed(2)),
            realizedPnl: Number(realizedPnl.toFixed(2)),
            exitReason: closeForm.reason || "Manual",
        };
        setClosedTrades((prev) => [closedRec, ...prev]);
        setPaperTrades((prev) => prev.filter((p) => p.id !== pt.id));
        setClosingId(null);
    };

    const handleExportClosedCsv = () => {
        if (!closedTrades.length) return;
        const header = "Modo;DataEntrada;DataSaida;Ativo;Vencimento;Setup;Lote;EntradaUnit;SaidaUnit;PnL_BRL;Motivo\n";
        const rows = closedTrades
            .map((t) =>
                [
                    t.mode || "PAPER",
                    t.createdAt,
                    t.closedAt,
                    t.symbol,
                    t.expiry,
                    `"${String(t.name || "").replace(/"/g, "'")}"`,
                    t.lot,
                    Number(t.netEntry || 0).toFixed(2),
                    Number(t.exitDebit || 0).toFixed(2),
                    Number(t.realizedPnl || 0).toFixed(2),
                    `"${String(t.exitReason || "").replace(/"/g, "'")}"`,
                ].join(";")
            )
            .join("\n");
        const blob = new Blob(["\uFEFF" + header + rows], { type: "text/csv;charset=utf-8;" });
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = `cockpit_opcoes_b3_${getTodayBrtIso()}.csv`;
        a.click();
        URL.revokeObjectURL(url);
    };

    const activeMode = cockpitCfg.trackMode || "REAL";
    const currentEquity = useMemo(
        () => calcCurrentEquity(cockpitCfg, closedTrades, activeMode),
        [cockpitCfg, closedTrades, activeMode]
    );
    const currentRiskBudget = useMemo(
        () => calcRiskBudget(cockpitCfg, currentEquity),
        [cockpitCfg, currentEquity]
    );
    const realizedModePnl = useMemo(
        () =>
            closedTrades
                .filter((t) => (t.mode || "PAPER") === activeMode)
                .reduce((acc, t) => acc + Number(t.realizedPnl || 0), 0),
        [closedTrades, activeMode]
    );
    const openInActiveMode = useMemo(
        () => paperTrades.filter((p) => (p.mode || "PAPER") === activeMode),
        [paperTrades, activeMode]
    );
    const openRiskActiveMode = useMemo(
        () => openInActiveMode.reduce((acc, p) => acc + Number(p.netEntry || 0) * Number(p.lot || 0), 0),
        [openInActiveMode]
    );

    const visibleOpportunities = useMemo(() => {
        const list = screener?.validated_opportunities || [];
        if (cockpitCfg.includeStraddle) return list;
        return list.filter((op) => op.id !== "BT_LONG_STRADDLE_35DU");
    }, [screener, cockpitCfg.includeStraddle]);

    const visibleNearOpportunities = useMemo(() => {
        const list = screener?.near_opportunities || [];
        if (cockpitCfg.includeStraddle) return list;
        return list.filter((op) => op.id !== "BT_LONG_STRADDLE_35DU");
    }, [screener, cockpitCfg.includeStraddle]);

    const visibleStrategies = useMemo(() => {
        if (!data?.strategies) return [];
        return data.strategies.filter((s) => {
            if (definedRiskOnly && !s.defined_risk) return false;
            if (fitFilter === "ACTIONABLE" && s.fit !== "recommended" && s.fit !== "viable") return false;
            return true;
        });
    }, [data, definedRiskOnly, fitFilter]);

    const maxOiBar = useMemo(() => {
        if (!data?.oi_view?.length) return 1;
        return Math.max(
            1,
            ...data.oi_view.map((r) => Math.max(r.ce_oi || 0, r.pe_oi || 0))
        );
    }, [data]);

    const priceLookup = useMemo(() => {
        const m = new Map();
        if (data?.all_prices) {
            data.all_prices.forEach(([k, cePx, pePx]) => {
                m.set(`${Number(k).toFixed(2)}|CE`, cePx);
                m.set(`${Number(k).toFixed(2)}|PE`, pePx);
            });
        }
        return m;
    }, [data]);

    const visibleJournalOpen = useMemo(() => {
        if (journalFilter === "ALL") return paperTrades;
        return paperTrades.filter((p) => (p.mode || "PAPER") === journalFilter);
    }, [paperTrades, journalFilter]);

    const visibleJournalClosed = useMemo(() => {
        if (journalFilter === "ALL") return closedTrades;
        return closedTrades.filter((p) => (p.mode || "PAPER") === journalFilter);
    }, [closedTrades, journalFilter]);

    const viewStyle = VIEW_META[data?.view] || VIEW_META.neutral;
    const srcStyle = sourceBadge(data?.data_source);
    const gaugeLeftPct = data ? Math.max(4, Math.min(96, ((Number(data.dir_norm || 0) + 1) / 2) * 100)) : 50;
    const safeLot = Math.max(1, Number(lot) || 100);
    const todayIso = getTodayBrtIso();

    return (
        <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
            {/* Barra de Controles */}
            <section className="mw-card" style={{ padding: "12px 16px", display: "flex", flexDirection: "column", gap: 12 }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
                        <div style={{ display: "flex", alignItems: "center", gap: 8, borderLeft: "2px solid var(--mw-accent)", paddingLeft: 10 }}>
                            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#38bdf8" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
                                <path d="M3 3v18h18" />
                                <path d="m19 9-5 5-4-4-3 3" />
                            </svg>
                            <span style={{ fontSize: 14, fontWeight: 600, color: "var(--mw-text-1)" }}>
                                Radar de Estratégias de Opções · B3
                            </span>
                        </div>

                        <div className="mw-track" role="group" aria-label="Ativos líquidos B3">
                            {QUICK_SYMBOLS.map((sym) => (
                                <button
                                    key={sym}
                                    type="button"
                                    className="mw-btn mw-mono"
                                    data-active={symbol === sym ? "true" : "false"}
                                    onClick={() => handleSelectSymbol(sym)}
                                >
                                    {symbol === sym && <span className="mw-dot-accent" />}
                                    <span>{sym}</span>
                                </button>
                            ))}
                        </div>

                        <form
                            onSubmit={(e) => {
                                e.preventDefault();
                                if (customInput.trim()) {
                                    handleSelectSymbol(customInput);
                                    setCustomInput("");
                                }
                            }}
                            style={{ display: "inline-flex", alignItems: "center", gap: 6 }}
                        >
                            <input
                                type="text"
                                value={customInput}
                                onChange={(e) => setCustomInput(e.target.value.toUpperCase())}
                                placeholder="Outro ativo (ex. B3SA3)"
                                className="mw-mono"
                                style={{
                                    height: 30,
                                    width: 146,
                                    padding: "0 10px",
                                    borderRadius: 6,
                                    border: "1px solid var(--mw-hairline)",
                                    background: "var(--mw-chrome)",
                                    color: "var(--mw-text-1)",
                                    fontSize: 12,
                                }}
                            />
                            <button type="submit" className="mw-btn mw-btn-secondary">
                                Ir
                            </button>
                        </form>
                    </div>

                    <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                        {data && (
                            <span
                                className="mw-mono"
                                style={{
                                    fontSize: 11,
                                    fontWeight: 500,
                                    color: srcStyle.color,
                                    background: srcStyle.bg,
                                    border: `1px solid ${srcStyle.border}`,
                                    padding: "4px 9px",
                                    borderRadius: 6,
                                }}
                            >
                                {srcStyle.label}
                            </span>
                        )}
                        {data?.oi_date && (
                            <span className="mw-mono" style={{ fontSize: 11, color: "var(--mw-text-3)" }}>
                                OI B3: {fmtDateBr(data.oi_date)}
                            </span>
                        )}
                        {data?.timestamp && (
                            <span className="mw-mono" style={{ fontSize: 11, color: "var(--mw-text-3)" }}>
                                {data.timestamp}
                            </span>
                        )}
                    </div>
                </div>

                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
                        <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12, color: "var(--mw-text-2)" }}>
                            <span>Vencimento</span>
                            <select
                                className="mw-select"
                                value={expiry}
                                onChange={(e) => handleSelectExpiry(e.target.value)}
                                disabled={!data?.expiries_meta?.length}
                            >
                                {(data?.expiries_meta || []).map((em) => (
                                    <option key={em.date} value={em.date}>
                                        {fmtDateBr(em.date)} · {em.bdays} du · {em.kind}
                                    </option>
                                ))}
                            </select>
                        </label>

                        <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12, color: "var(--mw-text-2)" }}>
                            <span>Lote base</span>
                            <input
                                type="number"
                                min={1}
                                step={100}
                                value={lot}
                                onChange={(e) => setLot(Math.max(1, Number(e.target.value) || 100))}
                                className="mw-mono"
                                style={{
                                    width: 78,
                                    height: 30,
                                    padding: "0 8px",
                                    borderRadius: 6,
                                    border: "1px solid var(--mw-hairline)",
                                    background: "var(--mw-chrome)",
                                    color: "var(--mw-text-1)",
                                    fontSize: 12,
                                }}
                            />
                        </label>

                        <button
                            type="button"
                            className="mw-btn mw-btn-secondary"
                            data-active={definedRiskOnly ? "true" : "false"}
                            onClick={() => setDefinedRiskOnly((v) => !v)}
                        >
                            Somente risco travado
                        </button>

                        <button
                            type="button"
                            className="mw-btn mw-btn-secondary"
                            data-active={autoRefresh ? "true" : "false"}
                            onClick={() => setAutoRefresh((v) => !v)}
                        >
                            Auto 60s
                        </button>
                    </div>

                    <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                        <button
                            type="button"
                            className="mw-btn mw-btn-secondary"
                            data-active={showScreener ? "true" : "false"}
                            onClick={() => setShowScreener((v) => !v)}
                        >
                            Screener Top 10
                        </button>
                        <button
                            type="button"
                            className="mw-btn mw-btn-secondary"
                            onClick={() => {
                                loadAnalyze(symbol, expiry, true);
                                loadScreener(true);
                                if (openTickersKey) loadOpenQuotes(openTickersKey);
                            }}
                            disabled={loading}
                        >
                            {loading ? "Atualizando..." : "Atualizar"}
                        </button>
                        <button type="button" className="mw-btn mw-btn-secondary" onClick={() => window.print()}>
                            Exportar PDF
                        </button>
                    </div>
                </div>
            </section>

            {/* Seção A: Cockpit de Banca & Teto Operacional */}
            <section className="mw-card" style={{ padding: "14px 16px", borderLeft: "2px solid #4cc38a", display: "flex", flexDirection: "column", gap: 12 }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
                    <div>
                        <h2 style={{ fontSize: 14, fontWeight: 600, color: "var(--mw-text-1)" }}>
                            Cockpit de Banca &amp; Teto Operacional ({cockpitCfg.maxTotalSlots} posições · máx. {cockpitCfg.maxPerSymbol}/ativo)
                        </h2>
                        <span style={{ fontSize: 12, color: "var(--mw-text-3)" }}>
                            Modelo 4A validado (sem BOVA11 na ATM 5du) · dimensionamento automático em múltiplos de 100 opções
                        </span>
                    </div>

                    <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                        <div className="mw-track" role="group" aria-label="Modo da carteira">
                            {["REAL", "PAPER"].map((m) => (
                                <button
                                    key={m}
                                    type="button"
                                    className="mw-btn mw-mono"
                                    data-active={activeMode === m ? "true" : "false"}
                                    onClick={() => setCockpitCfg((c) => ({ ...c, trackMode: m }))}
                                >
                                    {activeMode === m && <span className="mw-dot-accent" />}
                                    <span>{m === "REAL" ? "Carteira REAL" : "Simulado PAPER"}</span>
                                </button>
                            ))}
                        </div>

                        <button
                            type="button"
                            className="mw-btn mw-btn-secondary"
                            data-active={cockpitCfg.includeStraddle ? "true" : "false"}
                            onClick={() => setCockpitCfg((c) => ({ ...c, includeStraddle: !c.includeStraddle }))}
                        >
                            {cockpitCfg.includeStraddle ? "4 Setups (c/ Straddle)" : "3 Travas (sem Straddle)"}
                        </button>
                    </div>
                </div>

                {/* Controles de Banca e Risco + KPIs ao vivo */}
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
                        <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12, color: "var(--mw-text-2)" }}>
                            <span>Banca inicial R$</span>
                            <input
                                type="number"
                                min={1000}
                                step={1000}
                                value={cockpitCfg.initialBankroll}
                                onChange={(e) =>
                                    setCockpitCfg((c) => ({
                                        ...c,
                                        initialBankroll: Math.max(1000, Number(e.target.value) || 20000),
                                    }))
                                }
                                className="mw-mono"
                                style={{
                                    width: 96,
                                    height: 30,
                                    padding: "0 8px",
                                    borderRadius: 6,
                                    border: "1px solid var(--mw-hairline)",
                                    background: "var(--mw-chrome)",
                                    color: "var(--mw-text-1)",
                                    fontSize: 12,
                                }}
                            />
                        </label>

                        <div className="mw-track">
                            <button
                                type="button"
                                className="mw-btn"
                                data-active={cockpitCfg.riskMode === "compound_5pct" ? "true" : "false"}
                                onClick={() => setCockpitCfg((c) => ({ ...c, riskMode: "compound_5pct" }))}
                            >
                                Compostos 5% (teto R$ {fmtInt(cockpitCfg.compoundMaxRisk)})
                            </button>
                            <button
                                type="button"
                                className="mw-btn"
                                data-active={cockpitCfg.riskMode === "fixed_brl" ? "true" : "false"}
                                onClick={() => setCockpitCfg((c) => ({ ...c, riskMode: "fixed_brl" }))}
                            >
                                Risco Fixo (R$)
                            </button>
                        </div>

                        {cockpitCfg.riskMode === "fixed_brl" && (
                            <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12, color: "var(--mw-text-2)" }}>
                                <span>Risco/op R$</span>
                                <input
                                    type="number"
                                    min={100}
                                    step={100}
                                    value={cockpitCfg.fixedRiskBrl}
                                    onChange={(e) =>
                                        setCockpitCfg((c) => ({
                                            ...c,
                                            fixedRiskBrl: Math.max(100, Number(e.target.value) || 1000),
                                        }))
                                    }
                                    className="mw-mono"
                                    style={{
                                        width: 84,
                                        height: 30,
                                        padding: "0 8px",
                                        borderRadius: 6,
                                        border: "1px solid var(--mw-hairline)",
                                        background: "var(--mw-chrome)",
                                        color: "var(--mw-text-1)",
                                        fontSize: 12,
                                    }}
                                />
                            </label>
                        )}
                    </div>

                    <div style={{ display: "grid", gridTemplateColumns: "repeat(5, minmax(112px, auto))", gap: 8, flex: "1 1 auto", maxWidth: 680 }}>
                        <div style={{ padding: "6px 10px", borderRadius: 6, background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)" }}>
                            <div style={{ fontSize: 10, color: "var(--mw-text-3)" }}>Patrimônio ({activeMode})</div>
                            <div className="mw-mono" style={{ fontSize: 13, fontWeight: 600, color: "var(--mw-text-1)" }}>
                                R$ {fmtBrl(currentEquity)}
                            </div>
                        </div>
                        <div style={{ padding: "6px 10px", borderRadius: 6, background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)" }}>
                            <div style={{ fontSize: 10, color: "var(--mw-text-3)" }}>Risco/Op Atual</div>
                            <div className="mw-mono" style={{ fontSize: 13, fontWeight: 600, color: "var(--mw-accent-ink)" }}>
                                R$ {fmtBrl(currentRiskBudget, 0)}
                            </div>
                        </div>
                        <div style={{ padding: "6px 10px", borderRadius: 6, background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)" }}>
                            <div style={{ fontSize: 10, color: "var(--mw-text-3)" }}>Slots Abertos</div>
                            <div
                                className="mw-mono"
                                style={{
                                    fontSize: 13,
                                    fontWeight: 600,
                                    color: openInActiveMode.length >= cockpitCfg.maxTotalSlots ? "var(--mw-neg)" : "var(--mw-pos)",
                                }}
                            >
                                {openInActiveMode.length} / {cockpitCfg.maxTotalSlots}
                            </div>
                        </div>
                        <div style={{ padding: "6px 10px", borderRadius: 6, background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)" }}>
                            <div style={{ fontSize: 10, color: "var(--mw-text-3)" }}>Risco Aberto</div>
                            <div className="mw-mono" style={{ fontSize: 13, fontWeight: 600, color: "var(--mw-text-1)" }}>
                                R$ {fmtBrl(openRiskActiveMode, 0)} ({currentEquity > 0 ? Math.round((openRiskActiveMode / currentEquity) * 100) : 0}%)
                            </div>
                        </div>
                        <div style={{ padding: "6px 10px", borderRadius: 6, background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)" }}>
                            <div style={{ fontSize: 10, color: "var(--mw-text-3)" }}>PnL Realizado</div>
                            <div
                                className="mw-mono"
                                style={{
                                    fontSize: 13,
                                    fontWeight: 600,
                                    color: realizedModePnl >= 0 ? "var(--mw-pos)" : "var(--mw-neg)",
                                }}
                            >
                                {realizedModePnl >= 0 ? "+" : ""}R$ {fmtBrl(realizedModePnl)}
                            </div>
                        </div>
                    </div>
                </div>
            </section>

            {/* Seção B: Oportunidades Validadas Hoje (Multi-Vencimento) */}
            <section className="mw-card" style={{ padding: "14px 16px", display: "flex", flexDirection: "column", gap: 10 }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
                    <div style={{ borderLeft: "2px solid #38bdf8", paddingLeft: 10 }}>
                        <h2 style={{ fontSize: 14, fontWeight: 600, color: "var(--mw-text-1)" }}>
                            Oportunidades Validadas Hoje (Scanner Multi-Vencimento · Prioridade Causal)
                        </h2>
                        <span style={{ fontSize: 12, color: "var(--mw-text-3)" }}>
                            Varre 5 du, 15 du e 35 du nos 10 ativos · prioridade: ITM 15du &gt; Straddle 35du &gt; Bear Put 5du &gt; ATM 5du
                        </span>
                    </div>
                    <span className="mw-mono" style={{ fontSize: 11, color: "var(--mw-text-2)" }}>
                        {visibleOpportunities.length} gatilho(s) ativo(s) agora
                    </span>
                </div>

                {visibleOpportunities.length > 0 ? (
                    <div style={{ overflowX: "auto" }}>
                        <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 12 }}>
                            <thead>
                                <tr style={{ borderBottom: "1px solid var(--mw-hairline)", color: "var(--mw-text-3)", textAlign: "left" }}>
                                    <th style={{ padding: "7px 8px", fontWeight: 500 }}>#</th>
                                    <th style={{ padding: "7px 8px", fontWeight: 500 }}>Ativo</th>
                                    <th style={{ padding: "7px 8px", fontWeight: 500 }}>Setup</th>
                                    <th style={{ padding: "7px 8px", fontWeight: 500 }}>Venc.</th>
                                    <th style={{ padding: "7px 8px", fontWeight: 500 }}>Pernas B3</th>
                                    <th style={{ padding: "7px 8px", fontWeight: 500 }}>Débito &amp; Book</th>
                                    <th style={{ padding: "7px 8px", fontWeight: 500 }}>Lote Sug.</th>
                                    <th style={{ padding: "7px 8px", fontWeight: 500 }}>Alvo TP / Prazo</th>
                                    <th style={{ padding: "7px 8px", fontWeight: 500 }}>Teto 6</th>
                                    <th style={{ padding: "7px 8px", fontWeight: 500, textAlign: "right" }}>Ações</th>
                                </tr>
                            </thead>
                            <tbody>
                                {visibleOpportunities.map((op, idx) => {
                                    const sizing = calcSuggestedLot(op.debit, currentRiskBudget);
                                    const cap = checkCapGuardrail(paperTrades, activeMode, op.symbol, cockpitCfg);
                                    const copyId = `opp_${op.symbol}_${op.id}_${op.expiry}`;
                                    const wideSpread = Number(op.max_leg_spread_pct || 0) > 4.0;
                                    return (
                                        <tr key={copyId} style={{ borderBottom: "1px solid var(--mw-hairline)" }}>
                                            <td className="mw-mono" style={{ padding: "8px", fontWeight: 600, color: "var(--mw-accent-ink)" }}>
                                                #{idx + 1}
                                            </td>
                                            <td className="mw-mono" style={{ padding: "8px", fontWeight: 600, color: "var(--mw-text-1)" }}>
                                                {op.symbol}
                                                <div style={{ fontSize: 10.5, fontWeight: 400, color: "var(--mw-text-3)" }}>
                                                    R$ {fmtBrl(op.spot)}
                                                </div>
                                            </td>
                                            <td style={{ padding: "8px", color: "var(--mw-text-1)", fontWeight: 500 }}>
                                                {op.short_label}
                                                <div className="mw-mono" style={{ fontSize: 10.5, fontWeight: 400, color: "var(--mw-text-3)" }}>
                                                    OOS PF {op.bt_stats?.pf_oos} · WR {op.bt_stats?.wr}%
                                                </div>
                                            </td>
                                            <td className="mw-mono" style={{ padding: "8px", color: "var(--mw-text-2)" }}>
                                                {fmtDateBr(op.expiry).slice(0, 5)} · {op.bdays} du
                                            </td>
                                            <td className="mw-mono" style={{ padding: "8px", fontSize: 11, color: "var(--mw-text-2)" }}>
                                                {(op.legs || [])
                                                    .map((l) => `${l.action === "BUY" ? "+" : "-"}${l.ticker} (${fmtBrl(l.strike)})`)
                                                    .join(" / ")}
                                            </td>
                                            <td className="mw-mono" style={{ padding: "8px" }}>
                                                <div style={{ color: "var(--mw-accent-ink)", fontWeight: 600 }}>
                                                    R$ {fmtBrl(op.debit)}/op
                                                </div>
                                                <span
                                                    style={{
                                                        fontSize: 10,
                                                        color: wideSpread ? "#d4a259" : "#4cc38a",
                                                    }}
                                                >
                                                    {wideSpread ? `Book ${op.max_leg_spread_pct}% (usar mid)` : `Spread ${op.max_leg_spread_pct || 0}% OK`}
                                                </span>
                                            </td>
                                            <td className="mw-mono" style={{ padding: "8px" }}>
                                                <div style={{ color: "var(--mw-text-1)", fontWeight: 600 }}>
                                                    {fmtInt(sizing.lot)} opç.
                                                </div>
                                                <div style={{ fontSize: 10.5, color: sizing.exceedsBudget ? "#d4a259" : "var(--mw-text-3)" }}>
                                                    Risco R$ {fmtBrl(sizing.actualRisk, 0)}
                                                </div>
                                            </td>
                                            <td className="mw-mono" style={{ padding: "8px", fontSize: 11 }}>
                                                <div style={{ color: "var(--mw-pos)" }}>
                                                    TP R$ {fmtBrl(op.tp_target_debit)}
                                                    {op.sl_target_debit ? ` · SL ${fmtBrl(op.sl_target_debit)}` : ""}
                                                </div>
                                                <div style={{ color: "var(--mw-text-3)" }}>
                                                    Prazo {fmtDateBr(op.exit_deadline_date).slice(0, 5)}
                                                </div>
                                            </td>
                                            <td style={{ padding: "8px" }}>
                                                <span
                                                    style={{
                                                        fontSize: 10.5,
                                                        fontWeight: 500,
                                                        color: cap.blocked ? "#e5484d" : "#4cc38a",
                                                        background: cap.blocked ? "#261316" : "#10231b",
                                                        border: `1px solid ${cap.blocked ? "rgba(229, 72, 77, 0.35)" : "rgba(76, 195, 138, 0.35)"}`,
                                                        padding: "2px 7px",
                                                        borderRadius: 5,
                                                        whiteSpace: "nowrap",
                                                    }}
                                                >
                                                    {cap.reason}
                                                </span>
                                            </td>
                                            <td style={{ padding: "8px", textAlign: "right", whiteSpace: "nowrap" }}>
                                                <div style={{ display: "inline-flex", gap: 6 }}>
                                                    <button
                                                        type="button"
                                                        className="mw-btn mw-btn-secondary"
                                                        onClick={() => handleSelectSymbol(op.symbol, op.expiry)}
                                                    >
                                                        Abrir
                                                    </button>
                                                    <button
                                                        type="button"
                                                        className="mw-btn mw-btn-secondary"
                                                        onClick={() => handleCopyOrder(formatOrderTicket(op, op.symbol, op.expiry, sizing), copyId)}
                                                    >
                                                        {copiedKey === copyId ? "Copiado" : "Copiar"}
                                                    </button>
                                                    <button
                                                        type="button"
                                                        className="mw-btn mw-btn-secondary"
                                                        style={
                                                            cap.blocked
                                                                ? { opacity: 0.65, borderColor: "rgba(229, 72, 77, 0.35)" }
                                                                : { borderColor: "rgba(76, 195, 138, 0.45)", color: "#4cc38a" }
                                                        }
                                                        onClick={() =>
                                                            handleRegisterPosition(
                                                                {
                                                                    key: op.id,
                                                                    setupId: op.id,
                                                                    symbol: op.symbol,
                                                                    expiry: op.expiry,
                                                                    spotEntry: op.spot,
                                                                    name: op.name,
                                                                    unit: "DEBIT",
                                                                    net: op.debit,
                                                                    tpTargetDebit: op.tp_target_debit,
                                                                    slTargetDebit: op.sl_target_debit,
                                                                    exitDeadlineDate: op.exit_deadline_date,
                                                                    exitRule: op.exit_rule,
                                                                    legs: op.legs,
                                                                },
                                                                sizing.lot
                                                            )
                                                        }
                                                    >
                                                        + {activeMode}
                                                    </button>
                                                </div>
                                            </td>
                                        </tr>
                                    );
                                })}
                            </tbody>
                        </table>
                    </div>
                ) : (
                    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                        <div style={{ padding: "10px 12px", borderRadius: 6, background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)", fontSize: 12, color: "var(--mw-text-2)" }}>
                            {screenerLoading
                                ? "Varrendo os vencimentos de 5 du, 15 du e 35 du nos 10 ativos..."
                                : "Nenhum dos 4 setups validados disparou todos os critérios agora. Abaixo estão os sinais a apenas 1 critério do gatilho:"}
                        </div>

                        {visibleNearOpportunities.length > 0 && (
                            <div style={{ overflowX: "auto" }}>
                                <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 11.5 }}>
                                    <thead>
                                        <tr style={{ borderBottom: "1px solid var(--mw-hairline)", color: "var(--mw-text-3)", textAlign: "left" }}>
                                            <th style={{ padding: "6px 8px", fontWeight: 500 }}>Ativo</th>
                                            <th style={{ padding: "6px 8px", fontWeight: 500 }}>Setup Próximo</th>
                                            <th style={{ padding: "6px 8px", fontWeight: 500 }}>Venc.</th>
                                            <th style={{ padding: "6px 8px", fontWeight: 500 }}>Critério Faltante (1)</th>
                                            <th style={{ padding: "6px 8px", fontWeight: 500, textAlign: "right" }}>Abrir</th>
                                        </tr>
                                    </thead>
                                    <tbody>
                                        {visibleNearOpportunities.slice(0, 6).map((nop) => {
                                            const missingCrit = (nop.criteria || []).find((c) => !c.ok);
                                            return (
                                                <tr key={`${nop.symbol}_${nop.id}_${nop.expiry}`} style={{ borderBottom: "1px solid var(--mw-hairline)" }}>
                                                    <td className="mw-mono" style={{ padding: "6px 8px", fontWeight: 600, color: "var(--mw-text-1)" }}>
                                                        {nop.symbol}
                                                    </td>
                                                    <td style={{ padding: "6px 8px", color: "var(--mw-text-2)" }}>{nop.short_label}</td>
                                                    <td className="mw-mono" style={{ padding: "6px 8px", color: "var(--mw-text-3)" }}>
                                                        {fmtDateBr(nop.expiry).slice(0, 5)} · {nop.bdays} du
                                                    </td>
                                                    <td style={{ padding: "6px 8px", color: "#d4a259" }}>
                                                        {missingCrit ? `${missingCrit.label} (atual: ${missingCrit.actual})` : "—"}
                                                    </td>
                                                    <td style={{ padding: "6px 8px", textAlign: "right" }}>
                                                        <button
                                                            type="button"
                                                            className="mw-btn mw-btn-secondary"
                                                            onClick={() => handleSelectSymbol(nop.symbol, nop.expiry)}
                                                        >
                                                            Inspecionar
                                                        </button>
                                                    </td>
                                                </tr>
                                            );
                                        })}
                                    </tbody>
                                </table>
                            </div>
                        )}
                    </div>
                )}
            </section>

            {error && (
                <div
                    className="mw-card"
                    style={{
                        padding: "10px 16px",
                        background: "var(--mw-neg-bg)",
                        borderColor: "rgba(229, 72, 77, 0.35)",
                        color: "var(--mw-neg)",
                        fontSize: 12,
                    }}
                >
                    {error}
                </div>
            )}

            {/* Screener dos 10 ativos */}
            {showScreener && (
                <section className="mw-card" style={{ padding: "14px 16px" }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10, gap: 8, flexWrap: "wrap" }}>
                        <div>
                            <h2 style={{ fontSize: 14, fontWeight: 600, color: "var(--mw-text-1)" }}>
                                Screener dos 10 ativos com maior liquidez em opções
                            </h2>
                            <span style={{ fontSize: 12, color: "var(--mw-text-3)" }}>
                                Ranking por setups ativos e confiança · clique em uma linha ou badge de vencimento para abrir
                            </span>
                        </div>
                        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                            {screener?.generated && (
                                <span className="mw-mono" style={{ fontSize: 11, color: "var(--mw-text-3)" }}>
                                    {screener.generated}
                                </span>
                            )}
                            <button
                                type="button"
                                className="mw-btn mw-btn-secondary"
                                onClick={() => loadScreener(true)}
                                disabled={screenerLoading}
                            >
                                {screenerLoading ? "Varrendo..." : "Reescanear"}
                            </button>
                        </div>
                    </div>

                    <div style={{ overflowX: "auto" }}>
                        <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 12 }}>
                            <thead>
                                <tr style={{ borderBottom: "1px solid var(--mw-hairline)", color: "var(--mw-text-3)", textAlign: "left" }}>
                                    <th style={{ padding: "8px 10px", fontWeight: 500 }}>Ativo</th>
                                    <th style={{ padding: "8px 10px", fontWeight: 500 }}>Spot</th>
                                    <th style={{ padding: "8px 10px", fontWeight: 500 }}>Var. Dia</th>
                                    <th style={{ padding: "8px 10px", fontWeight: 500 }}>Viés</th>
                                    <th style={{ padding: "8px 10px", fontWeight: 500 }}>Confiança</th>
                                    <th style={{ padding: "8px 10px", fontWeight: 500 }}>PCR</th>
                                    <th style={{ padding: "8px 10px", fontWeight: 500 }}>IV / VRP / IVR</th>
                                    <th style={{ padding: "8px 10px", fontWeight: 500 }}>Mov. Esp.</th>
                                    <th style={{ padding: "8px 10px", fontWeight: 500 }}>Put / Call Wall</th>
                                    <th style={{ padding: "8px 10px", fontWeight: 500 }}>Venc.</th>
                                    <th style={{ padding: "8px 10px", fontWeight: 500 }}>Setup Validado 4A</th>
                                    <th style={{ padding: "8px 10px", fontWeight: 500 }}>Estratégia #1</th>
                                </tr>
                            </thead>
                            <tbody>
                                {!screener?.rows?.length ? (
                                    <tr>
                                        <td colSpan={12} style={{ padding: "14px 10px", color: "var(--mw-text-3)" }}>
                                            {screenerLoading ? "Carregando screener dos 10 ativos..." : "Sem linhas no screener."}
                                        </td>
                                    </tr>
                                ) : (
                                    screener.rows.map((r) => {
                                        const vm = VIEW_META[r.view] || VIEW_META.neutral;
                                        const isSelected = r.symbol === symbol;
                                        const activeDetails = (r.validated_active_details || []).filter(
                                            (ad) => cockpitCfg.includeStraddle || ad.id !== "BT_LONG_STRADDLE_35DU"
                                        );
                                        return (
                                            <tr
                                                key={r.symbol}
                                                onClick={() => handleSelectSymbol(r.symbol)}
                                                style={{
                                                    cursor: "pointer",
                                                    borderBottom: "1px solid var(--mw-hairline)",
                                                    background: isSelected ? "var(--mw-raised)" : "transparent",
                                                }}
                                            >
                                                <td className="mw-mono" style={{ padding: "8px 10px", fontWeight: 600, color: isSelected ? "var(--mw-accent)" : "var(--mw-text-1)" }}>
                                                    {r.symbol}
                                                </td>
                                                <td className="mw-mono" style={{ padding: "8px 10px", color: "var(--mw-text-1)" }}>
                                                    R$ {fmtBrl(r.spot)}
                                                </td>
                                                <td
                                                    className="mw-mono"
                                                    style={{
                                                        padding: "8px 10px",
                                                        color: (r.chg1d || 0) >= 0 ? "var(--mw-pos)" : "var(--mw-neg)",
                                                    }}
                                                >
                                                    {r.chg1d !== null && r.chg1d !== undefined ? `${r.chg1d >= 0 ? "+" : ""}${fmtBrl(r.chg1d)}%` : "—"}
                                                </td>
                                                <td style={{ padding: "8px 10px" }}>
                                                    <span
                                                        style={{
                                                            fontSize: 11,
                                                            fontWeight: 500,
                                                            color: vm.color,
                                                            background: vm.bg,
                                                            padding: "2px 7px",
                                                            borderRadius: 5,
                                                        }}
                                                    >
                                                        {r.view_label}
                                                    </span>
                                                </td>
                                                <td className="mw-mono" style={{ padding: "8px 10px", color: "var(--mw-text-1)", fontWeight: 500 }}>
                                                    {r.conf}%
                                                </td>
                                                <td className="mw-mono" style={{ padding: "8px 10px", color: "var(--mw-text-2)" }}>
                                                    {r.pcr !== null ? fmtBrl(r.pcr, 2) : "—"}
                                                </td>
                                                <td className="mw-mono" style={{ padding: "8px 10px", color: "var(--mw-text-2)" }}>
                                                    {fmtBrl(r.atm_iv, 1)}% / {r.vrp !== undefined && r.vrp !== null ? `${r.vrp >= 0 ? "+" : ""}${fmtBrl(r.vrp, 1)}` : "—"} / {r.iv_rank60 !== undefined && r.iv_rank60 !== null ? `${Math.round(r.iv_rank60)}%` : "—"}
                                                </td>
                                                <td className="mw-mono" style={{ padding: "8px 10px", color: "var(--mw-text-2)" }}>
                                                    ±{fmtBrl(r.em_pct, 2)}%
                                                </td>
                                                <td className="mw-mono" style={{ padding: "8px 10px", color: "var(--mw-text-2)" }}>
                                                    {fmtBrl(r.support)} / {fmtBrl(r.resistance)}
                                                </td>
                                                <td className="mw-mono" style={{ padding: "8px 10px", color: "var(--mw-text-3)" }}>
                                                    {r.bdays} du
                                                </td>
                                                <td style={{ padding: "8px 10px" }}>
                                                    {activeDetails.length > 0 ? (
                                                        <div style={{ display: "flex", gap: 4, flexWrap: "wrap" }}>
                                                            {activeDetails.map((ad) => (
                                                                <button
                                                                    key={`${r.symbol}_${ad.id}_${ad.expiry}`}
                                                                    type="button"
                                                                    onClick={(e) => {
                                                                        e.stopPropagation();
                                                                        handleSelectSymbol(r.symbol, ad.expiry);
                                                                    }}
                                                                    style={{
                                                                        fontSize: 11,
                                                                        fontWeight: 500,
                                                                        color: "#4cc38a",
                                                                        background: "#10231b",
                                                                        border: "1px solid rgba(76, 195, 138, 0.35)",
                                                                        padding: "2px 7px",
                                                                        borderRadius: 5,
                                                                        cursor: "pointer",
                                                                        whiteSpace: "nowrap",
                                                                    }}
                                                                >
                                                                    {ad.short_label} ({ad.bdays} du)
                                                                </button>
                                                            ))}
                                                        </div>
                                                    ) : r.validated_active_count > 0 && cockpitCfg.includeStraddle ? (
                                                        <span
                                                            style={{
                                                                fontSize: 11,
                                                                fontWeight: 500,
                                                                color: "#4cc38a",
                                                                background: "#10231b",
                                                                border: "1px solid rgba(76, 195, 138, 0.35)",
                                                                padding: "2px 7px",
                                                                borderRadius: 5,
                                                                whiteSpace: "nowrap",
                                                            }}
                                                        >
                                                            {(r.validated_active || []).join(", ")}
                                                        </span>
                                                    ) : r.asset_tier === "LOW_PX" ? (
                                                        <span style={{ fontSize: 11, color: "var(--mw-text-3)" }}>
                                                            Ticket &lt; R$ 25
                                                        </span>
                                                    ) : (
                                                        <span style={{ fontSize: 11, color: "var(--mw-text-3)" }}>
                                                            Aguardando
                                                        </span>
                                                    )}
                                                </td>
                                                <td style={{ padding: "8px 10px", color: "var(--mw-text-1)", fontWeight: 500 }}>
                                                    {r.top_strategy}
                                                </td>
                                            </tr>
                                        );
                                    })
                                )}
                            </tbody>
                        </table>
                    </div>
                </section>
            )}

            {/* Diagnóstico em 3 Cards */}
            {data && (
                <section
                    style={{
                        display: "grid",
                        gridTemplateColumns: "repeat(auto-fit, minmax(290px, 1fr))",
                        gap: 16,
                    }}
                >
                    {/* Card 1: Viés e Muros */}
                    <div className="mw-card" style={{ padding: 16, borderLeft: `2px solid ${viewStyle.color}` }}>
                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 8 }}>
                            <div>
                                <div style={{ fontSize: 11, color: "var(--mw-text-3)", marginBottom: 4 }}>
                                    Leitura do ativo · {data.symbol}
                                </div>
                                <div style={{ fontSize: 19, fontWeight: 600, color: viewStyle.color }}>
                                    {data.view_label}
                                </div>
                            </div>
                            <span
                                className="mw-mono"
                                style={{
                                    fontSize: 11,
                                    fontWeight: 500,
                                    color: viewStyle.color,
                                    background: viewStyle.bg,
                                    padding: "3px 8px",
                                    borderRadius: 6,
                                }}
                            >
                                Confiança {data.confidence}%
                            </span>
                        </div>

                        {/* Gauge */}
                        <div style={{ marginTop: 14 }}>
                            <div
                                style={{
                                    position: "relative",
                                    height: 8,
                                    borderRadius: 999,
                                    background: "var(--mw-chrome)",
                                    border: "1px solid var(--mw-hairline)",
                                }}
                            >
                                <div
                                    style={{
                                        position: "absolute",
                                        left: "50%",
                                        top: -2,
                                        bottom: -2,
                                        width: 1,
                                        background: "var(--mw-hairline-strong)",
                                    }}
                                />
                                <div
                                    style={{
                                        position: "absolute",
                                        left: `${gaugeLeftPct}%`,
                                        top: "50%",
                                        transform: "translate(-50%, -50%)",
                                        width: 12,
                                        height: 12,
                                        borderRadius: "50%",
                                        background: viewStyle.color,
                                        border: "2px solid var(--mw-card)",
                                    }}
                                />
                            </div>
                            <div style={{ display: "flex", justifyContent: "space-between", marginTop: 5, fontSize: 11, color: "var(--mw-text-3)" }}>
                                <span>Baixista</span>
                                <span className="mw-mono">Vol score {data.vol_score}</span>
                                <span>Altista</span>
                            </div>
                        </div>

                        {data.event && (
                            <div
                                style={{
                                    marginTop: 10,
                                    padding: "6px 10px",
                                    borderRadius: 6,
                                    background: "#211d17",
                                    border: "1px solid rgba(212, 162, 89, 0.35)",
                                    color: "#d4a259",
                                    fontSize: 11.5,
                                }}
                            >
                                Alerta de evento / IV curta esticada ou vencimento muito próximo
                            </div>
                        )}

                        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8, marginTop: 12 }}>
                            <div style={{ padding: "8px 10px", borderRadius: 8, background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)" }}>
                                <div style={{ fontSize: 11, color: "var(--mw-text-3)" }}>Put Wall (Suporte)</div>
                                <div className="mw-mono" style={{ fontSize: 13, fontWeight: 600, color: "var(--mw-pos)", marginTop: 2 }}>
                                    R$ {fmtBrl(data.support)}
                                </div>
                                {data.support2 && (
                                    <div className="mw-mono" style={{ fontSize: 11, color: "var(--mw-text-3)" }}>
                                        2º nível: R$ {fmtBrl(data.support2)}
                                    </div>
                                )}
                            </div>
                            <div style={{ padding: "8px 10px", borderRadius: 8, background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)" }}>
                                <div style={{ fontSize: 11, color: "var(--mw-text-3)" }}>Call Wall (Resistência)</div>
                                <div className="mw-mono" style={{ fontSize: 13, fontWeight: 600, color: "var(--mw-neg)", marginTop: 2 }}>
                                    R$ {fmtBrl(data.resistance)}
                                </div>
                                {data.resistance2 && (
                                    <div className="mw-mono" style={{ fontSize: 11, color: "var(--mw-text-3)" }}>
                                        2º nível: R$ {fmtBrl(data.resistance2)}
                                    </div>
                                )}
                            </div>
                        </div>
                    </div>

                    {/* Card 2: KPIs ao vivo */}
                    <div className="mw-card" style={{ padding: 16 }}>
                        <h2 style={{ fontSize: 13, fontWeight: 600, color: "var(--mw-text-1)", marginBottom: 10 }}>
                            Painel de sinais · {data.symbol}
                        </h2>
                        <div style={{ display: "grid", gridTemplateColumns: "repeat(3, minmax(0, 1fr))", gap: 8 }}>
                            {[
                                ["Spot", `R$ ${fmtBrl(data.spot)}`, "var(--mw-text-1)"],
                                [
                                    "Var. Dia",
                                    data.trend?.available ? `${data.trend.chg1d >= 0 ? "+" : ""}${fmtBrl(data.trend.chg1d)}%` : "—",
                                    (data.trend?.chg1d || 0) >= 0 ? "var(--mw-pos)" : "var(--mw-neg)",
                                ],
                                ["Strike ATM", `R$ ${fmtBrl(data.atm)}`, "var(--mw-accent-ink)"],
                                ["EMA 20 / 50", data.trend?.ema20 ? `${fmtBrl(data.trend.ema20)} / ${fmtBrl(data.trend.ema50)}` : "—", "var(--mw-text-2)"],
                                ["RSI-14", data.trend?.rsi14 ?? "—", "var(--mw-text-1)"],
                                ["PCR (OI)", data.pcr !== null ? fmtBrl(data.pcr, 2) : "—", "var(--mw-text-1)"],
                                ["IV ATM", `${fmtBrl(data.atm_iv, 1)}%`, "var(--mw-accent-ink)"],
                                ["RV-20 / VRP", `${fmtBrl(data.rv20, 1)}% / ${data.vrp >= 0 ? "+" : ""}${fmtBrl(data.vrp, 1)}`, (data.vrp || 0) >= 3 ? "var(--mw-pos)" : (data.vrp || 0) <= 0 ? "var(--mw-accent-ink)" : "var(--mw-text-2)"],
                                ["IV Rank 60d", `${Math.round(data.iv_rank60 ?? 50)}%`, (data.iv_rank60 ?? 50) >= 50 ? "var(--mw-flip)" : "var(--mw-accent-ink)"],
                                ["IV Mensal", data.term_iv ? `${fmtBrl(data.term_iv, 1)}%` : "—", "var(--mw-text-2)"],
                                ["Mov. Esperado", `±${fmtBrl(data.em_pct, 2)}% (R$ ${fmtBrl(data.straddle_pts)})`, "var(--mw-flip)"],
                                ["Ticket BT 4A", data.asset_tier === "HIGH_PX" ? ">= R$ 25 (Apto)" : "< R$ 25 (Slippage alto)", data.asset_tier === "HIGH_PX" ? "var(--mw-pos)" : "var(--mw-flip)"],
                            ].map(([lbl, val, col]) => (
                                <div key={lbl} style={{ padding: "7px 9px", borderRadius: 8, background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)" }}>
                                    <div style={{ fontSize: 10.5, color: "var(--mw-text-3)" }}>{lbl}</div>
                                    <div className="mw-mono" style={{ fontSize: 12, fontWeight: 600, color: col, marginTop: 2 }}>
                                        {val}
                                    </div>
                                </div>
                            ))}
                        </div>
                        <div style={{ display: "flex", justifyContent: "space-between", marginTop: 10, fontSize: 11, color: "var(--mw-text-3)" }} className="mw-mono">
                            <span>Calls OI: {fmtInt(data.tot_ce_oi)} ({data.ce_uncovered_pct ?? 0}% desc.)</span>
                            <span>Puts OI: {fmtInt(data.tot_pe_oi)} ({data.pe_uncovered_pct ?? 0}% desc.)</span>
                        </div>
                    </div>

                    {/* Card 3: Razões */}
                    <div className="mw-card" style={{ padding: 16 }}>
                        <h2 style={{ fontSize: 13, fontWeight: 600, color: "var(--mw-text-1)", marginBottom: 10 }}>
                            Por que esse viés
                        </h2>
                        <ul style={{ margin: 0, paddingLeft: 16, display: "flex", flexDirection: "column", gap: 6, fontSize: 12, color: "var(--mw-text-2)" }}>
                            {(data.reasons?.length ? data.reasons : ["Sinais mistos entre tendência e posicionamento de OI."]).map((reason, idx) => (
                                <li key={idx} style={{ lineHeight: 1.45 }}>
                                    {reason}
                                </li>
                            ))}
                        </ul>
                    </div>
                </section>
            )}

            {/* Seção D: Setups Validados em Backtest 4A (Walk-Forward 2023-2026) */}
            {data?.validated_setups?.length > 0 && (
                <section style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
                        <div style={{ borderLeft: "2px solid var(--mw-pos)", paddingLeft: 10 }}>
                            <h2 style={{ fontSize: 15, fontWeight: 600, color: "var(--mw-text-1)" }}>
                                Setups Validados em Backtest (4 Anos · Walk-Forward 2023–2026)
                            </h2>
                            <span style={{ fontSize: 12, color: "var(--mw-text-3)" }}>
                                Padrões aprovados em 2023–24, 2025 e 2026 após custos reais · {data.validated_active_count || 0} ativo(s) neste vencimento · risco-alvo R$ {fmtBrl(currentRiskBudget, 0)}
                            </span>
                        </div>
                        {data.asset_tier === "LOW_PX" && (
                            <span
                                style={{
                                    fontSize: 11,
                                    color: "#d4a259",
                                    background: "#211d17",
                                    border: "1px solid rgba(212, 162, 89, 0.35)",
                                    padding: "4px 9px",
                                    borderRadius: 6,
                                }}
                            >
                                Spot abaixo de R$ 25: travas sofrem slippage elevado no BT (apenas Trava Alta ITM 15du inclui todos os ativos)
                            </span>
                        )}
                    </div>

                    <div
                        style={{
                            display: "grid",
                            gridTemplateColumns: "repeat(auto-fit, minmax(310px, 1fr))",
                            gap: 12,
                        }}
                    >
                        {data.validated_setups
                            .filter((vs) => cockpitCfg.includeStraddle || vs.id !== "BT_LONG_STRADDLE_35DU")
                            .map((vs) => {
                                const stMeta =
                                    vs.status === "ACTIVE"
                                        ? { label: "Setup Ativo", color: "#4cc38a", bg: "#10231b", border: "rgba(76, 195, 138, 0.45)" }
                                        : vs.status === "WATCH"
                                        ? { label: "Aguardando filtro", color: "#d4a259", bg: "#211d17", border: "rgba(212, 162, 89, 0.35)" }
                                        : { label: "Outro vencimento", color: "var(--mw-text-3)", bg: "var(--mw-chrome)", border: "var(--mw-hairline)" };

                                const sizing = calcSuggestedLot(vs.debit, currentRiskBudget);
                                const cap = checkCapGuardrail(paperTrades, activeMode, data.symbol, cockpitCfg);
                                const copyKey = `vs_${data.symbol}_${vs.id}_${data.expiry}`;
                                const wideBook = Number(vs.max_leg_spread_pct || 0) > 4.0;

                                return (
                                    <article
                                        key={vs.id}
                                        className="mw-card"
                                        style={{
                                            padding: 14,
                                            display: "flex",
                                            flexDirection: "column",
                                            gap: 10,
                                            borderColor: stMeta.border,
                                            borderLeft: `2px solid ${stMeta.color}`,
                                        }}
                                    >
                                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 8 }}>
                                            <div>
                                                <div style={{ fontSize: 11, color: "var(--mw-text-3)" }}>
                                                    #{vs.priority_rank || "—"} · {vs.category} · Janela {vs.dte_window}
                                                </div>
                                                <h3 style={{ margin: "2px 0 0", fontSize: 13.5, fontWeight: 600, color: "var(--mw-text-1)" }}>
                                                    {vs.name}
                                                </h3>
                                            </div>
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
                                        </div>

                                        {/* Checklist de critérios */}
                                        <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                                            {vs.criteria.map((cr, idx) => (
                                                <div
                                                    key={idx}
                                                    style={{
                                                        display: "flex",
                                                        justifyContent: "space-between",
                                                        alignItems: "center",
                                                        gap: 8,
                                                        fontSize: 11.5,
                                                    }}
                                                >
                                                    <span style={{ display: "inline-flex", alignItems: "center", gap: 6, color: cr.ok ? "var(--mw-text-1)" : "var(--mw-text-3)" }}>
                                                        {cr.ok ? (
                                                            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="#4cc38a" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                                                                <path d="M20 6 9 17l-5-5" />
                                                            </svg>
                                                        ) : (
                                                            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="#848da2" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round">
                                                                <path d="M18 6 6 18M6 6l12 12" />
                                                            </svg>
                                                        )}
                                                        <span>{cr.label}</span>
                                                    </span>
                                                    <span className="mw-mono" style={{ color: cr.ok ? "var(--mw-pos)" : "var(--mw-text-3)", fontWeight: 500 }}>
                                                        {cr.actual}
                                                    </span>
                                                </div>
                                            ))}
                                        </div>

                                        {/* Pernas reais ou atalho para vencimento compatível */}
                                        {vs.status === "OTHER_DTE" && vs.suggested_expiry ? (
                                            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", padding: "8px 10px", borderRadius: 6, background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)", gap: 8 }}>
                                                <span className="mw-mono" style={{ fontSize: 11.5, color: "var(--mw-text-2)" }}>
                                                    Compatível em {fmtDateBr(vs.suggested_expiry)} ({vs.suggested_bdays} du)
                                                </span>
                                                <button
                                                    type="button"
                                                    className="mw-btn mw-btn-secondary"
                                                    onClick={() => handleSelectExpiry(vs.suggested_expiry)}
                                                >
                                                    Abrir venc. {fmtDateBr(vs.suggested_expiry).slice(0, 5)}
                                                </button>
                                            </div>
                                        ) : vs.legs?.length > 0 ? (
                                            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                                                <div style={{ overflowX: "auto" }}>
                                                    <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 11 }}>
                                                        <tbody>
                                                            {vs.legs.map((leg, lIdx) => (
                                                                <tr key={lIdx} style={{ borderBottom: "1px solid var(--mw-hairline)" }}>
                                                                    <td className="mw-mono" style={{ padding: "4px 2px", fontWeight: 600, color: leg.action === "BUY" ? "var(--mw-pos)" : "var(--mw-neg)" }}>
                                                                        {leg.action === "BUY" ? "COMPRA" : "VENDA"} {leg.type === "CE" ? "C" : "P"}
                                                                    </td>
                                                                    <td className="mw-mono" style={{ padding: "4px 2px", color: "var(--mw-text-1)" }}>
                                                                        {leg.ticker}
                                                                    </td>
                                                                    <td className="mw-mono" style={{ padding: "4px 2px", color: "var(--mw-text-2)" }}>
                                                                        K {fmtBrl(leg.strike)}
                                                                    </td>
                                                                    <td className="mw-mono" style={{ padding: "4px 2px", color: "var(--mw-accent-ink)", textAlign: "right" }}>
                                                                        R$ {fmtBrl(leg.price)}
                                                                    </td>
                                                                </tr>
                                                            ))}
                                                        </tbody>
                                                    </table>
                                                </div>

                                                <div style={{ display: "grid", gridTemplateColumns: "repeat(3, minmax(0, 1fr))", gap: 6 }}>
                                                    <div style={{ padding: "5px 7px", borderRadius: 6, background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)" }}>
                                                        <div style={{ fontSize: 10, color: "var(--mw-text-3)" }}>Lote Sug. (R$ {fmtBrl(currentRiskBudget, 0)})</div>
                                                        <div className="mw-mono" style={{ fontSize: 11.5, fontWeight: 600, color: "var(--mw-accent-ink)" }}>
                                                            {fmtInt(sizing.lot)} · R$ {fmtBrl(sizing.actualRisk, 0)}
                                                        </div>
                                                    </div>
                                                    <div style={{ padding: "5px 7px", borderRadius: 6, background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)" }}>
                                                        <div style={{ fontSize: 10, color: "var(--mw-text-3)" }}>Alvo TP50 · Saída Máx</div>
                                                        <div className="mw-mono" style={{ fontSize: 11.5, fontWeight: 600, color: "var(--mw-pos)" }}>
                                                            R$ {fmtBrl(vs.tp_target_debit)} · {fmtDateBr(vs.exit_deadline_date).slice(0, 5)}
                                                        </div>
                                                    </div>
                                                    <div style={{ padding: "5px 7px", borderRadius: 6, background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)" }}>
                                                        <div style={{ fontSize: 10, color: "var(--mw-text-3)" }}>Book · R/R</div>
                                                        <div className="mw-mono" style={{ fontSize: 11.5, fontWeight: 600, color: wideBook ? "#d4a259" : "var(--mw-text-1)" }}>
                                                            {vs.max_leg_spread_pct || 0}% · {vs.rr_ratio !== null ? `${fmtBrl(vs.rr_ratio)}x` : "Vol"}
                                                        </div>
                                                    </div>
                                                </div>
                                            </div>
                                        ) : null}

                                        <div style={{ fontSize: 11, color: "var(--mw-text-2)", padding: "5px 8px", borderRadius: 6, background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)" }}>
                                            Saída validada: <strong style={{ fontWeight: 500, color: "var(--mw-text-1)" }}>{vs.exit_rule}</strong>
                                            {vs.sl_target_debit ? ` (Stop R$ ${fmtBrl(vs.sl_target_debit)}/op)` : ""}
                                        </div>

                                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6, marginTop: "auto", flexWrap: "wrap" }}>
                                            <span className="mw-mono" style={{ fontSize: 10.5, color: "var(--mw-text-3)" }}>
                                                4A PF {vs.bt_stats.pf_4y} · OOS {vs.bt_stats.pf_oos} · Stress {vs.bt_stats.pf_stress}
                                            </span>
                                            {vs.legs?.length > 0 && (
                                                <div style={{ display: "inline-flex", gap: 6 }}>
                                                    <button
                                                        type="button"
                                                        className="mw-btn mw-btn-secondary"
                                                        onClick={() => handleCopyOrder(formatOrderTicket(vs, data.symbol, data.expiry, sizing), copyKey)}
                                                    >
                                                        {copiedKey === copyKey ? "Copiado" : "Copiar Ordem"}
                                                    </button>
                                                    <button
                                                        type="button"
                                                        className="mw-btn mw-btn-secondary"
                                                        title={cap.reason}
                                                        style={cap.blocked ? { opacity: 0.65, borderColor: "rgba(229, 72, 77, 0.35)" } : undefined}
                                                        onClick={() =>
                                                            handleRegisterPosition(
                                                                {
                                                                    key: vs.id,
                                                                    setupId: vs.id,
                                                                    symbol: data.symbol,
                                                                    expiry: data.expiry,
                                                                    spotEntry: data.spot,
                                                                    name: vs.name,
                                                                    unit: "DEBIT",
                                                                    net: vs.debit,
                                                                    tpTargetDebit: vs.tp_target_debit,
                                                                    slTargetDebit: vs.sl_target_debit,
                                                                    exitDeadlineDate: vs.exit_deadline_date,
                                                                    exitRule: vs.exit_rule,
                                                                    legs: vs.legs,
                                                                },
                                                                sizing.lot
                                                            )
                                                        }
                                                    >
                                                        + {activeMode} ({fmtInt(sizing.lot)})
                                                    </button>
                                                </div>
                                            )}
                                        </div>
                                    </article>
                                );
                            })}
                    </div>
                </section>
            )}

            {/* Seção E: Posições Abertas & Diário Realizado (Sempre Visível c/ Mark-to-Market Ao Vivo) */}
            <section className="mw-card" style={{ padding: "14px 16px", display: "flex", flexDirection: "column", gap: 10 }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
                    <div>
                        <h2 style={{ fontSize: 14, fontWeight: 600, color: "var(--mw-text-1)" }}>
                            Posições Abertas &amp; Diário Realizado ({paperTrades.length} abertas · {closedTrades.length} encerradas)
                        </h2>
                        <span style={{ fontSize: 12, color: "var(--mw-text-3)" }}>
                            Mark-to-market automático para todas as posições abertas via /quotes {quotesTimestamp ? `· ${quotesTimestamp}` : ""}
                        </span>
                    </div>

                    <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                        <div className="mw-track">
                            <button
                                type="button"
                                className="mw-btn"
                                data-active={journalTab === "OPEN" ? "true" : "false"}
                                onClick={() => setJournalTab("OPEN")}
                            >
                                Abertas ({paperTrades.length})
                            </button>
                            <button
                                type="button"
                                className="mw-btn"
                                data-active={journalTab === "CLOSED" ? "true" : "false"}
                                onClick={() => setJournalTab("CLOSED")}
                            >
                                Histórico ({closedTrades.length})
                            </button>
                        </div>

                        <div className="mw-track">
                            {["ALL", "REAL", "PAPER"].map((flt) => (
                                <button
                                    key={flt}
                                    type="button"
                                    className="mw-btn mw-mono"
                                    data-active={journalFilter === flt ? "true" : "false"}
                                    onClick={() => setJournalFilter(flt)}
                                >
                                    {flt === "ALL" ? "Todas" : flt}
                                </button>
                            ))}
                        </div>

                        {closedTrades.length > 0 && (
                            <button type="button" className="mw-btn mw-btn-secondary" onClick={handleExportClosedCsv}>
                                Exportar CSV
                            </button>
                        )}
                    </div>
                </div>

                {journalTab === "OPEN" ? (
                    visibleJournalOpen.length === 0 ? (
                        <div style={{ padding: "12px", borderRadius: 6, background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)", fontSize: 12, color: "var(--mw-text-3)" }}>
                            Nenhuma posição aberta neste filtro. Clique em <strong style={{ color: "var(--mw-text-1)", fontWeight: 500 }}>+ REAL</strong> ou <strong style={{ color: "var(--mw-text-1)", fontWeight: 500 }}>+ PAPER</strong> em qualquer oportunidade ou card para acompanhar o alvo TP 50%, stop e prazo ao vivo.
                        </div>
                    ) : (
                        <div style={{ overflowX: "auto" }}>
                            <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 12 }}>
                                <thead>
                                    <tr style={{ borderBottom: "1px solid var(--mw-hairline)", color: "var(--mw-text-3)", textAlign: "left" }}>
                                        <th style={{ padding: "6px 8px", fontWeight: 500 }}>Carteira</th>
                                        <th style={{ padding: "6px 8px", fontWeight: 500 }}>Ativo / Venc.</th>
                                        <th style={{ padding: "6px 8px", fontWeight: 500 }}>Estratégia</th>
                                        <th style={{ padding: "6px 8px", fontWeight: 500 }}>Pernas B3</th>
                                        <th style={{ padding: "6px 8px", fontWeight: 500 }}>Lote</th>
                                        <th style={{ padding: "6px 8px", fontWeight: 500 }}>Entrada</th>
                                        <th style={{ padding: "6px 8px", fontWeight: 500 }}>P&amp;L Atual</th>
                                        <th style={{ padding: "6px 8px", fontWeight: 500 }}>Status Saída</th>
                                        <th style={{ padding: "6px 8px", fontWeight: 500, textAlign: "right" }}>Ações</th>
                                    </tr>
                                </thead>
                                <tbody>
                                    {visibleJournalOpen.map((pt) => {
                                        const isLoaded = data && data.symbol === pt.symbol && data.expiry === pt.expiry;
                                        let curVal = 0;
                                        let allFound = true;
                                        let wideLiveSpread = false;

                                        for (const leg of pt.legs || []) {
                                            const q = liveQuotes[String(leg.ticker || "").toUpperCase()];
                                            let px = q ? Number(q.mid || q.last || 0) : null;
                                            if (q && Number(q.spread_pct || 0) > 5.0) {
                                                wideLiveSpread = true;
                                            }
                                            if ((px === null || px <= 0) && isLoaded) {
                                                const localPx = priceLookup.get(`${Number(leg.strike).toFixed(2)}|${leg.type}`);
                                                if (localPx !== undefined && localPx !== null && localPx > 0) {
                                                    px = Number(localPx);
                                                }
                                            }
                                            if (px === null || px === undefined || px <= 0) {
                                                allFound = false;
                                                break;
                                            }
                                            curVal += leg.action === "BUY" ? px : -px;
                                        }

                                        let pnlTotal = null;
                                        if (allFound) {
                                            const entryVal = pt.unit === "CREDIT" ? pt.netEntry : -pt.netEntry;
                                            pnlTotal = (curVal - entryVal) * pt.lot;
                                        }

                                        let tpPct = null;
                                        if (allFound && pt.tpTargetDebit && pt.tpTargetDebit > pt.netEntry) {
                                            tpPct = Math.round(((curVal - pt.netEntry) / (pt.tpTargetDebit - pt.netEntry)) * 100);
                                        }

                                        let alertBadge = { label: "Em aberto", color: "var(--mw-text-2)", bg: "var(--mw-chrome)", border: "var(--mw-hairline)" };
                                        if (allFound && pt.tpTargetDebit && curVal >= pt.tpTargetDebit) {
                                            alertBadge = { label: "BATEU TP 50%", color: "#4cc38a", bg: "#10231b", border: "rgba(76, 195, 138, 0.45)" };
                                        } else if (allFound && pt.slTargetDebit && curVal <= pt.slTargetDebit) {
                                            alertBadge = { label: "BATEU STOP -50%", color: "#e5484d", bg: "#261316", border: "rgba(229, 72, 77, 0.45)" };
                                        } else if (pt.exitDeadlineDate && todayIso >= pt.exitDeadlineDate) {
                                            alertBadge = { label: "SAIR HOJE (Prazo)", color: "#d4a259", bg: "#211d17", border: "rgba(212, 162, 89, 0.45)" };
                                        }

                                        const ptMode = pt.mode || "PAPER";

                                        return (
                                            <tr key={pt.id} style={{ borderBottom: "1px solid var(--mw-hairline)" }}>
                                                <td style={{ padding: "6px 8px" }}>
                                                    <span
                                                        className="mw-mono"
                                                        style={{
                                                            fontSize: 10.5,
                                                            fontWeight: 500,
                                                            color: ptMode === "REAL" ? "#4cc38a" : "#38bdf8",
                                                            background: ptMode === "REAL" ? "#10231b" : "rgba(56, 189, 248, 0.12)",
                                                            padding: "2px 6px",
                                                            borderRadius: 4,
                                                        }}
                                                    >
                                                        {ptMode}
                                                    </span>
                                                </td>
                                                <td className="mw-mono" style={{ padding: "6px 8px", color: "var(--mw-text-1)" }}>
                                                    {pt.symbol} · {fmtDateBr(pt.expiry).slice(0, 5)}
                                                </td>
                                                <td style={{ padding: "6px 8px", color: "var(--mw-text-1)", fontWeight: 500 }}>
                                                    {pt.name}
                                                    {pt.tpTargetDebit && (
                                                        <div className="mw-mono" style={{ fontSize: 10.5, fontWeight: 400, color: "var(--mw-text-3)" }}>
                                                            TP R$ {fmtBrl(pt.tpTargetDebit)} · Prazo {fmtDateBr(pt.exitDeadlineDate).slice(0, 5)}
                                                        </div>
                                                    )}
                                                </td>
                                                <td className="mw-mono" style={{ padding: "6px 8px", color: "var(--mw-text-2)", fontSize: 11 }}>
                                                    {(pt.legs || []).map((l) => `${l.action === "BUY" ? "+" : "-"}${l.ticker}`).join(" / ")}
                                                </td>
                                                <td className="mw-mono" style={{ padding: "6px 8px", color: "var(--mw-text-2)" }}>
                                                    {fmtInt(pt.lot)}
                                                </td>
                                                <td className="mw-mono" style={{ padding: "6px 8px", color: "var(--mw-text-2)" }}>
                                                    {pt.unit === "CREDIT" ? "Créd." : "Déb."} R$ {fmtBrl(pt.netEntry * pt.lot)}
                                                    <div style={{ fontSize: 10, color: "var(--mw-text-3)" }}>R$ {fmtBrl(pt.netEntry)}/op</div>
                                                </td>
                                                <td
                                                    className="mw-mono"
                                                    style={{
                                                        padding: "6px 8px",
                                                        fontWeight: 600,
                                                        color: pnlTotal === null ? "var(--mw-text-3)" : pnlTotal >= 0 ? "var(--mw-pos)" : "var(--mw-neg)",
                                                    }}
                                                >
                                                    {pnlTotal === null ? "Sem cotação" : `${pnlTotal >= 0 ? "+" : ""}R$ ${fmtBrl(pnlTotal)}`}
                                                    {allFound && (
                                                        <div style={{ fontSize: 10, fontWeight: 400, color: "var(--mw-text-3)" }}>
                                                            Atual R$ {fmtBrl(curVal)}/op {tpPct !== null ? `(${tpPct}% TP)` : ""}
                                                            {wideLiveSpread ? " · Spread largo" : ""}
                                                        </div>
                                                    )}
                                                </td>
                                                <td style={{ padding: "6px 8px" }}>
                                                    <span
                                                        style={{
                                                            fontSize: 10.5,
                                                            fontWeight: 500,
                                                            color: alertBadge.color,
                                                            background: alertBadge.bg,
                                                            border: `1px solid ${alertBadge.border}`,
                                                            padding: "2px 7px",
                                                            borderRadius: 5,
                                                            whiteSpace: "nowrap",
                                                        }}
                                                    >
                                                        {alertBadge.label}
                                                    </span>
                                                </td>
                                                <td style={{ padding: "6px 8px", textAlign: "right", whiteSpace: "nowrap" }}>
                                                    {closingId === pt.id ? (
                                                        <div style={{ display: "inline-flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                                                            <input
                                                                type="text"
                                                                value={closeForm.exitDebit}
                                                                onChange={(e) => setCloseForm((f) => ({ ...f, exitDebit: e.target.value }))}
                                                                className="mw-mono"
                                                                title="Preço unitário de saída"
                                                                style={{
                                                                    width: 64,
                                                                    height: 26,
                                                                    padding: "0 6px",
                                                                    borderRadius: 5,
                                                                    border: "1px solid var(--mw-hairline)",
                                                                    background: "var(--mw-chrome)",
                                                                    color: "var(--mw-text-1)",
                                                                    fontSize: 11,
                                                                }}
                                                            />
                                                            <select
                                                                className="mw-select"
                                                                value={closeForm.reason}
                                                                onChange={(e) => setCloseForm((f) => ({ ...f, reason: e.target.value }))}
                                                                style={{ height: 26, fontSize: 11 }}
                                                            >
                                                                <option value="TP 50%">TP 50%</option>
                                                                <option value="SL -50%">SL -50%</option>
                                                                <option value="Prazo D-1 / 5du">Prazo</option>
                                                                <option value="Manual">Manual</option>
                                                            </select>
                                                            <button type="button" className="mw-btn mw-btn-secondary" style={{ color: "#4cc38a" }} onClick={() => handleConfirmClose(pt)}>
                                                                Salvar
                                                            </button>
                                                            <button type="button" className="mw-btn mw-btn-secondary" onClick={() => setClosingId(null)}>
                                                                Cancelar
                                                            </button>
                                                        </div>
                                                    ) : (
                                                        <div style={{ display: "inline-flex", gap: 6 }}>
                                                            <button
                                                                type="button"
                                                                className="mw-btn mw-btn-secondary"
                                                                onClick={() => handleStartClose(pt, allFound ? curVal : pt.netEntry)}
                                                            >
                                                                Encerrar
                                                            </button>
                                                            <button
                                                                type="button"
                                                                className="mw-btn mw-btn-secondary"
                                                                onClick={() => handleRemovePaper(pt.id)}
                                                            >
                                                                Excluir
                                                            </button>
                                                        </div>
                                                    )}
                                                </td>
                                            </tr>
                                        );
                                    })}
                                </tbody>
                            </table>
                        </div>
                    )
                ) : visibleJournalClosed.length === 0 ? (
                    <div style={{ padding: "12px", borderRadius: 6, background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)", fontSize: 12, color: "var(--mw-text-3)" }}>
                        Nenhuma operação encerrada registrada ainda. Ao clicar em <strong style={{ color: "var(--mw-text-1)", fontWeight: 500 }}>Encerrar</strong> numa posição aberta, o resultado realizado atualiza automaticamente sua banca e fica salvo aqui.
                    </div>
                ) : (
                    <div style={{ overflowX: "auto" }}>
                        <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 12 }}>
                            <thead>
                                <tr style={{ borderBottom: "1px solid var(--mw-hairline)", color: "var(--mw-text-3)", textAlign: "left" }}>
                                    <th style={{ padding: "6px 8px", fontWeight: 500 }}>Carteira</th>
                                    <th style={{ padding: "6px 8px", fontWeight: 500 }}>Encerramento</th>
                                    <th style={{ padding: "6px 8px", fontWeight: 500 }}>Ativo / Venc.</th>
                                    <th style={{ padding: "6px 8px", fontWeight: 500 }}>Estratégia</th>
                                    <th style={{ padding: "6px 8px", fontWeight: 500 }}>Lote</th>
                                    <th style={{ padding: "6px 8px", fontWeight: 500 }}>Ent. → Saída</th>
                                    <th style={{ padding: "6px 8px", fontWeight: 500 }}>PnL Realizado</th>
                                    <th style={{ padding: "6px 8px", fontWeight: 500 }}>Motivo</th>
                                </tr>
                            </thead>
                            <tbody>
                                {visibleJournalClosed.map((ct) => {
                                    const cMode = ct.mode || "PAPER";
                                    return (
                                        <tr key={ct.id} style={{ borderBottom: "1px solid var(--mw-hairline)" }}>
                                            <td style={{ padding: "6px 8px" }}>
                                                <span
                                                    className="mw-mono"
                                                    style={{
                                                        fontSize: 10.5,
                                                        fontWeight: 500,
                                                        color: cMode === "REAL" ? "#4cc38a" : "#38bdf8",
                                                        background: cMode === "REAL" ? "#10231b" : "rgba(56, 189, 248, 0.12)",
                                                        padding: "2px 6px",
                                                        borderRadius: 4,
                                                    }}
                                                >
                                                    {cMode}
                                                </span>
                                            </td>
                                            <td className="mw-mono" style={{ padding: "6px 8px", color: "var(--mw-text-3)", fontSize: 11 }}>
                                                {ct.closedAt}
                                            </td>
                                            <td className="mw-mono" style={{ padding: "6px 8px", color: "var(--mw-text-1)" }}>
                                                {ct.symbol} · {fmtDateBr(ct.expiry).slice(0, 5)}
                                            </td>
                                            <td style={{ padding: "6px 8px", color: "var(--mw-text-2)" }}>{ct.name}</td>
                                            <td className="mw-mono" style={{ padding: "6px 8px", color: "var(--mw-text-2)" }}>{fmtInt(ct.lot)}</td>
                                            <td className="mw-mono" style={{ padding: "6px 8px", color: "var(--mw-text-2)" }}>
                                                R$ {fmtBrl(ct.netEntry)} → R$ {fmtBrl(ct.exitDebit)}
                                            </td>
                                            <td
                                                className="mw-mono"
                                                style={{
                                                    padding: "6px 8px",
                                                    fontWeight: 600,
                                                    color: Number(ct.realizedPnl) >= 0 ? "var(--mw-pos)" : "var(--mw-neg)",
                                                }}
                                            >
                                                {Number(ct.realizedPnl) >= 0 ? "+" : ""}R$ {fmtBrl(ct.realizedPnl)}
                                            </td>
                                            <td style={{ padding: "6px 8px", color: "var(--mw-text-3)" }}>{ct.exitReason}</td>
                                        </tr>
                                    );
                                })}
                            </tbody>
                        </table>
                    </div>
                )}
            </section>

            {/* Saída Principal: Estratégias Ranqueadas */}
            {data && (
                <section style={{ display: "flex", flexDirection: "column", gap: 12 }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
                        <div>
                            <h2 style={{ fontSize: 15, fontWeight: 600, color: "var(--mw-text-1)" }}>
                                Estratégias ranqueadas para {data.symbol} ({fmtDateBr(data.expiry)} · {data.bdays} du)
                            </h2>
                            <span style={{ fontSize: 12, color: "var(--mw-text-3)" }}>
                                Valores financeiros multiplicados pelo lote base de {fmtInt(safeLot)} opções · Selic {(Number(data.selic_rate || 0.1475) * 100).toFixed(2)}% a.a.
                            </span>
                        </div>

                        <div className="mw-track">
                            <button
                                type="button"
                                className="mw-btn"
                                data-active={fitFilter === "ALL" ? "true" : "false"}
                                onClick={() => setFitFilter("ALL")}
                            >
                                Todas ({data.strategies?.length || 0})
                            </button>
                            <button
                                type="button"
                                className="mw-btn"
                                data-active={fitFilter === "ACTIONABLE" ? "true" : "false"}
                                onClick={() => setFitFilter("ACTIONABLE")}
                            >
                                Recomendadas e viáveis
                            </button>
                        </div>
                    </div>

                    <div
                        style={{
                            display: "grid",
                            gridTemplateColumns: "repeat(auto-fit, minmax(360px, 1fr))",
                            gap: 14,
                        }}
                    >
                        {visibleStrategies.map((st) => {
                            const fm = FIT_META[st.fit] || FIT_META.viable;
                            const netTotal = st.net * safeLot;
                            const maxProfitTotal = st.maxProfit !== null && st.maxProfit !== undefined ? st.maxProfit * safeLot : null;
                            const maxLossTotal = st.maxLoss !== null && st.maxLoss !== undefined ? st.maxLoss * safeLot : null;

                            return (
                                <article
                                    key={st.key}
                                    className="mw-card rb-card"
                                    style={{
                                        padding: 14,
                                        display: "flex",
                                        flexDirection: "column",
                                        gap: 10,
                                        borderColor: st.fit === "recommended" ? fm.border : "var(--mw-hairline)",
                                        opacity: st.fit === "avoid" ? 0.78 : 1,
                                    }}
                                >
                                    {/* Header */}
                                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 8 }}>
                                        <div>
                                            <div style={{ fontSize: 11, color: "var(--mw-text-3)" }}>
                                                Estratégia {GROUP_PT[st.group] || st.group}
                                            </div>
                                            <h3 style={{ margin: "2px 0 0", fontSize: 14, fontWeight: 600, color: "var(--mw-text-1)" }}>
                                                {st.name}
                                            </h3>
                                        </div>
                                        <div style={{ display: "flex", alignItems: "center", gap: 6, flexShrink: 0 }}>
                                            {!st.defined_risk && (
                                                <span
                                                    style={{
                                                        fontSize: 10.5,
                                                        fontWeight: 500,
                                                        color: "#e5484d",
                                                        background: "#261316",
                                                        border: "1px solid rgba(229, 72, 77, 0.35)",
                                                        padding: "2px 7px",
                                                        borderRadius: 5,
                                                    }}
                                                >
                                                    Risco ilimitado
                                                </span>
                                            )}
                                            <span
                                                style={{
                                                    fontSize: 11,
                                                    fontWeight: 500,
                                                    color: fm.color,
                                                    background: fm.bg,
                                                    border: `1px solid ${fm.border}`,
                                                    padding: "2px 8px",
                                                    borderRadius: 5,
                                                }}
                                            >
                                                {fm.label}
                                            </span>
                                        </div>
                                    </div>

                                    <div style={{ fontSize: 11.5, color: "var(--mw-text-2)", lineHeight: 1.45 }}>
                                        <span style={{ color: fm.color, fontWeight: 500 }}>{st.fit_note}.</span> {st.why}
                                    </div>

                                    {/* Pernas reais da B3 */}
                                    <div style={{ overflowX: "auto" }}>
                                        <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 11.5 }}>
                                            <thead>
                                                <tr style={{ borderBottom: "1px solid var(--mw-hairline)", color: "var(--mw-text-3)", textAlign: "left" }}>
                                                    <th style={{ padding: "5px 4px", fontWeight: 500 }}>Ação</th>
                                                    <th style={{ padding: "5px 4px", fontWeight: 500 }}>Código B3</th>
                                                    <th style={{ padding: "5px 4px", fontWeight: 500 }}>Strike</th>
                                                    <th style={{ padding: "5px 4px", fontWeight: 500 }}>Prêmio</th>
                                                    <th style={{ padding: "5px 4px", fontWeight: 500 }}>IV</th>
                                                    <th style={{ padding: "5px 4px", fontWeight: 500, textAlign: "right" }}>OI</th>
                                                </tr>
                                            </thead>
                                            <tbody>
                                                {st.legs.map((leg, i) => (
                                                    <tr key={i} style={{ borderBottom: "1px solid var(--mw-hairline)" }}>
                                                        <td
                                                            className="mw-mono"
                                                            style={{
                                                                padding: "5px 4px",
                                                                fontWeight: 600,
                                                                color: leg.action === "BUY" ? "var(--mw-pos)" : "var(--mw-neg)",
                                                            }}
                                                        >
                                                            {leg.action === "BUY" ? "COMPRA" : "VENDA"} {leg.type === "CE" ? "C" : "P"}
                                                        </td>
                                                        <td className="mw-mono" style={{ padding: "5px 4px", color: "var(--mw-text-1)" }}>
                                                            {leg.ticker}{leg.american ? " (A)" : ""}
                                                        </td>
                                                        <td className="mw-mono" style={{ padding: "5px 4px", color: "var(--mw-text-1)" }}>
                                                            R$ {fmtBrl(leg.strike)}
                                                        </td>
                                                        <td className="mw-mono" style={{ padding: "5px 4px", color: "var(--mw-accent-ink)" }}>
                                                            R$ {fmtBrl(leg.price)}
                                                        </td>
                                                        <td className="mw-mono" style={{ padding: "5px 4px", color: "var(--mw-text-2)" }}>
                                                            {fmtBrl(leg.iv, 1)}%
                                                        </td>
                                                        <td className="mw-mono" style={{ padding: "5px 4px", color: "var(--mw-text-3)", textAlign: "right" }}>
                                                            {fmtInt(leg.oi)}
                                                        </td>
                                                    </tr>
                                                ))}
                                            </tbody>
                                        </table>
                                    </div>

                                    {/* Métricas Financeiras */}
                                    <div style={{ display: "grid", gridTemplateColumns: "repeat(4, minmax(0, 1fr))", gap: 6 }}>
                                        <div style={{ padding: "6px 8px", borderRadius: 6, background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)" }}>
                                            <div style={{ fontSize: 10, color: "var(--mw-text-3)" }}>
                                                {st.unit === "CREDIT" ? "Crédito líq." : "Débito líq."}
                                            </div>
                                            <div className="mw-mono" style={{ fontSize: 11.5, fontWeight: 600, color: st.unit === "CREDIT" ? "var(--mw-pos)" : "var(--mw-accent-ink)" }}>
                                                R$ {fmtBrl(netTotal)}
                                            </div>
                                            <div className="mw-mono" style={{ fontSize: 10, color: "var(--mw-text-3)" }}>
                                                R$ {fmtBrl(st.net)}/op
                                            </div>
                                        </div>

                                        <div style={{ padding: "6px 8px", borderRadius: 6, background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)" }}>
                                            <div style={{ fontSize: 10, color: "var(--mw-text-3)" }}>Lucro Máx.</div>
                                            <div className="mw-mono" style={{ fontSize: 11.5, fontWeight: 600, color: "var(--mw-pos)" }}>
                                                {maxProfitTotal !== null ? `R$ ${fmtBrl(maxProfitTotal)}` : st.maxProfitNote || "Ilimitado"}
                                            </div>
                                        </div>

                                        <div style={{ padding: "6px 8px", borderRadius: 6, background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)" }}>
                                            <div style={{ fontSize: 10, color: "var(--mw-text-3)" }}>Perda Máx.</div>
                                            <div className="mw-mono" style={{ fontSize: 11.5, fontWeight: 600, color: "var(--mw-neg)" }}>
                                                {maxLossTotal !== null ? `R$ ${fmtBrl(maxLossTotal)}` : st.maxLossNote || "Ilimitado"}
                                            </div>
                                        </div>

                                        <div style={{ padding: "6px 8px", borderRadius: 6, background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)" }}>
                                            <div style={{ fontSize: 10, color: "var(--mw-text-3)" }}>POP / Breakeven</div>
                                            <div className="mw-mono" style={{ fontSize: 11.5, fontWeight: 600, color: "var(--mw-text-1)" }}>
                                                {st.pop !== null && st.pop !== undefined ? `${st.pop}%` : "—"}
                                            </div>
                                            <div className="mw-mono" style={{ fontSize: 10, color: "var(--mw-text-3)" }}>
                                                {(st.breakevens || []).map((b) => fmtBrl(b)).join(" / ") || "—"}
                                            </div>
                                        </div>
                                    </div>

                                    {/* Payoff Canvas */}
                                    <StrategyPayoffCanvas strategy={st} spot={data.spot} />

                                    {/* Gregas + Botão Registrar */}
                                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
                                        <div className="mw-mono" style={{ fontSize: 11, color: "var(--mw-text-3)", display: "flex", gap: 10, flexWrap: "wrap" }}>
                                            <span>Δ {fmtBrl(st.greeks.delta * safeLot, 1)}</span>
                                            <span>Γ {fmtBrl(st.greeks.gamma * safeLot, 2)}</span>
                                            <span style={{ color: st.greeks.theta >= 0 ? "var(--mw-pos)" : "var(--mw-neg)" }}>
                                                Θ R$ {fmtBrl(st.greeks.theta * safeLot, 2)}/du
                                            </span>
                                            <span>Vega R$ {fmtBrl(st.greeks.vega * safeLot, 2)}</span>
                                        </div>
                                        <button
                                            type="button"
                                            className="mw-btn mw-btn-secondary"
                                            onClick={() => handleAddPaperTrade(st)}
                                        >
                                            + {activeMode} ({fmtInt(safeLot)})
                                        </button>
                                    </div>

                                    {st.alerts?.length > 0 && (
                                        <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                                            {st.alerts.map((al, aIdx) => (
                                                <div
                                                    key={aIdx}
                                                    style={{
                                                        fontSize: 11,
                                                        color: "#d4a259",
                                                        background: "#211d17",
                                                        border: "1px solid rgba(212, 162, 89, 0.28)",
                                                        padding: "4px 8px",
                                                        borderRadius: 6,
                                                    }}
                                                >
                                                    {al}
                                                </div>
                                            ))}
                                        </div>
                                    )}
                                </article>
                            );
                        })}
                    </div>
                </section>
            )}

            {/* Mapa de Open Interest por Strike */}
            {data?.oi_view?.length > 0 && (
                <section className="mw-card" style={{ padding: "14px 16px" }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10, flexWrap: "wrap", gap: 8 }}>
                        <div>
                            <h2 style={{ fontSize: 14, fontWeight: 600, color: "var(--mw-text-1)" }}>
                                Mapa de Open Interest perto do ATM · {data.symbol}
                            </h2>
                            <span style={{ fontSize: 12, color: "var(--mw-text-3)" }}>
                                Call OI (esquerda, vermelho) vs Put OI (direita, verde) · variação D-1 vs D-2 e fluxo
                            </span>
                        </div>
                        <span className="mw-mono" style={{ fontSize: 11, color: "var(--mw-text-3)" }}>
                            ATM R$ {fmtBrl(data.atm)} · Put Wall R$ {fmtBrl(data.support)} · Call Wall R$ {fmtBrl(data.resistance)}
                        </span>
                    </div>

                    <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                        {data.oi_view.map((row) => {
                            const isAtm = Math.abs(row.strike - data.atm) < 0.01;
                            const isSup = Math.abs(row.strike - data.support) < 0.01;
                            const isRes = Math.abs(row.strike - data.resistance) < 0.01;
                            const cePctW = Math.round(((row.ce_oi || 0) / maxOiBar) * 100);
                            const pePctW = Math.round(((row.pe_oi || 0) / maxOiBar) * 100);

                            return (
                                <div
                                    key={row.strike}
                                    style={{
                                        display: "grid",
                                        gridTemplateColumns: "92px 1fr 94px 1fr 92px",
                                        alignItems: "center",
                                        gap: 8,
                                        padding: "3px 6px",
                                        borderRadius: 6,
                                        background: isAtm ? "var(--mw-raised)" : "transparent",
                                        fontSize: 11.5,
                                    }}
                                >
                                    <div className="mw-mono" style={{ textAlign: "right", color: "var(--mw-text-3)", fontSize: 11 }}>
                                        {fmtInt(row.ce_oi)}
                                        {row.ce_chg !== 0 && (
                                            <span style={{ color: row.ce_chg > 0 ? "var(--mw-neg)" : "var(--mw-text-3)", marginLeft: 4 }}>
                                                ({row.ce_chg > 0 ? "+" : ""}{fmtInt(row.ce_chg)})
                                            </span>
                                        )}
                                    </div>

                                    <div style={{ display: "flex", justifyContent: "flex-end", alignItems: "center", height: 12, background: "var(--mw-chrome)", borderRadius: 4, overflow: "hidden" }}>
                                        <div style={{ width: `${cePctW}%`, height: "100%", background: isRes ? "#e5484d" : "rgba(229, 72, 77, 0.55)" }} />
                                    </div>

                                    <div
                                        className="mw-mono"
                                        style={{
                                            textAlign: "center",
                                            fontWeight: isAtm || isSup || isRes ? 600 : 400,
                                            color: isAtm ? "var(--mw-accent)" : isSup ? "var(--mw-pos)" : isRes ? "var(--mw-neg)" : "var(--mw-text-1)",
                                        }}
                                    >
                                        {fmtBrl(row.strike)}
                                        {isAtm ? " ATM" : isSup ? " PW" : isRes ? " CW" : ""}
                                    </div>

                                    <div style={{ display: "flex", justifyContent: "flex-start", alignItems: "center", height: 12, background: "var(--mw-chrome)", borderRadius: 4, overflow: "hidden" }}>
                                        <div style={{ width: `${pePctW}%`, height: "100%", background: isSup ? "#4cc38a" : "rgba(76, 195, 138, 0.55)" }} />
                                    </div>

                                    <div className="mw-mono" style={{ textAlign: "left", color: "var(--mw-text-3)", fontSize: 11 }}>
                                        {fmtInt(row.pe_oi)}
                                        {row.pe_chg !== 0 && (
                                            <span style={{ color: row.pe_chg > 0 ? "var(--mw-pos)" : "var(--mw-text-3)", marginLeft: 4 }}>
                                                ({row.pe_chg > 0 ? "+" : ""}{fmtInt(row.pe_chg)})
                                            </span>
                                        )}
                                    </div>
                                </div>
                            );
                        })}
                    </div>
                </section>
            )}

            {/* Playbook de Referência */}
            <section style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(230px, 1fr))", gap: 12 }}>
                {PLAYBOOK.map((pb) => {
                    const active = data?.view === pb.id;
                    const vm = VIEW_META[pb.id];
                    return (
                        <div
                            key={pb.id}
                            className="mw-card"
                            style={{
                                padding: 12,
                                borderColor: active ? "var(--mw-accent-border)" : "var(--mw-hairline)",
                                borderLeft: active ? `2px solid ${vm.color}` : undefined,
                            }}
                        >
                            <div style={{ fontSize: 12.5, fontWeight: 600, color: active ? vm.color : "var(--mw-text-1)", marginBottom: 8 }}>
                                {pb.title}
                            </div>
                            <div style={{ display: "flex", flexDirection: "column", gap: 5, fontSize: 11.5 }}>
                                {pb.items.map(([k, desc]) => (
                                    <div key={k} style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
                                        <span style={{ color: "var(--mw-text-1)", fontWeight: 500 }}>{k}</span>
                                        <span style={{ color: "var(--mw-text-3)", textAlign: "right" }}>{desc}</span>
                                    </div>
                                ))}
                            </div>
                        </div>
                    );
                })}
            </section>
        </div>
    );
}
