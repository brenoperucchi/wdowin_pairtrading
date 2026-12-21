import { useState, useEffect, useRef, useCallback, useMemo } from "react";
import OptionsMontageSimulator from "./OptionsMontageSimulator";
import OptionsChainModal from "./OptionsChainModal";
import OptionsValidatedPortfolioTab from "./OptionsValidatedPortfolioTab";
import OpenPositionChartPanel from "./OpenPositionChartPanel";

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
    trackMode: "PAPER", // "PAPER" (simulado manual) + AUTO_RADAR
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

function bookBadgeMeta(status) {
    if (status === "BOOK_OK") {
        return { label: "BOOK OK", color: "#4cc38a", bg: "#10231b", border: "rgba(76, 195, 138, 0.35)" };
    }
    if (status === "SPREAD_LARGO") {
        return { label: "SPREAD LARGO", color: "#d4a259", bg: "#211d17", border: "rgba(212, 162, 89, 0.35)" };
    }
    if (status === "EOD_REF") {
        return { label: "REF. EOD", color: "#38bdf8", bg: "rgba(56, 189, 248, 0.12)", border: "rgba(56, 189, 248, 0.34)" };
    }
    return { label: "SEM BOOK 2P", color: "#e5484d", bg: "#261316", border: "rgba(229, 72, 77, 0.35)" };
}

function legStatusShort(qs) {
    if (qs === "LIVE_BOOK") return "Book";
    if (qs === "LAST_ONLY") return "Só último";
    if (qs === "BS_THEORETICAL") return "Teór. BS";
    if (qs === "EOD_STALE") return "EOD";
    return "Sem cot.";
}

function normalizeJournalRow(row) {
    if (!row || typeof row !== "object") return row;
    const netExec = Number(row.entry_net_exec ?? row.netEntry ?? 0);
    return {
        ...row,
        createdAt: row.created_at_brt || row.createdAt || "—",
        closedAt: row.closed_at_brt || row.closedAt || "—",
        spotEntry: row.spot_entry ?? row.spotEntry ?? null,
        setupId: row.setup_id || row.setupId || row.strategy_id,
        netEntry: netExec,
        entryNetMid: Number(row.entry_net_mid ?? row.entryNetMid ?? netExec),
        entrySpreadCostUnit: Number(row.entry_spread_cost_unit ?? row.entrySpreadCostUnit ?? 0),
        bookStatusEntry: row.book_status_entry || row.bookStatusEntry || "MANUAL",
        tpTargetDebit: row.tp_target_debit ?? row.tpTargetDebit ?? null,
        slTargetDebit: row.sl_target_debit ?? row.slTargetDebit ?? null,
        exitDeadlineDate: row.exit_deadline_date ?? row.exitDeadlineDate ?? null,
        exitRule: row.exit_rule || row.exitRule || "",
        exitDebit: row.exit_unit ?? row.exitDebit ?? null,
        realizedPnl: row.realized_pnl_brl ?? row.realizedPnl ?? null,
        exitReason: row.exit_reason || row.exitReason || "",
    };
}

function computeConservativeMtm(pt, liveQuotes, priceLookup, loadedData) {
    const legs = pt.legs || [];
    const lot = Number(pt.lot || 100);
    const unit = String(pt.unit || "DEBIT").toUpperCase();
    const netEntry = Number(pt.entry_net_exec ?? pt.netEntry ?? 0);
    const isLoaded = loadedData && loadedData.symbol === pt.symbol && loadedData.expiry === pt.expiry;

    const mtmLegs = [];
    let allLiveBook = legs.length > 0;
    let allMidOk = legs.length > 0;
    let maxSpread = 0;

    for (const leg of legs) {
        const tk = String(leg.ticker || "").toUpperCase();
        const q = liveQuotes[tk];
        const qStatus = q?.quote_status || (q?.source === "MT5_LIVE" ? "LIVE_BOOK" : "NONE");
        const bid = Number(q?.bid || 0);
        const ask = Number(q?.ask || 0);
        const last = Number(q?.last || 0);
        let mid = Number(q?.mid || 0);
        if (mid <= 0 && bid > 0 && ask >= bid) mid = (bid + ask) / 2;
        if (mid <= 0 && last > 0) mid = last;
        if (mid <= 0 && isLoaded) {
            const localPx = priceLookup.get(`${Number(leg.strike).toFixed(2)}|${leg.type}`);
            if (localPx > 0) mid = Number(localPx);
        }

        const sp = q?.spread_pct !== null && q?.spread_pct !== undefined ? Number(q.spread_pct) : null;
        if (sp !== null && sp > maxSpread) maxSpread = sp;

        const liqPx =
            qStatus === "LIVE_BOOK"
                ? leg.action === "BUY"
                    ? bid > 0
                        ? bid
                        : null
                    : ask > 0
                    ? ask
                    : null
                : null;

        if (liqPx === null) allLiveBook = false;
        if (mid <= 0) allMidOk = false;

        mtmLegs.push({
            ticker: tk,
            action: leg.action,
            strike: leg.strike,
            type: leg.type,
            bid,
            ask,
            mid,
            bid_qty: Number(q?.bid_qty || 0),
            ask_qty: Number(q?.ask_qty || 0),
            spread_pct: sp,
            quote_status: qStatus,
            liq_px: liqPx,
        });
    }

    let liqUnit = null;
    let pnlLiqBrl = null;
    if (allLiveBook) {
        if (unit === "CREDIT") {
            liqUnit = mtmLegs.reduce((acc, l) => acc + (l.action === "SELL" ? l.liq_px : -l.liq_px), 0);
            pnlLiqBrl = (netEntry - liqUnit) * lot;
        } else {
            liqUnit = mtmLegs.reduce((acc, l) => acc + (l.action === "BUY" ? l.liq_px : -l.liq_px), 0);
            pnlLiqBrl = (liqUnit - netEntry) * lot;
        }
    }

    let midUnit = null;
    let pnlMidBrl = null;
    if (allMidOk) {
        if (unit === "CREDIT") {
            midUnit = mtmLegs.reduce((acc, l) => acc + (l.action === "SELL" ? l.mid : -l.mid), 0);
            pnlMidBrl = (netEntry - midUnit) * lot;
        } else {
            midUnit = mtmLegs.reduce((acc, l) => acc + (l.action === "BUY" ? l.mid : -l.mid), 0);
            pnlMidBrl = (midUnit - netEntry) * lot;
        }
    }

    const serverHasLiq = pt._fromServer && pt.pnl_liq_brl !== null && pt.pnl_liq_brl !== undefined;
    if (!allLiveBook && serverHasLiq) {
        return {
            mtmLegs: pt.mtm_legs?.length ? pt.mtm_legs : mtmLegs,
            bookStatus: pt.mtm_book_status || "BOOK_OK",
            liqUnit: pt.mtm_liq_unit ?? null,
            pnlLiqBrl: Number(pt.pnl_liq_brl),
            midUnit: pt.mtm_mid_unit ?? midUnit,
            pnlMidBrl: pt.pnl_mid_brl !== null && pt.pnl_mid_brl !== undefined ? Number(pt.pnl_mid_brl) : pnlMidBrl,
            maxSpread,
        };
    }

    let bookStatus = "SEM_BOOK";
    if (allLiveBook) {
        bookStatus = maxSpread > 15 ? "SPREAD_LARGO" : "BOOK_OK";
    } else if (pt._fromServer && pt.mtm_book_status) {
        bookStatus = pt.mtm_book_status;
    } else if (allMidOk) {
        bookStatus = "EOD_REF";
    }

    return {
        mtmLegs: mtmLegs.length ? mtmLegs : pt.mtm_legs || [],
        bookStatus,
        liqUnit,
        pnlLiqBrl,
        midUnit: midUnit ?? (pt.mtm_mid_unit ?? null),
        pnlMidBrl: pnlMidBrl ?? (pt.pnl_mid_brl ?? null),
        maxSpread,
    };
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
    const tpLbl = setupObj.id === "BT_BULL_CALL_OTM_15_35DU" ? "TP +100%" : "TP 50%";
    const tpTxt = setupObj.tp_target_debit ? `R$ ${fmtBrl(setupObj.tp_target_debit)}/op (${tpLbl})` : "—";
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

export default function OptionsStrategyRadarPanel({
    apiBase = "",
    authFetch,
    simpleMode = true,
    onChangeSimpleMode,
}) {
    const fetcher = authFetch || fetch;

    const [symbol, setSymbol] = useState("PETR4");
    const [customInput, setCustomInput] = useState("");
    const [expiry, setExpiry] = useState("");
    const [lot, setLot] = useState(100);
    const [autoRefresh, setAutoRefresh] = useState(false);
    const [definedRiskOnly, setDefinedRiskOnly] = useState(false);
    const [fitFilter, setFitFilter] = useState("ALL"); // ALL | ACTIONABLE
    const [activeRadarTab, setActiveRadarTab] = useState("OPPORTUNITIES"); // OPPORTUNITIES | JOURNAL | VALIDATED
    const [oppListTab, setOppListTab] = useState("ACTIVE"); // ACTIVE | NEAR | ASSET
    const [chainModalOpen, setChainModalOpen] = useState(false);

    const [showScreener, setShowScreener] = useState(false);
    const [showGuide, setShowGuide] = useState(false);
    const [showBankrollCfg, setShowBankrollCfg] = useState(false);
    const [showFullScreener, setShowFullScreener] = useState(false);
    const [showTechDetails, setShowTechDetails] = useState(false);
    const [showAllStrategies, setShowAllStrategies] = useState(false);

    const oppsSectionRef = useRef(null);
    const journalSectionRef = useRef(null);
    const strategiesSectionRef = useRef(null);
    const [simSelectionKey, setSimSelectionKey] = useState("");
    const [simModalOpen, setSimModalOpen] = useState(false);
    const [simOverrideCtx, setSimOverrideCtx] = useState(null);
    const scrollToSection = (ref) => {
        if (ref === journalSectionRef) {
            setActiveRadarTab("JOURNAL");
            return;
        }
        try {
            ref?.current?.scrollIntoView({ behavior: "smooth", block: "start" });
        } catch {
            // ignore scroll errors
        }
    };

    const [data, setData] = useState(null);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState("");

    const [screener, setScreener] = useState(null);
    const [screenerLoading, setScreenerLoading] = useState(false);

    const [cockpitCfg, setCockpitCfg] = useState(() => {
        try {
            const raw = localStorage.getItem(COCKPIT_CFG_KEY);
            const parsed = raw ? { ...DEFAULT_COCKPIT_CFG, ...JSON.parse(raw) } : DEFAULT_COCKPIT_CFG;
            return { ...parsed, trackMode: "PAPER" };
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
    const [serverJournal, setServerJournal] = useState({ ok: false, open: [], closed: [], summary: {}, updated_at_brt: "" });
    const [journalLoading, setJournalLoading] = useState(false);
    const [journalNotice, setJournalNotice] = useState("");
    const [registerDraft, setRegisterDraft] = useState(null);
    const [journalFilter, setJournalFilter] = useState("ALL"); // ALL | AUTO_RADAR | REAL | PAPER
    const [journalTab, setJournalTab] = useState("OPEN"); // OPEN | CLOSED
    const [selectedJournalChartId, setSelectedJournalChartId] = useState("");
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

    const mergedOpenTrades = useMemo(() => {
        const srv = (serverJournal.open || []).map((r) => ({ ...normalizeJournalRow(r), _fromServer: true }));
        const srvIds = new Set(srv.map((r) => r.id));
        const loc = (paperTrades || []).filter((p) => !srvIds.has(p.id)).map((p) => ({ ...normalizeJournalRow(p), _fromServer: false }));
        return [...srv, ...loc];
    }, [serverJournal.open, paperTrades]);

    const mergedClosedTrades = useMemo(() => {
        const srv = (serverJournal.closed || []).map((r) => ({ ...normalizeJournalRow(r), _fromServer: true }));
        const srvIds = new Set(srv.map((r) => r.id));
        const loc = (closedTrades || []).filter((c) => !srvIds.has(c.id)).map((c) => ({ ...normalizeJournalRow(c), _fromServer: false }));
        return [...srv, ...loc];
    }, [serverJournal.closed, closedTrades]);

    const openTickersKey = useMemo(() => {
        const set = new Set();
        mergedOpenTrades.forEach((pt) => {
            (pt.legs || []).forEach((l) => {
                if (l?.ticker) set.add(String(l.ticker).toUpperCase());
            });
        });
        mergedOpenTrades.forEach((pt) => {
            const sym = String(pt?.symbol || "").toUpperCase();
            if (sym && set.size < 24) set.add(sym);
        });
        return Array.from(set).sort().join(",");
    }, [mergedOpenTrades]);

    const loadJournal = useCallback(
        async (refresh = true) => {
            setJournalLoading(true);
            try {
                const qs = refresh ? "?refresh=1" : "?refresh=0";
                const res = await fetcher(`${apiBase}/api/options-strategy-radar/journal${qs}`);
                if (!res.ok) return;
                const json = await res.json();
                if (json && json.ok) {
                    setServerJournal(json);
                    if (json.updated_at_brt) {
                        setQuotesTimestamp((prev) => prev || json.updated_at_brt);
                    }
                }
            } catch {
                // journal route optional fallback
            } finally {
                setJournalLoading(false);
            }
        },
        [apiBase, fetcher]
    );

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

    // Site: análise ainda na fila do radar (pending) -> tenta de novo a cada 4 s, até 30 vezes.
    const pendingTriesRef = useRef({});
    const pendingTimerRef = useRef(null);
    const loadAnalyzeRef = useRef(null);
    useEffect(() => () => clearTimeout(pendingTimerRef.current), []);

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
                if (!json.ok && json.pending) {
                    // No site o radar é calculado à parte do motor: o pedido entra numa fila e fica pronto em segundos.
                    const tries = (pendingTriesRef.current[targetSym + targetExp] || 0) + 1;
                    pendingTriesRef.current[targetSym + targetExp] = tries;
                    if (tries <= 30) {
                        setError(json.error || `Calculando ${targetSym}...`);
                        clearTimeout(pendingTimerRef.current);
                        pendingTimerRef.current = setTimeout(() => loadAnalyzeRef.current?.(targetSym, targetExp), 4000);
                        return;
                    }
                }
                if (json.ok) pendingTriesRef.current[targetSym + targetExp] = 0;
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
    loadAnalyzeRef.current = loadAnalyze;

    const loadScreener = useCallback(
        async (force = false) => {
            setScreenerLoading(true);
            try {
                const qs = force ? "?force=1" : "";
                const res = await fetcher(`${apiBase}/api/options-strategy-radar/screener${qs}`);
                const json = await res.json();
                if (json && json.ok) {
                    setScreener(json);
                    loadJournal(true);
                }
            } catch {
                // screener errors are non-fatal
            } finally {
                setScreenerLoading(false);
            }
        },
        [apiBase, fetcher, loadJournal]
    );

    useEffect(() => {
        loadAnalyze("PETR4", "", false);
        loadScreener(false);
        loadJournal(true);
    }, [loadAnalyze, loadScreener, loadJournal]);

    useEffect(() => {
        if (openTickersKey) {
            loadOpenQuotes(openTickersKey);
        }
    }, [openTickersKey, loadOpenQuotes]);

    useEffect(() => {
        if (!autoRefresh) return undefined;
        const timer = setInterval(() => {
            loadAnalyze(symbol, expiry, true);
            loadJournal(true);
            if (openTickersKey) loadOpenQuotes(openTickersKey);
        }, 60000);
        return () => clearInterval(timer);
    }, [autoRefresh, symbol, expiry, openTickersKey, loadAnalyze, loadJournal, loadOpenQuotes]);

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
        const defaultExec = Number(payload.net || 0);
        setRegisterDraft({
            ...payload,
            lot: chosenLot,
            mode: "PAPER",
            execPriceStr: defaultExec > 0 ? defaultExec.toFixed(2) : "",
            notes: "",
        });
        setJournalNotice("");
    };

    const handleConfirmRegister = async () => {
        if (!registerDraft) return;
        const chosenLot = Math.max(1, Number(registerDraft.lot || lot) || 100);
        const mode = "PAPER";
        const parsedExec = Number(String(registerDraft.execPriceStr || "").replace(",", "."));
        const baseNet = Number(registerDraft.net || 0);
        const finalExec = parsedExec > 0 ? Number(parsedExec.toFixed(2)) : baseNet;
        const overridden = parsedExec > 0 && Math.abs(finalExec - baseNet) >= 0.005;

        const serverBody = {
            mode,
            symbol: registerDraft.symbol,
            expiry: registerDraft.expiry,
            bdays: registerDraft.bdays || 0,
            setup_id: registerDraft.setupId || registerDraft.key,
            strategy_id: registerDraft.key || registerDraft.setupId,
            name: registerDraft.name,
            unit: registerDraft.unit || "DEBIT",
            lot: chosenLot,
            spot_entry: registerDraft.spotEntry,
            iv_entry: registerDraft.ivEntry ?? null,
            vrp_entry: registerDraft.vrpEntry ?? null,
            iv_rank_entry: registerDraft.ivRankEntry ?? null,
            data_source_entry: registerDraft.dataSource || data?.data_source || "MANUAL",
            book_status_entry: registerDraft.bookStatus || "MANUAL",
            entry_net_exec: baseNet,
            entry_net_exec_override: overridden ? finalExec : null,
            entry_net_mid: Number(registerDraft.netMid || baseNet),
            entry_spread_cost_unit: Number(registerDraft.spreadCostUnit || 0),
            tp_target_debit: registerDraft.tpTargetDebit ?? null,
            sl_target_debit: registerDraft.slTargetDebit ?? null,
            exit_deadline_date: registerDraft.exitDeadlineDate ?? null,
            exit_rule: registerDraft.exitRule || "",
            notes: registerDraft.notes || "",
            legs: registerDraft.legs || [],
        };

        let savedToServer = false;
        try {
            const res = await fetcher(`${apiBase}/api/options-strategy-radar/journal/register`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(serverBody),
            });
            if (res.ok) {
                const json = await res.json();
                if (json?.ok) {
                    setServerJournal(json);
                    savedToServer = true;
                    setJournalNotice(`Registrada no servidor (${mode}) em R$ ${fmtBrl(finalExec)}/op.`);
                }
            }
        } catch {
            // fallback para localStorage abaixo se acesso público read-only
        }

        if (!savedToServer) {
            const entry = {
                id: `${registerDraft.symbol}_${registerDraft.expiry}_${registerDraft.key}_${Date.now()}`,
                mode,
                createdAt: new Date().toLocaleString("pt-BR"),
                symbol: registerDraft.symbol,
                expiry: registerDraft.expiry,
                spotEntry: registerDraft.spotEntry,
                setupId: registerDraft.setupId || registerDraft.key,
                name: registerDraft.name,
                unit: registerDraft.unit || "DEBIT",
                netEntry: finalExec,
                entry_net_exec: finalExec,
                entry_net_mid: Number(registerDraft.netMid || baseNet),
                entry_spread_cost_unit: Number(registerDraft.spreadCostUnit || 0),
                book_status_entry: registerDraft.bookStatus || "MANUAL",
                lot: chosenLot,
                tpTargetDebit: registerDraft.tpTargetDebit ?? null,
                slTargetDebit: registerDraft.slTargetDebit ?? null,
                exitDeadlineDate: registerDraft.exitDeadlineDate ?? null,
                exitRule: registerDraft.exitRule || "",
                legs: (registerDraft.legs || []).map((l) => ({
                    ...l,
                    entry_exec_px: l.price,
                    entry_bid: l.bid,
                    entry_ask: l.ask,
                })),
            };
            setPaperTrades((prev) => [entry, ...prev]);
            setJournalNotice("Acesso somente-leitura: posição salva no navegador local (localStorage).");
        }

        setRegisterDraft(null);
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
                bdays: data.bdays,
                spotEntry: data.spot,
                ivEntry: data.atm_iv,
                vrpEntry: data.vrp,
                ivRankEntry: data.iv_rank60,
                dataSource: data.data_source,
                bookStatus: strat.book_status,
                bookExecutable: strat.book_executable,
                bookReason: strat.book_reason,
                netMid: strat.net_mid,
                spreadCostUnit: strat.spread_cost_unit,
                name: strat.name,
                unit: strat.unit,
                net: strat.net,
                legs: strat.legs,
            },
            lot
        );
    };

    const handleRemovePaper = async (pt) => {
        const id = typeof pt === "string" ? pt : pt.id;
        if (typeof pt === "object" && pt?._fromServer) {
            try {
                const res = await fetcher(`${apiBase}/api/options-strategy-radar/journal/${encodeURIComponent(id)}`, {
                    method: "DELETE",
                });
                const json = await res.json();
                if (res.ok && json?.ok) {
                    setServerJournal(json);
                    return;
                }
                if (json?.error) {
                    setJournalNotice(json.error);
                    return;
                }
            } catch {
                setJournalNotice("Não foi possível excluir no servidor pelo endereço público.");
                return;
            }
        }
        setPaperTrades((prev) => prev.filter((p) => p.id !== id));
    };

    const handleStartClose = (pt, curVal) => {
        const refFallback = pt.netEntry ?? pt.entry_net_exec ?? 0;
        const defaultExit = curVal !== null && curVal !== undefined ? Number(curVal).toFixed(2) : Number(refFallback).toFixed(2);
        let defaultReason = "Manual";
        if (curVal !== null && curVal !== undefined) {
            if (pt.tpTargetDebit && curVal >= pt.tpTargetDebit) defaultReason = "TP 50%";
            else if (pt.slTargetDebit && curVal <= pt.slTargetDebit) defaultReason = "SL -50%";
            else if (pt.exitDeadlineDate && getTodayBrtIso() >= pt.exitDeadlineDate) defaultReason = "Prazo D-1 / 5du";
        }
        setClosingId(pt.id);
        setCloseForm({ exitDebit: defaultExit, reason: defaultReason });
    };

    const handleConfirmClose = async (pt) => {
        const exitPx = Math.max(0, Number(String(closeForm.exitDebit).replace(",", ".")) || 0);
        const reason = closeForm.reason || "Manual";

        if (pt._fromServer) {
            try {
                const res = await fetcher(`${apiBase}/api/options-strategy-radar/journal/close`, {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ id: pt.id, exit_unit: exitPx, reason }),
                });
                const json = await res.json();
                if (res.ok && json?.ok) {
                    setServerJournal(json);
                    setClosingId(null);
                    setJournalNotice(`Posição ${pt.symbol} encerrada no servidor.`);
                    return;
                }
            } catch {
                setJournalNotice("Falha ao encerrar no servidor (verifique se está no painel local).");
                return;
            }
        }

        const realizedPnl =
            pt.unit === "CREDIT"
                ? (Number(pt.netEntry) - exitPx) * pt.lot
                : (exitPx - Number(pt.netEntry)) * pt.lot;

        const closedRec = {
            ...pt,
            closedAt: new Date().toLocaleString("pt-BR"),
            exitDebit: Number(exitPx.toFixed(2)),
            realizedPnl: Number(realizedPnl.toFixed(2)),
            exitReason: reason,
        };
        setClosedTrades((prev) => [closedRec, ...prev]);
        setPaperTrades((prev) => prev.filter((p) => p.id !== pt.id));
        setClosingId(null);
    };

    const handleExportClosedCsv = () => {
        const list = mergedClosedTrades;
        if (!list.length) return;
        const header = "Modo;DataEntrada;DataSaida;Ativo;Vencimento;Setup;BookEntrada;Lote;EntradaUnit;SaidaUnit;MFE_BRL;MAE_BRL;PnL_BRL;Motivo\n";
        const rows = list
            .map((t) =>
                [
                    t.mode || "PAPER",
                    t.createdAt,
                    t.closedAt,
                    t.symbol,
                    t.expiry,
                    `"${String(t.name || "").replace(/"/g, "'")}"`,
                    t.bookStatusEntry || "MANUAL",
                    t.lot,
                    Number(t.netEntry || 0).toFixed(2),
                    Number(t.exitDebit || 0).toFixed(2),
                    t.mfe_liq_brl !== null && t.mfe_liq_brl !== undefined ? Number(t.mfe_liq_brl).toFixed(2) : "",
                    t.mae_liq_brl !== null && t.mae_liq_brl !== undefined ? Number(t.mae_liq_brl).toFixed(2) : "",
                    Number(t.realizedPnl || 0).toFixed(2),
                    `"${String(t.exitReason || "").replace(/"/g, "'")}"`,
                ].join(";")
            )
            .join("\n");
        const blob = new Blob(["\uFEFF" + header + rows], { type: "text/csv;charset=utf-8;" });
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = `diario_opcoes_b3_${getTodayBrtIso()}.csv`;
        a.click();
        URL.revokeObjectURL(url);
    };

    const activeMode = "PAPER";
    const currentEquity = useMemo(
        () => calcCurrentEquity(cockpitCfg, mergedClosedTrades, activeMode),
        [cockpitCfg, mergedClosedTrades, activeMode]
    );
    const currentRiskBudget = useMemo(
        () => calcRiskBudget(cockpitCfg, currentEquity),
        [cockpitCfg, currentEquity]
    );
    const realizedModePnl = useMemo(
        () =>
            mergedClosedTrades
                .filter((t) => (t.mode || "PAPER") === activeMode)
                .reduce((acc, t) => acc + Number(t.realizedPnl || 0), 0),
        [mergedClosedTrades, activeMode]
    );
    const openInActiveMode = useMemo(
        () => mergedOpenTrades.filter((p) => (p.mode || "PAPER") === activeMode),
        [mergedOpenTrades, activeMode]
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

    const allFilteredStrategies = useMemo(() => {
        if (!data?.strategies) return [];
        return data.strategies.filter((s) => {
            if (definedRiskOnly && !s.defined_risk) return false;
            if (fitFilter === "ACTIONABLE" && s.fit !== "recommended" && s.fit !== "viable") return false;
            return true;
        });
    }, [data, definedRiskOnly, fitFilter]);

    const visibleStrategies = useMemo(() => {
        if (!simpleMode || showAllStrategies || fitFilter === "ACTIONABLE") {
            return allFilteredStrategies;
        }
        const actionable = allFilteredStrategies.filter((s) => s.fit === "recommended" || s.fit === "viable");
        return actionable.length > 0 ? actionable : allFilteredStrategies.slice(0, 4);
    }, [allFilteredStrategies, simpleMode, showAllStrategies, fitFilter]);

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

    const journalOverview = useMemo(() => {
        let withBook = 0;
        let totalLiq = 0;
        let withMid = 0;
        let totalMid = 0;
        let withAny = 0;
        let totalBest = 0;
        let totalEntryBrl = 0;
        let entryBrlBook = 0;
        let entryBrlMid = 0;
        let entryBrlBest = 0;
        let alerts = 0;
        const byMode = {
            REAL: { count: 0, liq: 0, mid: 0, best: 0, withBook: 0, withMid: 0, withAny: 0 },
            PAPER: { count: 0, liq: 0, mid: 0, best: 0, withBook: 0, withMid: 0, withAny: 0 },
            AUTO_RADAR: { count: 0, liq: 0, mid: 0, best: 0, withBook: 0, withMid: 0, withAny: 0 },
        };
        mergedOpenTrades.forEach((pt) => {
            const mtm = computeConservativeMtm(pt, liveQuotes, priceLookup, data);
            const modeKey = byMode[pt.mode] ? pt.mode : "PAPER";
            byMode[modeKey].count += 1;
            const posEntryBrl = Math.abs(Number(pt.netEntry || 0)) * Number(pt.lot || 0);
            totalEntryBrl += posEntryBrl;
            const hasLiq = mtm.pnlLiqBrl !== null && mtm.pnlLiqBrl !== undefined;
            const hasMid = mtm.pnlMidBrl !== null && mtm.pnlMidBrl !== undefined;
            if (hasLiq) {
                withBook += 1;
                totalLiq += Number(mtm.pnlLiqBrl);
                entryBrlBook += posEntryBrl;
                byMode[modeKey].withBook += 1;
                byMode[modeKey].liq += Number(mtm.pnlLiqBrl);
            }
            if (hasMid) {
                withMid += 1;
                totalMid += Number(mtm.pnlMidBrl);
                entryBrlMid += posEntryBrl;
                byMode[modeKey].withMid += 1;
                byMode[modeKey].mid += Number(mtm.pnlMidBrl);
            }
            const bestPnl = hasLiq ? Number(mtm.pnlLiqBrl) : hasMid ? Number(mtm.pnlMidBrl) : null;
            if (bestPnl !== null) {
                withAny += 1;
                totalBest += bestPnl;
                entryBrlBest += posEntryBrl;
                byMode[modeKey].withAny += 1;
                byMode[modeKey].best += bestPnl;
            }
            const hitTp = mtm.liqUnit !== null && pt.tpTargetDebit && mtm.liqUnit >= pt.tpTargetDebit;
            const hitSl = mtm.liqUnit !== null && pt.slTargetDebit && mtm.liqUnit <= pt.slTargetDebit;
            const hitDeadline = pt.exitDeadlineDate && getTodayBrtIso() >= pt.exitDeadlineDate;
            if (hitTp || hitSl || hitDeadline) alerts += 1;
        });
        return {
            openCount: mergedOpenTrades.length,
            closedCount: mergedClosedTrades.length,
            withBook,
            totalLiq: Number(totalLiq.toFixed(2)),
            withMid,
            totalMid: Number(totalMid.toFixed(2)),
            withAny,
            totalBest: Number(totalBest.toFixed(2)),
            totalEntryBrl: Number(totalEntryBrl.toFixed(2)),
            entryBrlBook: Number(entryBrlBook.toFixed(2)),
            entryBrlMid: Number(entryBrlMid.toFixed(2)),
            entryBrlBest: Number(entryBrlBest.toFixed(2)),
            alerts,
            byMode,
        };
    }, [mergedOpenTrades, mergedClosedTrades, liveQuotes, priceLookup, data]);

    const maxOiBar = useMemo(() => {
        if (!data?.oi_view?.length) return 1;
        return Math.max(
            1,
            ...data.oi_view.map((r) => Math.max(r.ce_oi || 0, r.pe_oi || 0))
        );
    }, [data]);

    const visibleJournalOpen = useMemo(() => {
        if (journalFilter === "ALL") return mergedOpenTrades;
        return mergedOpenTrades.filter((p) => (p.mode || "PAPER") === journalFilter);
    }, [mergedOpenTrades, journalFilter]);

    useEffect(() => {
        if (!visibleJournalOpen.length) return;
        if (!selectedJournalChartId || !visibleJournalOpen.some((p) => p.id === selectedJournalChartId)) {
            setSelectedJournalChartId(visibleJournalOpen[0].id);
        }
    }, [visibleJournalOpen, selectedJournalChartId]);

    const handleOpenJournalTradeInSimulator = useCallback(
        (pt, spotNow, remBdays) => {
            if (!pt) return;
            const normLegs = (pt.legs || []).map((l) => ({
                action: l.action,
                type: l.type,
                strike: Number(l.strike || spotNow || pt.spotEntry || 1),
                ticker: l.ticker,
                price: Number(l.entry_exec_px || l.price || l.entry_mid || 0.05),
                mid: Number(l.entry_mid || l.entry_exec_px || l.price || 0.05),
                bid: Number(l.entry_bid || 0),
                ask: Number(l.entry_ask || 0),
                iv: Number(pt.iv_entry || data?.atm_iv || 30),
            }));
            setSimOverrideCtx({
                symbol: pt.symbol,
                expiry: pt.expiry,
                bdays: remBdays || pt.bdays_entry || 15,
                spot: spotNow || pt.spotEntry || data?.spot || 1,
                atmIv: pt.iv_entry || data?.atm_iv || 30,
                selicRate: data?.selic_rate || 0.1475,
                defaultLot: pt.lot || 100,
                item: {
                    simKey: `JRN:${pt.id}`,
                    group: "Posição Aberta (Diário)",
                    key: pt.setupId || pt.id,
                    setupId: pt.setupId || pt.id,
                    name: `${pt.name} (${pt.symbol})`,
                    unit: String(pt.unit || "DEBIT").toUpperCase(),
                    net: Number(pt.netEntry || 0.01),
                    net_mid: Number(pt.entryNetMid || pt.netEntry || 0.01),
                    spread_cost_unit: Number(pt.entrySpreadCostUnit || 0),
                    book_status: pt.bookStatusEntry,
                    tpTargetDebit: pt.tpTargetDebit,
                    slTargetDebit: pt.slTargetDebit,
                    exitDeadlineDate: pt.exitDeadlineDate,
                    exitRule: pt.exitRule,
                    legs: normLegs,
                },
            });
            setActiveRadarTab("OPPORTUNITIES");
        },
        [data]
    );

    const visibleJournalClosed = useMemo(() => {
        if (journalFilter === "ALL") return mergedClosedTrades;
        return mergedClosedTrades.filter((p) => (p.mode || "PAPER") === journalFilter);
    }, [mergedClosedTrades, journalFilter]);

    const visibleOpenSummary = useMemo(() => {
        let withBook = 0;
        let totalLiq = 0;
        let withMid = 0;
        let totalMid = 0;
        let withAny = 0;
        let totalBest = 0;
        let entryBrl = 0;
        let entryBrlBook = 0;
        let entryBrlMid = 0;
        let entryBrlBest = 0;
        visibleJournalOpen.forEach((pt) => {
            const mtm = computeConservativeMtm(pt, liveQuotes, priceLookup, data);
            const posEntryBrl = Math.abs(Number(pt.netEntry || 0)) * Number(pt.lot || 0);
            entryBrl += posEntryBrl;
            const hasLiq = mtm.pnlLiqBrl !== null && mtm.pnlLiqBrl !== undefined;
            const hasMid = mtm.pnlMidBrl !== null && mtm.pnlMidBrl !== undefined;
            if (hasLiq) {
                withBook += 1;
                totalLiq += Number(mtm.pnlLiqBrl);
                entryBrlBook += posEntryBrl;
            }
            if (hasMid) {
                withMid += 1;
                totalMid += Number(mtm.pnlMidBrl);
                entryBrlMid += posEntryBrl;
            }
            const bestPnl = hasLiq ? Number(mtm.pnlLiqBrl) : hasMid ? Number(mtm.pnlMidBrl) : null;
            if (bestPnl !== null) {
                withAny += 1;
                totalBest += bestPnl;
                entryBrlBest += posEntryBrl;
            }
        });
        return {
            count: visibleJournalOpen.length,
            withBook,
            totalLiq: Number(totalLiq.toFixed(2)),
            withMid,
            totalMid: Number(totalMid.toFixed(2)),
            withAny,
            totalBest: Number(totalBest.toFixed(2)),
            entryBrl: Number(entryBrl.toFixed(2)),
            entryBrlBook: Number(entryBrlBook.toFixed(2)),
            entryBrlMid: Number(entryBrlMid.toFixed(2)),
            entryBrlBest: Number(entryBrlBest.toFixed(2)),
        };
    }, [visibleJournalOpen, liveQuotes, priceLookup, data]);

    const viewStyle = VIEW_META[data?.view] || VIEW_META.neutral;
    const srcStyle = sourceBadge(data?.data_source);
    const gaugeLeftPct = data ? Math.max(4, Math.min(96, ((Number(data.dir_norm || 0) + 1) / 2) * 100)) : 50;
    const safeLot = Math.max(1, Number(lot) || 100);
    const todayIso = getTodayBrtIso();

    const effectiveFullScreener = showFullScreener;
    const effectiveShowTech = showTechDetails;
    const effectiveBankrollExpanded = activeRadarTab === "JOURNAL" || showBankrollCfg;

    const topActiveOpp = visibleOpportunities[0] || null;
    const topNearOpp = visibleNearOpportunities[0] || null;
    const topDefinedStrat = useMemo(() => {
        if (!data?.strategies?.length) return null;
        return (
            data.strategies.find((s) => s.defined_risk && (s.fit === "recommended" || s.fit === "viable")) ||
            data.strategies.find((s) => s.defined_risk) ||
            data.strategies[0]
        );
    }, [data]);

    const simOptionsList = useMemo(() => {
        const list = [];
        (data?.validated_setups || []).forEach((vs) => {
            if (!vs?.legs?.length) return;
            list.push({
                simKey: `VS:${vs.id}`,
                group: "Setups Validados (4A)",
                key: vs.id,
                setupId: vs.id,
                name: vs.name,
                unit: "DEBIT",
                net: Number(vs.debit || 0),
                net_mid: Number(vs.net_mid ?? vs.debit ?? 0),
                spread_cost_unit: Number(vs.spread_cost_unit || 0),
                book_status: vs.book_status,
                book_executable: vs.book_executable,
                book_reason: vs.book_reason,
                tpTargetDebit: vs.tp_target_debit,
                slTargetDebit: vs.sl_target_debit,
                exitDeadlineDate: vs.exit_deadline_date,
                exitRule: vs.exit_rule,
                legs: vs.legs,
            });
        });
        (data?.strategies || []).forEach((st) => {
            if (!st?.legs?.length) return;
            list.push({
                simKey: `ST:${st.key}`,
                group: "Estratégias Ranqueadas",
                key: st.key,
                setupId: st.key,
                name: st.name,
                unit: st.unit || "DEBIT",
                net: Number(st.net || 0),
                net_mid: Number(st.net_mid ?? st.net ?? 0),
                spread_cost_unit: Number(st.spread_cost_unit || 0),
                book_status: st.book_status,
                book_executable: st.book_executable,
                book_reason: st.book_reason,
                tpTargetDebit: null,
                slTargetDebit: null,
                exitDeadlineDate: null,
                exitRule: null,
                legs: st.legs,
            });
        });
        return list;
    }, [data]);

    const selectedSimItem = useMemo(() => {
        if (!simOptionsList.length) return null;
        const found = simOptionsList.find((o) => o.simKey === simSelectionKey);
        if (found) return found;
        const firstActiveVs = (data?.validated_setups || []).find((v) => v.status === "ACTIVE" && v.legs?.length);
        if (firstActiveVs) {
            const m = simOptionsList.find((o) => o.simKey === `VS:${firstActiveVs.id}`);
            if (m) return m;
        }
        if (topDefinedStrat) {
            const m = simOptionsList.find((o) => o.simKey === `ST:${topDefinedStrat.key}`);
            if (m) return m;
        }
        return simOptionsList[0];
    }, [simOptionsList, simSelectionKey, data, topDefinedStrat]);

    const buildOppOverrideCtx = useCallback(
        (op, suggestedLot = null) => {
            if (!op) return null;
            return {
                symbol: op.symbol,
                expiry: op.expiry,
                bdays: op.bdays,
                spot: op.spot,
                atmIv: op.atm_iv,
                selicRate: data?.selic_rate || 0.1475,
                defaultLot: suggestedLot || lot,
                item: {
                    simKey: `OP:${op.symbol}:${op.id}:${op.expiry}`,
                    group: "Oportunidade Validada (4A)",
                    key: op.id,
                    setupId: op.id,
                    name: op.name,
                    unit: "DEBIT",
                    net: Number(op.debit || 0),
                    net_mid: Number(op.net_mid ?? op.debit ?? 0),
                    spread_cost_unit: Number(op.spread_cost_unit || 0),
                    book_status: op.book_status,
                    book_executable: op.book_executable,
                    book_reason: op.book_reason,
                    tpTargetDebit: op.tp_target_debit,
                    slTargetDebit: op.sl_target_debit,
                    exitDeadlineDate: op.exit_deadline_date,
                    exitRule: op.exit_rule,
                    legs: op.legs,
                    vrp: op.vrp,
                    ivRank: op.iv_rank60,
                    dataSource: op.data_source,
                },
            };
        },
        [data?.selic_rate, lot]
    );

    const handleSimulateItem = (simKey, openModal = false) => {
        setSimOverrideCtx(null);
        setSimSelectionKey(simKey);
        if (openModal) {
            setSimModalOpen(true);
        } else {
            setActiveRadarTab("OPPORTUNITIES");
        }
    };

    const handleSimulateOpportunity = (op, suggestedLot, openModal = false) => {
        if (!op) return;
        const ctx = buildOppOverrideCtx(op, suggestedLot);
        setSimOverrideCtx(ctx);
        if (openModal) {
            setSimModalOpen(true);
        } else {
            setActiveRadarTab("OPPORTUNITIES");
        }
    };

    const handleSimulateFromChain = (customItem, customLotVal) => {
        if (!customItem) return;
        setSimOverrideCtx({
            symbol: data?.symbol || symbol,
            expiry: data?.expiry || expiry,
            bdays: data?.bdays ?? 15,
            spot: data?.spot ?? 0,
            atmIv: data?.atm_iv ?? 30,
            selicRate: data?.selic_rate ?? 0.1475,
            defaultLot: customLotVal || lot,
            item: customItem,
        });
        setChainModalOpen(false);
        setActiveRadarTab("OPPORTUNITIES");
    };

    const handleRegisterFromChain = (customItem, customLotVal) => {
        if (!customItem) return;
        setChainModalOpen(false);
        handleRegisterPosition(
            {
                key: customItem.key,
                setupId: customItem.setupId,
                symbol: data?.symbol || symbol,
                expiry: data?.expiry || expiry,
                bdays: data?.bdays,
                spotEntry: data?.spot,
                ivEntry: data?.atm_iv,
                vrpEntry: customItem.vrp ?? data?.vrp,
                ivRankEntry: customItem.ivRank ?? data?.iv_rank60,
                dataSource: customItem.dataSource || data?.data_source,
                bookStatus: customItem.book_status,
                bookExecutable: customItem.book_executable,
                bookReason: customItem.book_reason,
                netMid: customItem.net_mid,
                spreadCostUnit: customItem.spread_cost_unit,
                name: customItem.name,
                unit: customItem.unit,
                net: customItem.net,
                tpTargetDebit: customItem.tpTargetDebit,
                slTargetDebit: customItem.slTargetDebit,
                exitDeadlineDate: customItem.exitDeadlineDate,
                exitRule: customItem.exitRule,
                legs: customItem.legs,
            },
            customLotVal || lot
        );
    };

    const inlineSimSpec = useMemo(() => {
        if (simOverrideCtx?.item) {
            return {
                item: simOverrideCtx.item,
                ctx: simOverrideCtx,
                isOverride: true,
            };
        }
        if (simSelectionKey) {
            const explicit = simOptionsList.find((o) => o.simKey === simSelectionKey);
            if (explicit) {
                return { item: explicit, ctx: null, isOverride: false };
            }
        }
        if (visibleOpportunities.length > 0) {
            const op0 = visibleOpportunities[0];
            const sz0 = calcSuggestedLot(op0.debit, currentRiskBudget);
            const ctx0 = buildOppOverrideCtx(op0, sz0.lot);
            return { item: ctx0.item, ctx: ctx0, isOverride: true };
        }
        return { item: selectedSimItem, ctx: null, isOverride: false };
    }, [simOverrideCtx, simSelectionKey, simOptionsList, visibleOpportunities, currentRiskBudget, buildOppOverrideCtx, selectedSimItem]);

    const handleRegisterSimulated = (item, simLotVal, simNetVal) => {
        if (!item) return;
        const ctx = simOverrideCtx;
        const targetSym = ctx?.symbol || data?.symbol;
        if (!targetSym) return;
        setSimModalOpen(false);
        handleRegisterPosition(
            {
                key: item.key,
                setupId: item.setupId,
                symbol: targetSym,
                expiry: ctx?.expiry || data?.expiry,
                bdays: ctx?.bdays ?? data?.bdays,
                spotEntry: ctx?.spot ?? data?.spot,
                ivEntry: ctx?.atmIv ?? data?.atm_iv,
                vrpEntry: item.vrp ?? data?.vrp,
                ivRankEntry: item.ivRank ?? data?.iv_rank60,
                dataSource: item.dataSource || data?.data_source,
                bookStatus: item.book_status,
                bookExecutable: item.book_executable,
                bookReason: item.book_reason,
                netMid: item.net_mid,
                spreadCostUnit: item.spread_cost_unit,
                name: item.name,
                unit: item.unit,
                net: simNetVal,
                tpTargetDebit: item.tpTargetDebit,
                slTargetDebit: item.slTargetDebit,
                exitDeadlineDate: item.exitDeadlineDate,
                exitRule: item.exitRule,
                legs: item.legs,
            },
            simLotVal
        );
    };

    const spotWallPct = useMemo(() => {
        if (!data || !data.support || !data.resistance || data.resistance <= data.support) return 50;
        const pct = ((Number(data.spot) - Number(data.support)) / (Number(data.resistance) - Number(data.support))) * 100;
        return Math.max(4, Math.min(96, pct));
    }, [data]);

    const emRangeBounds = useMemo(() => {
        if (!data || !data.spot || !data.em_pct) return null;
        const sVal = Number(data.spot);
        const f = Number(data.em_pct) / 100;
        return {
            low: sVal * (1 - f),
            high: sVal * (1 + f),
        };
    }, [data]);

    return (
        <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
            <style>{`
                .mw-radar-hero {
                    display: grid;
                    grid-template-columns: minmax(340px, 1fr) minmax(430px, 1.35fr);
                    gap: 14px;
                    align-items: start;
                }
                @media (max-width: 1020px) {
                    .mw-radar-hero {
                        grid-template-columns: 1fr;
                    }
                }
            `}</style>

            {/* Barra de Controles + Navegação em 3 Abas */}
            <section className="mw-card" style={{ padding: "12px 16px", display: "flex", flexDirection: "column", gap: 10 }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
                        <div style={{ display: "flex", alignItems: "center", gap: 8, borderLeft: "2px solid var(--mw-accent)", paddingLeft: 10 }}>
                            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#38bdf8" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                                <path d="M3 3v18h18" />
                                <path d="m19 9-5 5-4-4-3 3" />
                            </svg>
                            <span style={{ fontSize: 14, fontWeight: 600, color: "var(--mw-text-1)" }}>
                                Radar de Opções · B3
                            </span>
                        </div>

                        {/* Navegação principal em 3 abas */}
                        <div className="mw-track" role="tablist" aria-label="Seções do Radar de Opções">
                            {[
                                { id: "OPPORTUNITIES", label: "Oportunidades & Simulação", count: visibleOpportunities.length },
                                { id: "JOURNAL", label: "Diário (Auto & Paper)", count: mergedOpenTrades.length, alert: journalOverview.alerts > 0 },
                                { id: "VALIDATED", label: "Setups Validados & Capital", count: "5 · Cap-6" },
                            ].map((tb) => {
                                const isActive = activeRadarTab === tb.id;
                                return (
                                    <button
                                        key={tb.id}
                                        type="button"
                                        role="tab"
                                        aria-selected={isActive}
                                        className="mw-btn"
                                        data-active={isActive ? "true" : "false"}
                                        onClick={() => setActiveRadarTab(tb.id)}
                                    >
                                        {isActive && <span className="mw-dot-accent" />}
                                        <span>{tb.label}</span>
                                        <span
                                            className="mw-mono"
                                            style={{
                                                fontSize: 10,
                                                padding: "0 5px",
                                                borderRadius: 4,
                                                background: isActive ? "rgba(56, 189, 248, 0.16)" : "var(--mw-bg)",
                                                color: tb.alert ? "#d4a259" : isActive ? "#7dd3fc" : "var(--mw-text-3)",
                                            }}
                                        >
                                            {tb.count}
                                        </span>
                                    </button>
                                );
                            })}
                        </div>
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
                        {data?.timestamp && (
                            <span className="mw-mono" style={{ fontSize: 11, color: "var(--mw-text-3)" }}>
                                {data.timestamp}
                            </span>
                        )}
                        {typeof onChangeSimpleMode === "function" && (
                            <div className="mw-track" title="Alternar entre leitura guiada (Simples) e parâmetros técnicos (Pro)">
                                {[
                                    { id: true, label: "Simples" },
                                    { id: false, label: "Pro" },
                                ].map((opt) => (
                                    <button
                                        key={String(opt.id)}
                                        type="button"
                                        className="mw-btn"
                                        data-active={simpleMode === opt.id ? "true" : "false"}
                                        onClick={() => onChangeSimpleMode(opt.id)}
                                    >
                                        {simpleMode === opt.id && <span className="mw-dot-accent" />}
                                        <span>{opt.label}</span>
                                    </button>
                                ))}
                            </div>
                        )}
                        <button
                            type="button"
                            className="mw-btn mw-btn-secondary"
                            style={{ borderColor: "rgba(56, 189, 248, 0.55)", color: "#7dd3fc" }}
                            onClick={() => setChainModalOpen(true)}
                            disabled={!data}
                        >
                            Grade de Opções
                        </button>
                        <button
                            type="button"
                            className="mw-btn mw-btn-secondary"
                            data-active={showGuide ? "true" : "false"}
                            onClick={() => setShowGuide((v) => !v)}
                        >
                            <span>{showGuide ? "Fechar guia" : "Guia"}</span>
                        </button>
                        <button
                            type="button"
                            className="mw-btn mw-btn-secondary"
                            onClick={() => {
                                loadAnalyze(symbol, expiry, true);
                                loadScreener(true);
                                loadJournal(true);
                                if (openTickersKey) loadOpenQuotes(openTickersKey);
                            }}
                            disabled={loading}
                        >
                            {loading ? "Atualizando..." : "Atualizar"}
                        </button>
                    </div>
                </div>

                {activeRadarTab !== "JOURNAL" && (
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
                        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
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
                                    placeholder="Outro ativo..."
                                    className="mw-mono"
                                    style={{
                                        height: 30,
                                        width: 118,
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

                            {!simpleMode && (
                                <button
                                    type="button"
                                    className="mw-btn mw-btn-secondary"
                                    data-active={autoRefresh ? "true" : "false"}
                                    onClick={() => setAutoRefresh((v) => !v)}
                                >
                                    Auto 60s
                                </button>
                            )}
                        </div>
                    </div>
                )}
            </section>

            {/* Guia Rápido para Iniciantes (Colapsável) */}
            {showGuide && (
                <section className="mw-card" style={{ padding: "14px 16px", borderLeft: "2px solid #38bdf8", display: "flex", flexDirection: "column", gap: 12 }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                        <div>
                            <h2 style={{ fontSize: 14, fontWeight: 600, color: "var(--mw-text-1)" }}>
                                Como ler o Radar de Opções em 3 passos
                            </h2>
                            <span style={{ fontSize: 12, color: "var(--mw-text-3)" }}>
                                Feito para bater o olho, entender o risco máximo e evitar preços sem liquidez no book
                            </span>
                        </div>
                        <button type="button" className="mw-btn mw-btn-secondary" onClick={() => setShowGuide(false)}>
                            Ocultar
                        </button>
                    </div>

                    <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))", gap: 10 }}>
                        {[
                            [
                                "1 · Olhe os Gatilhos Prontos (4A)",
                                "O sistema varre os 10 ativos mais líquidos e testa 4 regras validadas em backtest (2023–2026). Só sobe para 'Pronto' o que passou nos filtros de preço, volatilidade e prazo.",
                            ],
                            [
                                "2 · Confira o selo BOOK OK",
                                "Em opções B3, preço 'Mid' ou 'Último' engana. Só considere operar quando todas as pernas tiverem oferta de compra e venda ativa no book (BOOK OK), pagando no Ask e vendendo no Bid.",
                            ],
                            [
                                "3 · Acompanhe no Diário Zero-Repintura",
                                "Gatilhos ativos com BOOK OK entram em AUTO no servidor com preço congelado. O P&L atual sempre simula quanto você receberia se zerasse na pedra agora (sem lucro fantasma).",
                            ],
                        ].map(([title, desc]) => (
                            <div key={title} style={{ padding: "10px 12px", borderRadius: 8, background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)" }}>
                                <div style={{ fontSize: 12.5, fontWeight: 600, color: "var(--mw-accent-ink)", marginBottom: 4 }}>{title}</div>
                                <div style={{ fontSize: 11.5, color: "var(--mw-text-2)", lineHeight: 1.5 }}>{desc}</div>
                            </div>
                        ))}
                    </div>

                    <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: 8 }}>
                        {[
                            ["Put Wall / Call Wall", "Strikes com maior concentração de Puts (suporte provável) e Calls (resistência provável)."],
                            ["Mov. Esperado", "Oscilação que o preço das opções já embute até o vencimento escolhido."],
                            ["BOOK OK vs Ref. Mid", "BOOK OK mede montagem real na pedra; Mid é só a média teórica entre compra e venda."],
                            ["VRP e IV Rank", "VRP negativo = opções baratas frente ao movimento recente; positivo = prêmio caro."],
                        ].map(([term, exp]) => (
                            <div key={term} style={{ padding: "7px 10px", borderRadius: 6, background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)", fontSize: 11 }}>
                                <span style={{ color: "var(--mw-text-1)", fontWeight: 600 }}>{term}: </span>
                                <span style={{ color: "var(--mw-text-3)" }}>{exp}</span>
                            </div>
                        ))}
                    </div>
                </section>
            )}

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

            {/* ABA 1: Oportunidades & Simulação (Hero 2 Colunas) */}
            {activeRadarTab === "OPPORTUNITIES" && (
                <>
                    {/* Faixa Compacta de Contexto do Ativo + Banca + Diário */}
                    <section
                        className="mw-card"
                        style={{
                            padding: "9px 14px",
                            display: "flex",
                            justifyContent: "space-between",
                            alignItems: "center",
                            flexWrap: "wrap",
                            gap: 10,
                        }}
                    >
                        <div className="mw-mono" style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap", fontSize: 11.5 }}>
                            <span>
                                <strong style={{ color: "var(--mw-text-1)", fontSize: 13 }}>{data?.symbol || symbol}</strong>{" "}
                                <strong style={{ color: "#38bdf8" }}>R$ {fmtBrl(data?.spot)}</strong>
                                {data?.trend?.chg1d !== undefined && data?.trend?.chg1d !== null && (
                                    <span style={{ marginLeft: 5, color: Number(data.trend.chg1d) >= 0 ? "#4cc38a" : "#e5484d" }}>
                                        ({Number(data.trend.chg1d) >= 0 ? "+" : ""}{fmtBrl(data.trend.chg1d, 2)}%)
                                    </span>
                                )}
                            </span>
                            {data && (
                                <>
                                    <span style={{ color: viewStyle.color }}>Viés: {viewStyle.label} ({data.confidence}%)</span>
                                    <span style={{ color: "var(--mw-text-3)" }}>
                                        Put <strong style={{ color: "#e5484d" }}>{fmtBrl(data.support)}</strong> · Call <strong style={{ color: "#4cc38a" }}>{fmtBrl(data.resistance)}</strong>
                                    </span>
                                    <span style={{ color: "var(--mw-text-3)" }}>
                                        IV {fmtBrl(data.atm_iv, 1)}% · VRP <strong style={{ color: Number(data.vrp) >= 2 ? "#4cc38a" : "var(--mw-text-2)" }}>{Number(data.vrp) >= 0 ? "+" : ""}{fmtBrl(data.vrp, 1)}</strong> · Mov. Esp. ±{fmtBrl(data.em_pct, 1)}%
                                    </span>
                                </>
                            )}
                        </div>

                        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                            <button
                                type="button"
                                className="mw-btn mw-btn-secondary mw-mono"
                                style={{ fontSize: 11 }}
                                onClick={() => setShowBankrollCfg((v) => !v)}
                                title="Configurar banca e teto Cap-6"
                            >
                                {activeMode} · Slots {openInActiveMode.length}/{cockpitCfg.maxTotalSlots} · R$ {fmtBrl(currentRiskBudget, 0)}/op
                            </button>
                            <button
                                type="button"
                                className="mw-btn mw-btn-secondary mw-mono"
                                style={{ fontSize: 11 }}
                                onClick={() => setActiveRadarTab("JOURNAL")}
                            >
                                Diário: {journalOverview.openCount} abertas ({journalOverview.totalBest >= 0 ? "+" : ""}R$ {fmtBrl(journalOverview.totalBest, 0)})
                            </button>
                            <button
                                type="button"
                                className="mw-btn mw-btn-secondary"
                                style={{ borderColor: "rgba(56, 189, 248, 0.5)", color: "#7dd3fc" }}
                                onClick={() => setChainModalOpen(true)}
                                disabled={!data}
                            >
                                Grade de Opções ({data?.expiries_meta?.length || 0} venc.)
                            </button>
                        </div>
                    </section>

                    {showBankrollCfg && (
                        <>
            {/* Seção A: Banca & Teto Operacional (Compacta no modo Simples, completa no Pro ou quando expandida) */}
            {!effectiveBankrollExpanded ? (
                <section
                    className="mw-card"
                    style={{
                        padding: "10px 14px",
                        borderLeft: "2px solid #4cc38a",
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "center",
                        flexWrap: "wrap",
                        gap: 10,
                    }}
                >
                    <div className="mw-mono" style={{ display: "flex", alignItems: "center", gap: 14, flexWrap: "wrap", fontSize: 12 }}>
                        <span style={{ color: "var(--mw-text-2)" }}>
                            Patrimônio ({activeMode}): <strong style={{ fontWeight: 600, color: "var(--mw-text-1)" }}>R$ {fmtBrl(currentEquity)}</strong>
                        </span>
                        <span style={{ color: "var(--mw-text-2)" }}>
                            Risco por operação: <strong style={{ fontWeight: 600, color: "var(--mw-accent-ink)" }}>R$ {fmtBrl(currentRiskBudget, 0)}</strong>
                        </span>
                        <span style={{ color: "var(--mw-text-2)" }}>
                            Slots: <strong style={{ fontWeight: 600, color: openInActiveMode.length >= cockpitCfg.maxTotalSlots ? "var(--mw-neg)" : "var(--mw-pos)" }}>{openInActiveMode.length}/{cockpitCfg.maxTotalSlots}</strong>
                        </span>
                        <span style={{ color: "var(--mw-text-2)" }}>
                            Realizado: <strong style={{ fontWeight: 600, color: realizedModePnl >= 0 ? "var(--mw-pos)" : "var(--mw-neg)" }}>{realizedModePnl >= 0 ? "+" : ""}R$ {fmtBrl(realizedModePnl)}</strong>
                        </span>
                    </div>

                    <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                        <span
                            className="mw-mono"
                            style={{
                                fontSize: 11,
                                fontWeight: 500,
                                color: "#38bdf8",
                                background: "rgba(56, 189, 248, 0.12)",
                                border: "1px solid rgba(56, 189, 248, 0.35)",
                                padding: "3px 8px",
                                borderRadius: 5,
                            }}
                        >
                            Simulado PAPER + AUTO
                        </span>
                        <button type="button" className="mw-btn mw-btn-secondary" onClick={() => setShowBankrollCfg(true)}>
                            Configurar banca
                        </button>
                    </div>
                </section>
            ) : (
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
                            <span
                                className="mw-mono"
                                style={{
                                    fontSize: 11,
                                    fontWeight: 500,
                                    color: "#38bdf8",
                                    background: "rgba(56, 189, 248, 0.12)",
                                    border: "1px solid rgba(56, 189, 248, 0.35)",
                                    padding: "4px 9px",
                                    borderRadius: 6,
                                }}
                            >
                                Simulado PAPER + AUTO
                            </span>

                            <button
                                type="button"
                                className="mw-btn mw-btn-secondary"
                                data-active={cockpitCfg.includeStraddle ? "true" : "false"}
                                onClick={() => setCockpitCfg((c) => ({ ...c, includeStraddle: !c.includeStraddle }))}
                            >
                                {cockpitCfg.includeStraddle ? "5 Setups (c/ Straddle)" : "4 Travas (sem Straddle)"}
                            </button>

                            {simpleMode && (
                                <button type="button" className="mw-btn mw-btn-secondary" onClick={() => setShowBankrollCfg(false)}>
                                    Recolher
                                </button>
                            )}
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
            )}


                        </>
                    )}

                    {/* Grade Principal: Oportunidades (Esq) + Simulador & Gráfico de Payoff Inline (Dir) */}
                    <section ref={oppsSectionRef} className="mw-radar-hero">
                        {/* Coluna Esquerda: Lista Focada de Oportunidades / Estratégias */}
                        <div className="mw-card" style={{ padding: "12px 14px", display: "flex", flexDirection: "column", gap: 10 }}>
                            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
                                <div className="mw-track">
                                    {[
                                        { id: "ACTIVE", label: `Prontas (${visibleOpportunities.length})` },
                                        { id: "NEAR", label: `Quase (${visibleNearOpportunities.length})` },
                                        { id: "ASSET", label: `${data?.symbol || symbol} (${visibleStrategies.length})` },
                                    ].map((lt) => (
                                        <button
                                            key={lt.id}
                                            type="button"
                                            className="mw-btn"
                                            data-active={oppListTab === lt.id ? "true" : "false"}
                                            onClick={() => setOppListTab(lt.id)}
                                        >
                                            {oppListTab === lt.id && <span className="mw-dot-accent" />}
                                            <span>{lt.label}</span>
                                        </button>
                                    ))}
                                </div>
                                <button
                                    type="button"
                                    className="mw-btn mw-btn-secondary"
                                    style={{ fontSize: 11 }}
                                    onClick={() => setActiveRadarTab("VALIDATED")}
                                >
                                    Ver curvas 4A
                                </button>
                            </div>

                            {oppListTab === "ACTIVE" && (
                                visibleOpportunities.length > 0 ? (
                                    <div style={{ display: "flex", flexDirection: "column", gap: 8, maxHeight: 680, overflowY: "auto", paddingRight: 2 }}>
                                        {visibleOpportunities.map((op, idx) => {
                                            const sizing = calcSuggestedLot(op.debit, currentRiskBudget);
                                            const cap = checkCapGuardrail(mergedOpenTrades, activeMode, op.symbol, cockpitCfg);
                                            const copyId = `opp_${op.symbol}_${op.id}_${op.expiry}`;
                                            const bMeta = bookBadgeMeta(op.book_status || (op.book_executable ? "BOOK_OK" : "SEM_BOOK"));
                                            const isSimSelected = inlineSimSpec?.item?.simKey === `OP:${op.symbol}:${op.id}:${op.expiry}`;
                                            return (
                                                <article
                                                    key={copyId}
                                                    style={{
                                                        padding: "10px 12px",
                                                        borderRadius: 8,
                                                        background: isSimSelected ? "rgba(56, 189, 248, 0.08)" : "var(--mw-chrome)",
                                                        border: `1px solid ${isSimSelected ? "rgba(56, 189, 248, 0.55)" : "var(--mw-hairline)"}`,
                                                        borderLeft: `3px solid ${isSimSelected ? "#38bdf8" : bMeta.color}`,
                                                        display: "flex",
                                                        flexDirection: "column",
                                                        gap: 7,
                                                    }}
                                                >
                                                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 6 }}>
                                                        <div>
                                                            <div className="mw-mono" style={{ fontSize: 12.5, fontWeight: 700, color: "var(--mw-text-1)" }}>
                                                                #{idx + 1} · {op.symbol}{" "}
                                                                <span style={{ fontWeight: 400, color: "var(--mw-text-3)" }}>
                                                                    R$ {fmtBrl(op.spot)} · {fmtDateBr(op.expiry).slice(0, 5)} ({op.bdays} du)
                                                                </span>
                                                            </div>
                                                            <div style={{ fontSize: 12, fontWeight: 600, color: "#7dd3fc", marginTop: 1 }}>
                                                                {op.short_label}
                                                            </div>
                                                        </div>
                                                        <div style={{ display: "flex", gap: 4, flexWrap: "wrap", justifyContent: "flex-end" }}>
                                                            <span
                                                                className="mw-mono"
                                                                style={{
                                                                    fontSize: 10,
                                                                    fontWeight: 500,
                                                                    color: bMeta.color,
                                                                    background: bMeta.bg,
                                                                    border: `1px solid ${bMeta.border}`,
                                                                    padding: "1px 6px",
                                                                    borderRadius: 4,
                                                                }}
                                                            >
                                                                {bMeta.label}
                                                            </span>
                                                            <span
                                                                className="mw-mono"
                                                                style={{
                                                                    fontSize: 10,
                                                                    color: cap.blocked ? "#e5484d" : "#4cc38a",
                                                                    background: cap.blocked ? "#261316" : "#10231b",
                                                                    border: `1px solid ${cap.blocked ? "rgba(229, 72, 77, 0.35)" : "rgba(76, 195, 138, 0.35)"}`,
                                                                    padding: "1px 6px",
                                                                    borderRadius: 4,
                                                                }}
                                                            >
                                                                {cap.reason}
                                                            </span>
                                                        </div>
                                                    </div>

                                                    <div className="mw-mono" style={{ fontSize: 11, color: "var(--mw-text-2)", display: "flex", flexDirection: "column", gap: 2 }}>
                                                        {(op.legs || []).map((l) => (
                                                            <div key={`${l.ticker}_${l.action}`} style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
                                                                <span>
                                                                    <strong style={{ color: l.action === "BUY" ? "#4cc38a" : "#e5484d" }}>
                                                                        {l.action === "BUY" ? "+" : "-"}
                                                                    </strong>{" "}
                                                                    {l.ticker} ({l.type} {fmtBrl(l.strike)})
                                                                </span>
                                                                <span style={{ color: "var(--mw-text-3)" }}>
                                                                    {l.bid > 0 || l.ask > 0 ? `${fmtBrl(l.bid)} × ${fmtBrl(l.ask)}` : legStatusShort(l.quote_status)}
                                                                </span>
                                                            </div>
                                                        ))}
                                                    </div>

                                                    <div
                                                        className="mw-mono"
                                                        style={{
                                                            display: "grid",
                                                            gridTemplateColumns: "repeat(3, minmax(0, 1fr))",
                                                            gap: 6,
                                                            padding: "6px 8px",
                                                            borderRadius: 6,
                                                            background: "var(--mw-bg)",
                                                            fontSize: 10.5,
                                                        }}
                                                    >
                                                        <div>
                                                            <div style={{ color: "var(--mw-text-3)" }}>Book / Mid</div>
                                                            <div style={{ color: "var(--mw-accent-ink)", fontWeight: 600 }}>
                                                                R$ {fmtBrl(op.debit)} / {fmtBrl(op.net_mid ?? op.debit)}
                                                            </div>
                                                        </div>
                                                        <div>
                                                            <div style={{ color: "var(--mw-text-3)" }}>Lote ({fmtInt(sizing.lot)})</div>
                                                            <div style={{ color: "var(--mw-text-1)", fontWeight: 600 }}>
                                                                Risco R$ {fmtBrl(sizing.actualRisk, 0)}
                                                            </div>
                                                        </div>
                                                        <div>
                                                            <div style={{ color: "var(--mw-text-3)" }}>Alvo / Prazo</div>
                                                            <div style={{ color: "#4cc38a", fontWeight: 600 }}>
                                                                TP {fmtBrl(op.tp_target_debit)} · {fmtDateBr(op.exit_deadline_date).slice(0, 5)}
                                                            </div>
                                                        </div>
                                                    </div>

                                                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                                                        <span className="mw-mono" style={{ fontSize: 10.5, color: "var(--mw-text-3)" }}>
                                                            OOS PF {op.bt_stats?.pf_oos} · WR {op.bt_stats?.wr}%
                                                        </span>
                                                        <div style={{ display: "inline-flex", gap: 5, flexWrap: "wrap" }}>
                                                            <button
                                                                type="button"
                                                                className="mw-btn mw-btn-secondary"
                                                                style={
                                                                    isSimSelected
                                                                        ? { borderColor: "#38bdf8", color: "#7dd3fc", background: "rgba(56, 189, 248, 0.14)" }
                                                                        : undefined
                                                                }
                                                                onClick={() => handleSimulateOpportunity(op, sizing.lot, false)}
                                                            >
                                                                {isSimSelected ? "No Gráfico" : "Simular"}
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
                                                                        ? { opacity: 0.7, borderColor: "rgba(229, 72, 77, 0.35)" }
                                                                        : { borderColor: "rgba(76, 195, 138, 0.45)", color: "#4cc38a" }
                                                                }
                                                                onClick={() =>
                                                                    handleRegisterPosition(
                                                                        {
                                                                            key: op.id,
                                                                            setupId: op.id,
                                                                            symbol: op.symbol,
                                                                            expiry: op.expiry,
                                                                            bdays: op.bdays,
                                                                            spotEntry: op.spot,
                                                                            ivEntry: op.atm_iv,
                                                                            vrpEntry: op.vrp,
                                                                            ivRankEntry: op.iv_rank60,
                                                                            dataSource: op.data_source,
                                                                            bookStatus: op.book_status,
                                                                            bookExecutable: op.book_executable,
                                                                            bookReason: op.book_reason,
                                                                            netMid: op.net_mid,
                                                                            spreadCostUnit: op.spread_cost_unit,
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
                                                    </div>
                                                </article>
                                            );
                                        })}
                                    </div>
                                ) : (
                                    <div style={{ padding: "12px", borderRadius: 8, background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)", fontSize: 12, color: "var(--mw-text-2)", display: "flex", flexDirection: "column", gap: 8 }}>
                                        <div>
                                            {screenerLoading
                                                ? "Varrendo os vencimentos nos 10 ativos líquidos..."
                                                : "Nenhum dos 5 setups validados disparou todos os critérios agora."}
                                        </div>
                                        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                                            {visibleNearOpportunities.length > 0 && (
                                                <button type="button" className="mw-btn mw-btn-secondary" onClick={() => setOppListTab("NEAR")}>
                                                    Ver Quase Prontas ({visibleNearOpportunities.length})
                                                </button>
                                            )}
                                            <button type="button" className="mw-btn mw-btn-secondary" onClick={() => setOppListTab("ASSET")}>
                                                Ver Estratégias de {data?.symbol || symbol}
                                            </button>
                                        </div>
                                    </div>
                                )
                            )}

                            {oppListTab === "NEAR" && (
                                <div style={{ display: "flex", flexDirection: "column", gap: 8, maxHeight: 680, overflowY: "auto" }}>
                                    {!visibleNearOpportunities.length ? (
                                        <div style={{ padding: 12, fontSize: 12, color: "var(--mw-text-3)" }}>
                                            Nenhuma operação a 1 critério do gatilho no momento.
                                        </div>
                                    ) : (
                                        visibleNearOpportunities.map((nop) => {
                                            const missingCrit = (nop.criteria || []).find((c) => !c.ok);
                                            return (
                                                <div
                                                    key={`${nop.symbol}_${nop.id}_${nop.expiry}`}
                                                    style={{
                                                        padding: "9px 11px",
                                                        borderRadius: 8,
                                                        background: "var(--mw-chrome)",
                                                        border: "1px solid var(--mw-hairline)",
                                                        display: "flex",
                                                        justifyContent: "space-between",
                                                        alignItems: "center",
                                                        gap: 8,
                                                    }}
                                                >
                                                    <div>
                                                        <div className="mw-mono" style={{ fontSize: 12, fontWeight: 600, color: "var(--mw-text-1)" }}>
                                                            {nop.symbol} · {nop.short_label}
                                                        </div>
                                                        <div className="mw-mono" style={{ fontSize: 10.5, color: "var(--mw-text-3)" }}>
                                                            {fmtDateBr(nop.expiry).slice(0, 5)} · {nop.bdays} du
                                                        </div>
                                                        <div style={{ fontSize: 11, color: "#d4a259", marginTop: 3 }}>
                                                            Falta: {missingCrit ? `${missingCrit.label} (${missingCrit.actual})` : "—"}
                                                        </div>
                                                    </div>
                                                    <div style={{ display: "flex", gap: 6 }}>
                                                        {nop.legs?.length > 0 && (
                                                            <button
                                                                type="button"
                                                                className="mw-btn mw-btn-secondary"
                                                                onClick={() => handleSimulateOpportunity(nop, calcSuggestedLot(nop.debit, currentRiskBudget).lot, false)}
                                                            >
                                                                Simular
                                                            </button>
                                                        )}
                                                        <button
                                                            type="button"
                                                            className="mw-btn mw-btn-secondary"
                                                            onClick={() => {
                                                                handleSelectSymbol(nop.symbol, nop.expiry);
                                                                setOppListTab("ASSET");
                                                            }}
                                                        >
                                                            Abrir
                                                        </button>
                                                    </div>
                                                </div>
                                            );
                                        })
                                    )}
                                </div>
                            )}

                            {oppListTab === "ASSET" && (
                                <div style={{ display: "flex", flexDirection: "column", gap: 8, maxHeight: 680, overflowY: "auto" }}>
                                    {visibleStrategies.map((st) => {
                                        const fMeta = FIT_META[st.fit] || FIT_META.viable;
                                        const isSelected = inlineSimSpec?.item?.simKey === `ST:${st.key}`;
                                        return (
                                            <div
                                                key={st.key}
                                                style={{
                                                    padding: "9px 11px",
                                                    borderRadius: 8,
                                                    background: isSelected ? "rgba(56, 189, 248, 0.08)" : "var(--mw-chrome)",
                                                    border: `1px solid ${isSelected ? "rgba(56, 189, 248, 0.55)" : "var(--mw-hairline)"}`,
                                                    display: "flex",
                                                    flexDirection: "column",
                                                    gap: 6,
                                                }}
                                            >
                                                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                                                    <div style={{ fontSize: 12.5, fontWeight: 600, color: "var(--mw-text-1)" }}>{st.name}</div>
                                                    <span
                                                        style={{
                                                            fontSize: 10,
                                                            color: fMeta.color,
                                                            background: fMeta.bg,
                                                            border: `1px solid ${fMeta.border}`,
                                                            padding: "1px 6px",
                                                            borderRadius: 4,
                                                            whiteSpace: "nowrap",
                                                        }}
                                                    >
                                                        {fMeta.label}
                                                    </span>
                                                </div>
                                                <div className="mw-mono" style={{ fontSize: 10.5, color: "var(--mw-text-3)", display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: 6 }}>
                                                    <span>{(st.legs || []).map((l) => `${l.action === "BUY" ? "+" : "-"}${l.ticker}`).join(" ")}</span>
                                                    <span style={{ color: "var(--mw-accent-ink)" }}>
                                                        {st.unit === "CREDIT" ? "Créd." : "Déb."} R$ {fmtBrl(st.net)}/op
                                                    </span>
                                                </div>
                                                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6 }}>
                                                    <span className="mw-mono" style={{ fontSize: 10.5, color: "var(--mw-text-3)" }}>
                                                        Lucro: {st.max_profit_brl === null ? "Ilim." : `R$ ${fmtBrl(st.max_profit_brl, 0)}`} · Risco: {st.max_loss_brl === null ? "Ilim." : `R$ ${fmtBrl(st.max_loss_brl, 0)}`}
                                                    </span>
                                                    <div style={{ display: "inline-flex", gap: 5 }}>
                                                        <button
                                                            type="button"
                                                            className="mw-btn mw-btn-secondary"
                                                            style={isSelected ? { borderColor: "#38bdf8", color: "#7dd3fc" } : undefined}
                                                            onClick={() => handleSimulateItem(`ST:${st.key}`, false)}
                                                        >
                                                            {isSelected ? "No Gráfico" : "Simular"}
                                                        </button>
                                                        <button
                                                            type="button"
                                                            className="mw-btn mw-btn-secondary"
                                                            onClick={() => handleAddPaperTrade(st)}
                                                        >
                                                            + {activeMode}
                                                        </button>
                                                    </div>
                                                </div>
                                            </div>
                                        );
                                    })}
                                </div>
                            )}
                        </div>

                        {/* Coluna Direita: Simulador & Gráfico de Payoff Inline */}
                        <OptionsMontageSimulator
                            open={true}
                            embedded={true}
                            onExpandModal={() => setSimModalOpen(true)}
                            onOpenChain={() => setChainModalOpen(true)}
                            optionsList={simOptionsList}
                            selectedItem={inlineSimSpec?.item || null}
                            selectedKey={inlineSimSpec?.item?.simKey || ""}
                            onSelectKey={(k) => {
                                setSimOverrideCtx(null);
                                setSimSelectionKey(k);
                            }}
                            spot={inlineSimSpec?.ctx?.spot ?? data?.spot ?? 0}
                            bdays={inlineSimSpec?.ctx?.bdays ?? data?.bdays ?? 15}
                            atmIv={inlineSimSpec?.ctx?.atmIv ?? data?.atm_iv ?? 30}
                            selicRate={inlineSimSpec?.ctx?.selicRate ?? data?.selic_rate ?? 0.1475}
                            symbol={inlineSimSpec?.ctx?.symbol || data?.symbol || symbol}
                            expiry={inlineSimSpec?.ctx?.expiry || data?.expiry || expiry}
                            expiryLabel={fmtDateBr(inlineSimSpec?.ctx?.expiry || data?.expiry || "").slice(0, 5)}
                            isOverride={Boolean(inlineSimSpec?.isOverride)}
                            defaultLot={inlineSimSpec?.ctx?.defaultLot ?? lot}
                            activeMode={activeMode}
                            simpleMode={simpleMode}
                            onRegisterSimulated={handleRegisterSimulated}
                        />
                    </section>

                    {/* Camadas Técnicas Recolhidas por Padrão */}
                    <section className="mw-card" style={{ padding: "10px 14px", display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
                        <div>
                            <div style={{ fontSize: 12.5, fontWeight: 600, color: "var(--mw-text-1)" }}>
                                Camadas técnicas complementares ({data?.symbol || symbol})
                            </div>
                            <div style={{ fontSize: 11.5, color: "var(--mw-text-3)" }}>
                                Screener completo dos 10 ativos, diagnóstico de 12 indicadores, mapa de Open Interest e Playbook
                            </div>
                        </div>
                        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                            <button
                                type="button"
                                className="mw-btn mw-btn-secondary"
                                data-active={showFullScreener ? "true" : "false"}
                                onClick={() => setShowFullScreener((v) => !v)}
                            >
                                {showFullScreener ? "Ocultar Screener Top 10" : "Screener Top 10"}
                            </button>
                            <button
                                type="button"
                                className="mw-btn mw-btn-secondary"
                                data-active={showTechDetails ? "true" : "false"}
                                onClick={() => setShowTechDetails((v) => !v)}
                            >
                                {showTechDetails ? "Ocultar Diagnóstico & OI" : "Diagnóstico, OI & Playbook"}
                            </button>
                        </div>
                    </section>

            {/* Screener dos 10 ativos */}
            {effectiveFullScreener && (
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

            {effectiveShowTech && (
                <>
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
                </>
            )}

                </>
            )}

            {/* ABA 2: Diário Zero-Repintura (Auto / Real / Paper) */}
            {activeRadarTab === "JOURNAL" && (
                <>
            {/* Seção A: Banca & Teto Operacional (Compacta no modo Simples, completa no Pro ou quando expandida) */}
            {!effectiveBankrollExpanded ? (
                <section
                    className="mw-card"
                    style={{
                        padding: "10px 14px",
                        borderLeft: "2px solid #4cc38a",
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "center",
                        flexWrap: "wrap",
                        gap: 10,
                    }}
                >
                    <div className="mw-mono" style={{ display: "flex", alignItems: "center", gap: 14, flexWrap: "wrap", fontSize: 12 }}>
                        <span style={{ color: "var(--mw-text-2)" }}>
                            Patrimônio ({activeMode}): <strong style={{ fontWeight: 600, color: "var(--mw-text-1)" }}>R$ {fmtBrl(currentEquity)}</strong>
                        </span>
                        <span style={{ color: "var(--mw-text-2)" }}>
                            Risco por operação: <strong style={{ fontWeight: 600, color: "var(--mw-accent-ink)" }}>R$ {fmtBrl(currentRiskBudget, 0)}</strong>
                        </span>
                        <span style={{ color: "var(--mw-text-2)" }}>
                            Slots: <strong style={{ fontWeight: 600, color: openInActiveMode.length >= cockpitCfg.maxTotalSlots ? "var(--mw-neg)" : "var(--mw-pos)" }}>{openInActiveMode.length}/{cockpitCfg.maxTotalSlots}</strong>
                        </span>
                        <span style={{ color: "var(--mw-text-2)" }}>
                            Realizado: <strong style={{ fontWeight: 600, color: realizedModePnl >= 0 ? "var(--mw-pos)" : "var(--mw-neg)" }}>{realizedModePnl >= 0 ? "+" : ""}R$ {fmtBrl(realizedModePnl)}</strong>
                        </span>
                    </div>

                    <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                        <span
                            className="mw-mono"
                            style={{
                                fontSize: 11,
                                fontWeight: 500,
                                color: "#38bdf8",
                                background: "rgba(56, 189, 248, 0.12)",
                                border: "1px solid rgba(56, 189, 248, 0.35)",
                                padding: "3px 8px",
                                borderRadius: 5,
                            }}
                        >
                            Simulado PAPER + AUTO
                        </span>
                        <button type="button" className="mw-btn mw-btn-secondary" onClick={() => setShowBankrollCfg(true)}>
                            Configurar banca
                        </button>
                    </div>
                </section>
            ) : (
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
                            <span
                                className="mw-mono"
                                style={{
                                    fontSize: 11,
                                    fontWeight: 500,
                                    color: "#38bdf8",
                                    background: "rgba(56, 189, 248, 0.12)",
                                    border: "1px solid rgba(56, 189, 248, 0.35)",
                                    padding: "4px 9px",
                                    borderRadius: 6,
                                }}
                            >
                                Simulado PAPER + AUTO
                            </span>

                            <button
                                type="button"
                                className="mw-btn mw-btn-secondary"
                                data-active={cockpitCfg.includeStraddle ? "true" : "false"}
                                onClick={() => setCockpitCfg((c) => ({ ...c, includeStraddle: !c.includeStraddle }))}
                            >
                                {cockpitCfg.includeStraddle ? "5 Setups (c/ Straddle)" : "4 Travas (sem Straddle)"}
                            </button>

                            {simpleMode && (
                                <button type="button" className="mw-btn mw-btn-secondary" onClick={() => setShowBankrollCfg(false)}>
                                    Recolher
                                </button>
                            )}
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
            )}


            {/* Seção E: Diário Persistente Zero-Repintura & Posições Abertas */}
            <section ref={journalSectionRef} className="mw-card" style={{ padding: "14px 16px", display: "flex", flexDirection: "column", gap: 10 }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
                    <div style={{ borderLeft: "2px solid #38bdf8", paddingLeft: 10 }}>
                        <h2 style={{ fontSize: 14, fontWeight: 600, color: "var(--mw-text-1)" }}>
                            Diário Zero-Repintura &amp; Posições Abertas ({mergedOpenTrades.length} abertas · {mergedClosedTrades.length} encerradas)
                        </h2>
                        <span style={{ fontSize: 12, color: "var(--mw-text-3)" }}>
                            Entrada congelada pelo book no servidor · MTM conservador na liquidação (BUY zera no Bid, SELL zera no Ask){quotesTimestamp ? ` · ${quotesTimestamp}` : ""}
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
                                Abertas ({mergedOpenTrades.length})
                            </button>
                            <button
                                type="button"
                                className="mw-btn"
                                data-active={journalTab === "CLOSED" ? "true" : "false"}
                                onClick={() => setJournalTab("CLOSED")}
                            >
                                Histórico ({mergedClosedTrades.length})
                            </button>
                        </div>

                        <div className="mw-track">
                            {["ALL", "AUTO_RADAR", "PAPER"].map((flt) => (
                                <button
                                    key={flt}
                                    type="button"
                                    className="mw-btn mw-mono"
                                    data-active={journalFilter === flt ? "true" : "false"}
                                    onClick={() => setJournalFilter(flt)}
                                >
                                    {flt === "ALL" ? "Todas" : flt === "AUTO_RADAR" ? "AUTO" : flt}
                                </button>
                            ))}
                        </div>

                        <button
                            type="button"
                            className="mw-btn mw-btn-secondary"
                            onClick={() => {
                                loadJournal(true);
                                if (openTickersKey) loadOpenQuotes(openTickersKey);
                            }}
                            disabled={journalLoading}
                        >
                            {journalLoading ? "Atualizando MTM..." : "Atualizar MTM"}
                        </button>

                        {mergedClosedTrades.length > 0 && (
                            <button type="button" className="mw-btn mw-btn-secondary" onClick={handleExportClosedCsv}>
                                Exportar CSV
                            </button>
                        )}
                    </div>
                </div>

                {journalNotice && (
                    <div
                        className="mw-mono"
                        style={{
                            padding: "7px 10px",
                            borderRadius: 6,
                            background: "var(--mw-chrome)",
                            border: "1px solid var(--mw-hairline)",
                            color: "var(--mw-accent-ink)",
                            fontSize: 11.5,
                            display: "flex",
                            justifyContent: "space-between",
                            alignItems: "center",
                            gap: 8,
                        }}
                    >
                        <span>{journalNotice}</span>
                        <button type="button" className="mw-btn mw-btn-secondary" onClick={() => setJournalNotice("")}>
                            Fechar
                        </button>
                    </div>
                )}

                {(serverJournal?.summary?.[journalFilter] || visibleOpenSummary.count > 0) && (
                    <div style={{ display: "grid", gridTemplateColumns: "repeat(4, minmax(120px, 1fr))", gap: 8 }}>
                        {(() => {
                            const sm = serverJournal?.summary?.[journalFilter] || {};
                            const allBook = visibleOpenSummary.count > 0 && visibleOpenSummary.withBook === visibleOpenSummary.count;
                            const mixedBook = visibleOpenSummary.withBook > 0 && visibleOpenSummary.withBook < visibleOpenSummary.count;
                            const hasEst = visibleOpenSummary.withBook === 0 && visibleOpenSummary.withMid > 0;
                            const openVal = allBook
                                ? visibleOpenSummary.totalLiq
                                : mixedBook
                                ? visibleOpenSummary.totalBest
                                : hasEst
                                ? visibleOpenSummary.totalMid
                                : 0;
                            const openDenom = allBook
                                ? visibleOpenSummary.entryBrlBook
                                : mixedBook
                                ? visibleOpenSummary.entryBrlBest
                                : hasEst
                                ? visibleOpenSummary.entryBrlMid
                                : 0;
                            const openPct = openDenom > 0 ? (openVal / openDenom) * 100 : null;
                            const pctStr = openPct !== null ? ` (${openPct >= 0 ? "+" : ""}${openPct.toFixed(1).replace(".", ",")}%)` : "";
                            const openBoxTitle = allBook
                                ? "Resultado Aberto (Book Real)"
                                : mixedBook
                                ? "Resultado Aberto (Book + Ref.)"
                                : hasEst
                                ? "Resultado Aberto (Estimado EOD)"
                                : "Resultado Aberto";
                            const hasAnyVal = allBook || mixedBook || hasEst;
                            const openBoxVal = hasAnyVal
                                ? `${openVal >= 0 ? "+" : ""}R$ ${fmtBrl(openVal)}${pctStr}`
                                : "R$ 0,00";
                            const openBoxCol = hasAnyVal
                                ? openVal >= 0
                                    ? "var(--mw-pos)"
                                    : "var(--mw-neg)"
                                : "var(--mw-text-2)";
                            const openCountDesc = allBook
                                ? `${visibleOpenSummary.withBook} c/ book ao vivo`
                                : mixedBook
                                ? `${visibleOpenSummary.withBook} book · ${visibleOpenSummary.count - visibleOpenSummary.withBook} ref.`
                                : visibleOpenSummary.count > 0
                                ? "pregão fechado / EOD"
                                : "nenhuma";
                            return [
                                ["Posições Abertas", `${visibleOpenSummary.count} (${openCountDesc})`, "var(--mw-text-1)"],
                                [openBoxTitle, openBoxVal, openBoxCol],
                                ["PnL Realizado", `${Number(sm.realized_pnl_brl || 0) >= 0 ? "+" : ""}R$ ${fmtBrl(sm.realized_pnl_brl || 0)}`, Number(sm.realized_pnl_brl || 0) >= 0 ? "var(--mw-pos)" : "var(--mw-neg)"],
                                ["Win Rate", sm.win_rate_pct !== null && sm.win_rate_pct !== undefined ? `${sm.win_rate_pct}% (${sm.wins_count}/${sm.closed_count})` : "—", "var(--mw-accent-ink)"],
                            ].map(([lbl, val, col]) => (
                                <div key={lbl} style={{ padding: "6px 10px", borderRadius: 6, background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)" }}>
                                    <div style={{ fontSize: 10, color: "var(--mw-text-3)" }}>{lbl}</div>
                                    <div className="mw-mono" style={{ fontSize: 12.5, fontWeight: 600, color: col, marginTop: 2 }}>
                                        {val}
                                    </div>
                                </div>
                            ));
                        })()}
                    </div>
                )}

                {journalTab === "OPEN" ? (
                    visibleJournalOpen.length === 0 ? (
                        <div style={{ padding: "12px", borderRadius: 6, background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)", fontSize: 12, color: "var(--mw-text-3)" }}>
                            Nenhuma posição aberta neste filtro. Sinais validados <strong style={{ color: "var(--mw-text-1)", fontWeight: 500 }}>ACTIVE com BOOK OK</strong> entram automaticamente em <strong style={{ color: "var(--mw-text-1)", fontWeight: 500 }}>AUTO</strong>, ou clique em <strong style={{ color: "var(--mw-text-1)", fontWeight: 500 }}>+ {activeMode}</strong> em qualquer card confirmando seu preço executado.
                        </div>
                    ) : (
                        <>
                            <OpenPositionChartPanel
                                openTrades={visibleJournalOpen}
                                selectedTradeId={selectedJournalChartId}
                                onSelectTradeId={setSelectedJournalChartId}
                                liveQuotes={liveQuotes}
                                screenerRows={screener?.rows || []}
                                currentAnalyzeData={data}
                                priceLookup={priceLookup}
                                computeConservativeMtm={computeConservativeMtm}
                                onOpenInSimulator={handleOpenJournalTradeInSimulator}
                                onStartClose={handleStartClose}
                            />

                            <div style={{ overflowX: "auto" }}>
                            <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 12 }}>
                                <thead>
                                    <tr style={{ borderBottom: "1px solid var(--mw-hairline)", color: "var(--mw-text-3)", textAlign: "left" }}>
                                        <th style={{ padding: "6px 8px", fontWeight: 500 }}>Carteira / Entrada</th>
                                        <th style={{ padding: "6px 8px", fontWeight: 500 }}>Ativo / Venc.</th>
                                        <th style={{ padding: "6px 8px", fontWeight: 500 }}>Estratégia</th>
                                        <th style={{ padding: "6px 8px", fontWeight: 500 }}>Pernas &amp; Book Atual</th>
                                        <th style={{ padding: "6px 8px", fontWeight: 500 }}>Lote</th>
                                        <th style={{ padding: "6px 8px", fontWeight: 500 }}>Entrada Congelada</th>
                                        <th style={{ padding: "6px 8px", fontWeight: 500 }}>Resultado Aberto</th>
                                        <th style={{ padding: "6px 8px", fontWeight: 500 }}>Status Saída</th>
                                        <th style={{ padding: "6px 8px", fontWeight: 500, textAlign: "right" }}>Ações</th>
                                    </tr>
                                </thead>
                                <tbody>
                                    {visibleJournalOpen.map((pt) => {
                                        const mtm = computeConservativeMtm(pt, liveQuotes, priceLookup, data);
                                        const ptMode = pt.mode || "PAPER";
                                        const bMeta = bookBadgeMeta(mtm.bookStatus);
                                        const modeStyle =
                                            ptMode === "AUTO_RADAR"
                                                ? { label: "AUTO RADAR", color: "#d4a259", bg: "#211d17" }
                                                : ptMode === "REAL"
                                                ? { label: "REAL", color: "#4cc38a", bg: "#10231b" }
                                                : { label: "PAPER", color: "#38bdf8", bg: "rgba(56, 189, 248, 0.12)" };

                                        const refUnit = mtm.liqUnit ?? mtm.midUnit;
                                        let tpPct = null;
                                        if (refUnit !== null && pt.tpTargetDebit && pt.tpTargetDebit > pt.netEntry) {
                                            tpPct = Math.round(((refUnit - pt.netEntry) / (pt.tpTargetDebit - pt.netEntry)) * 100);
                                        }

                                        let alertBadge = { label: "Em aberto", color: "var(--mw-text-2)", bg: "var(--mw-chrome)", border: "var(--mw-hairline)" };
                                        if (mtm.liqUnit !== null && pt.tpTargetDebit && mtm.liqUnit >= pt.tpTargetDebit) {
                                            alertBadge = { label: "BATEU TP", color: "#4cc38a", bg: "#10231b", border: "rgba(76, 195, 138, 0.45)" };
                                        } else if (mtm.liqUnit !== null && pt.slTargetDebit && mtm.liqUnit <= pt.slTargetDebit) {
                                            alertBadge = { label: "BATEU STOP -50%", color: "#e5484d", bg: "#261316", border: "rgba(229, 72, 77, 0.45)" };
                                        } else if (pt.exitDeadlineDate && todayIso >= pt.exitDeadlineDate) {
                                            alertBadge = { label: "SAIR HOJE (Prazo)", color: "#d4a259", bg: "#211d17", border: "rgba(212, 162, 89, 0.45)" };
                                        }

                                        const entryTotalBrl = Math.abs(Number(pt.netEntry || 0)) * Number(pt.lot || 0);
                                        const hasLiveLiq = mtm.pnlLiqBrl !== null && mtm.pnlLiqBrl !== undefined;
                                        const hasMidEst = mtm.pnlMidBrl !== null && mtm.pnlMidBrl !== undefined;
                                        const displayPnl = hasLiveLiq ? mtm.pnlLiqBrl : hasMidEst ? mtm.pnlMidBrl : null;
                                        const displayUnit = hasLiveLiq ? mtm.liqUnit : hasMidEst ? mtm.midUnit : null;
                                        const displayPct = displayPnl !== null && entryTotalBrl > 0 ? (displayPnl / entryTotalBrl) * 100 : null;

                                        const isChartSel = selectedJournalChartId === pt.id;
                                        return (
                                            <tr
                                                key={pt.id}
                                                style={{
                                                    borderBottom: "1px solid var(--mw-hairline)",
                                                    background: isChartSel ? "rgba(56, 189, 248, 0.07)" : undefined,
                                                }}
                                            >
                                                <td style={{ padding: "6px 8px" }}>
                                                    <span
                                                        className="mw-mono"
                                                        style={{
                                                            fontSize: 10.5,
                                                            fontWeight: 500,
                                                            color: modeStyle.color,
                                                            background: modeStyle.bg,
                                                            padding: "2px 6px",
                                                            borderRadius: 4,
                                                            display: "inline-block",
                                                        }}
                                                    >
                                                        {modeStyle.label}
                                                    </span>
                                                    <div className="mw-mono" style={{ fontSize: 10, color: "var(--mw-text-3)", marginTop: 2 }}>
                                                        {pt.createdAt}
                                                    </div>
                                                </td>
                                                <td className="mw-mono" style={{ padding: "6px 8px", color: "var(--mw-text-1)" }}>
                                                    {pt.symbol} · {fmtDateBr(pt.expiry).slice(0, 5)}
                                                    {pt.spotEntry && (
                                                        <div style={{ fontSize: 10, color: "var(--mw-text-3)" }}>Spot R$ {fmtBrl(pt.spotEntry)}</div>
                                                    )}
                                                </td>
                                                <td style={{ padding: "6px 8px", color: "var(--mw-text-1)", fontWeight: 500 }}>
                                                    {pt.name}
                                                    {pt.tpTargetDebit && (
                                                        <div className="mw-mono" style={{ fontSize: 10.5, fontWeight: 400, color: "var(--mw-text-3)" }}>
                                                            TP R$ {fmtBrl(pt.tpTargetDebit)} · Prazo {fmtDateBr(pt.exitDeadlineDate).slice(0, 5)}
                                                        </div>
                                                    )}
                                                </td>
                                                <td className="mw-mono" style={{ padding: "6px 8px", color: "var(--mw-text-2)", fontSize: 10.5 }}>
                                                    {(mtm.mtmLegs || pt.legs || []).map((l, idx) => (
                                                        <div key={`${l.ticker}_${idx}`} style={{ whiteSpace: "nowrap" }}>
                                                            {l.action === "BUY" ? "+" : "-"}{l.ticker}:{" "}
                                                            <span style={{ color: l.quote_status === "LIVE_BOOK" ? "var(--mw-text-1)" : "var(--mw-text-3)" }}>
                                                                {l.bid > 0 || l.ask > 0
                                                                    ? `${fmtBrl(l.bid)}×${fmtBrl(l.ask)}${l.bid_qty || l.ask_qty ? ` (${fmtInt(l.bid_qty)}×${fmtInt(l.ask_qty)})` : ""}`
                                                                    : Number(l.last || l.mid || 0) > 0
                                                                    ? `R$ ${fmtBrl(l.last || l.mid)} (${legStatusShort(l.quote_status)})`
                                                                    : legStatusShort(l.quote_status)}
                                                            </span>
                                                        </div>
                                                    ))}
                                                    <span
                                                        style={{
                                                            display: "inline-block",
                                                            marginTop: 2,
                                                            fontSize: 9.5,
                                                            color: bMeta.color,
                                                            background: bMeta.bg,
                                                            border: `1px solid ${bMeta.border}`,
                                                            padding: "1px 5px",
                                                            borderRadius: 4,
                                                        }}
                                                    >
                                                        {bMeta.label}
                                                    </span>
                                                </td>
                                                <td className="mw-mono" style={{ padding: "6px 8px", color: "var(--mw-text-2)" }}>
                                                    {fmtInt(pt.lot)}
                                                </td>
                                                <td className="mw-mono" style={{ padding: "6px 8px", color: "var(--mw-text-2)" }}>
                                                    {pt.unit === "CREDIT" ? "Créd." : "Déb."} R$ {fmtBrl(pt.netEntry * pt.lot)}
                                                    <div style={{ fontSize: 10, color: "var(--mw-text-3)" }}>
                                                        R$ {fmtBrl(pt.netEntry)}/op · {pt.bookStatusEntry}
                                                    </div>
                                                    {pt.entrySpreadCostUnit > 0 && (
                                                        <div style={{ fontSize: 10, color: "var(--mw-text-3)" }}>
                                                            Spread ent. R$ {fmtBrl(pt.entrySpreadCostUnit)}/op
                                                        </div>
                                                    )}
                                                </td>
                                                <td
                                                    className="mw-mono"
                                                    style={{
                                                        padding: "6px 8px",
                                                        color:
                                                            displayPnl === null
                                                                ? "var(--mw-text-3)"
                                                                : displayPnl >= 0
                                                                ? "var(--mw-pos)"
                                                                : "var(--mw-neg)",
                                                    }}
                                                >
                                                    <div style={{ fontSize: 13, fontWeight: 600 }}>
                                                        {displayPnl === null
                                                            ? "Sem cotação"
                                                            : `${displayPnl >= 0 ? "+" : ""}R$ ${fmtBrl(displayPnl)}${
                                                                  displayPct !== null
                                                                      ? ` (${displayPct >= 0 ? "+" : ""}${displayPct.toFixed(1).replace(".", ",")}%)`
                                                                      : ""
                                                              }`}
                                                    </div>
                                                    {hasLiveLiq ? (
                                                        <span
                                                            style={{
                                                                display: "inline-block",
                                                                marginTop: 2,
                                                                fontSize: 9.5,
                                                                fontWeight: 500,
                                                                color: "#4cc38a",
                                                                background: "#10231b",
                                                                border: "1px solid rgba(76, 195, 138, 0.4)",
                                                                padding: "1px 5px",
                                                                borderRadius: 4,
                                                            }}
                                                        >
                                                            Book real (2 pontas)
                                                        </span>
                                                    ) : hasMidEst ? (
                                                        <span
                                                            style={{
                                                                display: "inline-block",
                                                                marginTop: 2,
                                                                fontSize: 9.5,
                                                                fontWeight: 500,
                                                                color: "#d4a259",
                                                                background: "#211d17",
                                                                border: "1px solid rgba(212, 162, 89, 0.4)",
                                                                padding: "1px 5px",
                                                                borderRadius: 4,
                                                            }}
                                                        >
                                                            {mtm.bookStatus === "EOD_REF" ? "Estimado · pregão fechado" : "Estimado · sem book 2p"}
                                                        </span>
                                                    ) : null}
                                                    {displayUnit !== null && (
                                                        <div style={{ fontSize: 10.5, fontWeight: 400, color: "var(--mw-text-2)", marginTop: 2 }}>
                                                            R$ {fmtBrl(pt.netEntry)} → R$ {fmtBrl(displayUnit)}/op
                                                            {tpPct !== null ? ` · ${tpPct}% do TP` : ""}
                                                        </div>
                                                    )}
                                                    {hasLiveLiq && hasMidEst && (
                                                        <div style={{ fontSize: 10, fontWeight: 400, color: "var(--mw-text-3)" }}>
                                                            Ref. Mid {mtm.pnlMidBrl >= 0 ? "+" : ""}R$ {fmtBrl(mtm.pnlMidBrl)}
                                                        </div>
                                                    )}
                                                    {(pt.mfe_liq_brl !== null && pt.mfe_liq_brl !== undefined) && (
                                                        <div style={{ fontSize: 10, fontWeight: 400, color: "var(--mw-text-3)" }}>
                                                            MFE {fmtBrl(pt.mfe_liq_brl, 0)} · MAE {fmtBrl(pt.mae_liq_brl, 0)}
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
                                                                style={
                                                                    isChartSel
                                                                        ? { borderColor: "#38bdf8", color: "#7dd3fc", background: "rgba(56, 189, 248, 0.14)" }
                                                                        : undefined
                                                                }
                                                                onClick={() => {
                                                                    setSelectedJournalChartId(pt.id);
                                                                    scrollToSection(journalSectionRef);
                                                                }}
                                                            >
                                                                {isChartSel ? "No Gráfico" : "Gráfico"}
                                                            </button>
                                                            <button
                                                                type="button"
                                                                className="mw-btn mw-btn-secondary"
                                                                onClick={() => handleStartClose(pt, mtm.liqUnit ?? mtm.midUnit ?? pt.netEntry)}
                                                            >
                                                                Encerrar
                                                            </button>
                                                            {ptMode !== "AUTO_RADAR" && (
                                                                <button
                                                                    type="button"
                                                                    className="mw-btn mw-btn-secondary"
                                                                    onClick={() => handleRemovePaper(pt)}
                                                                >
                                                                    Excluir
                                                                </button>
                                                            )}
                                                        </div>
                                                    )}
                                                </td>
                                            </tr>
                                        );
                                    })}
                                </tbody>
                            </table>
                            </div>
                        </>
                    )
                ) : visibleJournalClosed.length === 0 ? (
                    <div style={{ padding: "12px", borderRadius: 6, background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)", fontSize: 12, color: "var(--mw-text-3)" }}>
                        Nenhuma operação encerrada registrada ainda. Ao clicar em <strong style={{ color: "var(--mw-text-1)", fontWeight: 500 }}>Encerrar</strong> numa posição aberta (ou quando o <strong style={{ color: "var(--mw-text-1)", fontWeight: 500 }}>AUTO RADAR</strong> atinge TP/SL/Prazo), o resultado realizado fica congelado aqui.
                    </div>
                ) : (
                    <div style={{ overflowX: "auto" }}>
                        <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 12 }}>
                            <thead>
                                <tr style={{ borderBottom: "1px solid var(--mw-hairline)", color: "var(--mw-text-3)", textAlign: "left" }}>
                                    <th style={{ padding: "6px 8px", fontWeight: 500 }}>Carteira</th>
                                    <th style={{ padding: "6px 8px", fontWeight: 500 }}>Entrada → Saída</th>
                                    <th style={{ padding: "6px 8px", fontWeight: 500 }}>Ativo / Venc.</th>
                                    <th style={{ padding: "6px 8px", fontWeight: 500 }}>Estratégia</th>
                                    <th style={{ padding: "6px 8px", fontWeight: 500 }}>Lote</th>
                                    <th style={{ padding: "6px 8px", fontWeight: 500 }}>Preço Ent. → Saída</th>
                                    <th style={{ padding: "6px 8px", fontWeight: 500 }}>MFE / MAE</th>
                                    <th style={{ padding: "6px 8px", fontWeight: 500 }}>PnL Realizado</th>
                                    <th style={{ padding: "6px 8px", fontWeight: 500 }}>Motivo</th>
                                </tr>
                            </thead>
                            <tbody>
                                {visibleJournalClosed.map((ct) => {
                                    const cMode = ct.mode || "PAPER";
                                    const modeStyle =
                                        cMode === "AUTO_RADAR"
                                            ? { label: "AUTO RADAR", color: "#d4a259", bg: "#211d17" }
                                            : cMode === "REAL"
                                            ? { label: "REAL", color: "#4cc38a", bg: "#10231b" }
                                            : { label: "PAPER", color: "#38bdf8", bg: "rgba(56, 189, 248, 0.12)" };
                                    return (
                                        <tr key={ct.id} style={{ borderBottom: "1px solid var(--mw-hairline)" }}>
                                            <td style={{ padding: "6px 8px" }}>
                                                <span
                                                    className="mw-mono"
                                                    style={{
                                                        fontSize: 10.5,
                                                        fontWeight: 500,
                                                        color: modeStyle.color,
                                                        background: modeStyle.bg,
                                                        padding: "2px 6px",
                                                        borderRadius: 4,
                                                    }}
                                                >
                                                    {modeStyle.label}
                                                </span>
                                            </td>
                                            <td className="mw-mono" style={{ padding: "6px 8px", color: "var(--mw-text-3)", fontSize: 10.5 }}>
                                                <div>{ct.createdAt}</div>
                                                <div>→ {ct.closedAt}</div>
                                            </td>
                                            <td className="mw-mono" style={{ padding: "6px 8px", color: "var(--mw-text-1)" }}>
                                                {ct.symbol} · {fmtDateBr(ct.expiry).slice(0, 5)}
                                            </td>
                                            <td style={{ padding: "6px 8px", color: "var(--mw-text-2)" }}>{ct.name}</td>
                                            <td className="mw-mono" style={{ padding: "6px 8px", color: "var(--mw-text-2)" }}>{fmtInt(ct.lot)}</td>
                                            <td className="mw-mono" style={{ padding: "6px 8px", color: "var(--mw-text-2)" }}>
                                                R$ {fmtBrl(ct.netEntry)} → R$ {fmtBrl(ct.exitDebit)}
                                            </td>
                                            <td className="mw-mono" style={{ padding: "6px 8px", color: "var(--mw-text-3)", fontSize: 11 }}>
                                                {ct.mfe_liq_brl !== null && ct.mfe_liq_brl !== undefined
                                                    ? `${fmtBrl(ct.mfe_liq_brl, 0)} / ${fmtBrl(ct.mae_liq_brl, 0)}`
                                                    : "—"}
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


                </>
            )}

            {/* ABA 3: Setups Validados & Curvas de Capital */}
            {activeRadarTab === "VALIDATED" && (
                <OptionsValidatedPortfolioTab
                    apiBase={apiBase}
                    authFetch={authFetch}
                    data={data}
                    cockpitCfg={cockpitCfg}
                    mergedOpenTrades={mergedOpenTrades}
                    activeMode={activeMode}
                    currentRiskBudget={currentRiskBudget}
                    onSelectExpiry={handleSelectExpiry}
                    onSimulateSetup={(simKey) => handleSimulateItem(simKey, false)}
                    onRegisterSetup={handleRegisterPosition}
                    onCopyOrder={handleCopyOrder}
                    copiedKey={copiedKey}
                    onOpenChain={() => setChainModalOpen(true)}
                    calcSuggestedLot={calcSuggestedLot}
                    checkCapGuardrail={checkCapGuardrail}
                    formatOrderTicket={formatOrderTicket}
                />
            )}

            {/* Modal de Confirmação & Preço Real de Execução no Book */}
            {registerDraft && (
                <div
                    role="dialog"
                    aria-modal="true"
                    style={{
                        position: "fixed",
                        inset: 0,
                        zIndex: 60,
                        background: "rgba(10, 12, 18, 0.86)",
                        display: "flex",
                        alignItems: "center",
                        justifyContent: "center",
                        padding: 16,
                    }}
                >
                    <div
                        className="mw-card"
                        style={{
                            width: "100%",
                            maxWidth: 560,
                            padding: 18,
                            display: "flex",
                            flexDirection: "column",
                            gap: 12,
                            border: "1px solid var(--mw-hairline-strong)",
                            borderLeft: "2px solid #38bdf8",
                        }}
                    >
                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 10 }}>
                            <div>
                                <div className="mw-mono" style={{ fontSize: 11, color: "var(--mw-text-3)" }}>
                                    CONFERÊNCIA DE BOOK · {registerDraft.symbol} · Venc. {fmtDateBr(registerDraft.expiry)}
                                </div>
                                <h3 style={{ margin: "2px 0 0", fontSize: 15, fontWeight: 600, color: "var(--mw-text-1)" }}>
                                    {registerDraft.name}
                                </h3>
                            </div>
                            <span
                                className="mw-mono"
                                style={{
                                    fontSize: 10.5,
                                    fontWeight: 500,
                                    color: bookBadgeMeta(registerDraft.bookStatus).color,
                                    background: bookBadgeMeta(registerDraft.bookStatus).bg,
                                    border: `1px solid ${bookBadgeMeta(registerDraft.bookStatus).border}`,
                                    padding: "2px 8px",
                                    borderRadius: 5,
                                }}
                            >
                                {bookBadgeMeta(registerDraft.bookStatus).label}
                            </span>
                        </div>

                        {registerDraft.bookStatus !== "BOOK_OK" && (
                            <div
                                style={{
                                    padding: "8px 10px",
                                    borderRadius: 6,
                                    background: "#211d17",
                                    border: "1px solid rgba(212, 162, 89, 0.35)",
                                    color: "#d4a259",
                                    fontSize: 11.5,
                                    lineHeight: 1.45,
                                }}
                            >
                                Atenção: {registerDraft.bookReason || "nem todas as pernas têm book 2 pontas ativo neste instante"}. Confira o book da corretora e informe o preço líquido real executado abaixo.
                            </div>
                        )}

                        <div style={{ overflowX: "auto" }}>
                            <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 11.5 }}>
                                <thead>
                                    <tr style={{ borderBottom: "1px solid var(--mw-hairline)", color: "var(--mw-text-3)", textAlign: "left" }}>
                                        <th style={{ padding: "4px 6px", fontWeight: 500 }}>Perna</th>
                                        <th style={{ padding: "4px 6px", fontWeight: 500 }}>Ticker</th>
                                        <th style={{ padding: "4px 6px", fontWeight: 500 }}>Bid × Ask (Book)</th>
                                        <th style={{ padding: "4px 6px", fontWeight: 500, textAlign: "right" }}>Preço Ref.</th>
                                    </tr>
                                </thead>
                                <tbody>
                                    {(registerDraft.legs || []).map((l, idx) => (
                                        <tr key={idx} style={{ borderBottom: "1px solid var(--mw-hairline)" }}>
                                            <td className="mw-mono" style={{ padding: "4px 6px", fontWeight: 600, color: l.action === "BUY" ? "var(--mw-pos)" : "var(--mw-neg)" }}>
                                                {l.action === "BUY" ? "COMPRA" : "VENDA"} {l.type} {fmtBrl(l.strike)}
                                            </td>
                                            <td className="mw-mono" style={{ padding: "4px 6px", color: "var(--mw-text-1)" }}>{l.ticker}</td>
                                            <td className="mw-mono" style={{ padding: "4px 6px", color: "var(--mw-text-2)" }}>
                                                {l.bid > 0 || l.ask > 0 ? `${fmtBrl(l.bid)} × ${fmtBrl(l.ask)}` : legStatusShort(l.quote_status)}
                                            </td>
                                            <td className="mw-mono" style={{ padding: "4px 6px", textAlign: "right", color: "var(--mw-accent-ink)" }}>
                                                R$ {fmtBrl(l.price)}
                                            </td>
                                        </tr>
                                    ))}
                                </tbody>
                            </table>
                        </div>

                        <div style={{ display: "grid", gridTemplateColumns: "repeat(3, minmax(0, 1fr))", gap: 10 }}>
                            <div style={{ display: "flex", flexDirection: "column", gap: 4, fontSize: 11.5, color: "var(--mw-text-2)" }}>
                                <span>Carteira</span>
                                <div
                                    className="mw-mono"
                                    style={{
                                        height: 30,
                                        padding: "0 10px",
                                        borderRadius: 6,
                                        border: "1px solid rgba(56, 189, 248, 0.35)",
                                        background: "rgba(56, 189, 248, 0.1)",
                                        color: "#7dd3fc",
                                        fontSize: 12,
                                        fontWeight: 600,
                                        display: "flex",
                                        alignItems: "center",
                                    }}
                                >
                                    PAPER (Simulado)
                                </div>
                            </div>
                            <label style={{ display: "flex", flexDirection: "column", gap: 4, fontSize: 11.5, color: "var(--mw-text-2)" }}>
                                <span>Lote (opções)</span>
                                <input
                                    type="number"
                                    min={1}
                                    step={100}
                                    className="mw-mono"
                                    value={registerDraft.lot}
                                    onChange={(e) => setRegisterDraft((d) => ({ ...d, lot: Math.max(1, Number(e.target.value) || 100) }))}
                                    style={{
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
                            <label style={{ display: "flex", flexDirection: "column", gap: 4, fontSize: 11.5, color: "var(--mw-text-2)" }}>
                                <span>{registerDraft.unit === "CREDIT" ? "Crédito exec. (R$/op)" : "Débito exec. (R$/op)"}</span>
                                <input
                                    type="text"
                                    className="mw-mono"
                                    value={registerDraft.execPriceStr}
                                    onChange={(e) => setRegisterDraft((d) => ({ ...d, execPriceStr: e.target.value }))}
                                    style={{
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
                        </div>

                        <label style={{ display: "flex", flexDirection: "column", gap: 4, fontSize: 11.5, color: "var(--mw-text-2)" }}>
                            <span>Observação (opcional)</span>
                            <input
                                type="text"
                                placeholder="Ex.: executado no book XP via robô / trava manual"
                                value={registerDraft.notes}
                                onChange={(e) => setRegisterDraft((d) => ({ ...d, notes: e.target.value }))}
                                style={{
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

                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap", paddingTop: 4 }}>
                            <span className="mw-mono" style={{ fontSize: 11, color: "var(--mw-text-3)" }}>
                                Book ref. R$ {fmtBrl(registerDraft.net)}/op · Mid R$ {fmtBrl(registerDraft.netMid ?? registerDraft.net)}/op
                            </span>
                            <div style={{ display: "inline-flex", gap: 8 }}>
                                <button type="button" className="mw-btn mw-btn-secondary" onClick={() => setRegisterDraft(null)}>
                                    Cancelar
                                </button>
                                <button
                                    type="button"
                                    className="mw-btn mw-btn-secondary"
                                    style={{ color: "#4cc38a", borderColor: "rgba(76, 195, 138, 0.45)" }}
                                    onClick={handleConfirmRegister}
                                >
                                    Congelar no Diário (PAPER)
                                </button>
                            </div>
                        </div>
                    </div>
                </div>
            )}


            {/* Modal: Grade de Opções B3 */}
            <OptionsChainModal
                open={chainModalOpen}
                onClose={() => setChainModalOpen(false)}
                data={data}
                symbol={data?.symbol || symbol}
                expiry={data?.expiry || expiry}
                loading={loading}
                onSelectExpiry={handleSelectExpiry}
                onSelectSymbol={handleSelectSymbol}
                onSimulateCustom={handleSimulateFromChain}
                onRegisterCustom={handleRegisterFromChain}
                defaultLot={lot}
            />

            {/* Pop-up Modal Fullscreen: Simulador de Montagem & Métricas */}
            <OptionsMontageSimulator
                open={simModalOpen && Boolean(inlineSimSpec?.item)}
                embedded={false}
                onClose={() => setSimModalOpen(false)}
                onOpenChain={() => {
                    setSimModalOpen(false);
                    setChainModalOpen(true);
                }}
                optionsList={simOptionsList}
                selectedItem={inlineSimSpec?.item || null}
                selectedKey={inlineSimSpec?.item?.simKey || ""}
                onSelectKey={(k) => {
                    setSimOverrideCtx(null);
                    setSimSelectionKey(k);
                }}
                spot={inlineSimSpec?.ctx?.spot ?? data?.spot ?? 0}
                bdays={inlineSimSpec?.ctx?.bdays ?? data?.bdays ?? 15}
                atmIv={inlineSimSpec?.ctx?.atmIv ?? data?.atm_iv ?? 30}
                selicRate={inlineSimSpec?.ctx?.selicRate ?? data?.selic_rate ?? 0.1475}
                symbol={inlineSimSpec?.ctx?.symbol || data?.symbol || symbol}
                expiry={inlineSimSpec?.ctx?.expiry || data?.expiry || expiry}
                expiryLabel={fmtDateBr(inlineSimSpec?.ctx?.expiry || data?.expiry || "").slice(0, 5)}
                isOverride={Boolean(inlineSimSpec?.isOverride)}
                defaultLot={inlineSimSpec?.ctx?.defaultLot ?? lot}
                activeMode={activeMode}
                simpleMode={simpleMode}
                onRegisterSimulated={handleRegisterSimulated}
            />
        </div>
    );
}
