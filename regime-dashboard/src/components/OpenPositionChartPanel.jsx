import { useEffect, useMemo, useState } from "react";
import { DualPayoffCanvas, evalStructureMetrics } from "./OptionsMontageSimulator";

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

function getTodayBrtIso() {
    try {
        return new Intl.DateTimeFormat("en-CA", { timeZone: "America/Sao_Paulo" }).format(new Date());
    } catch {
        return new Date().toISOString().slice(0, 10);
    }
}

const _b3HolidayCache = new Map();

function _isoUtcDate(year, month1, day) {
    return new Date(Date.UTC(year, month1 - 1, day)).toISOString().slice(0, 10);
}

function _addDaysUtcIso(year, month1, day, offsetDays) {
    const dt = new Date(Date.UTC(year, month1 - 1, day + offsetDays));
    return dt.toISOString().slice(0, 10);
}

function getB3HolidaysSet(year) {
    const y = Number(year);
    if (_b3HolidayCache.has(y)) return _b3HolidayCache.get(y);
    const a = y % 19;
    const b = Math.floor(y / 100);
    const c = y % 100;
    const d = Math.floor(b / 4);
    const e = b % 4;
    const f = Math.floor((b + 8) / 25);
    const g = Math.floor((b - f + 1) / 3);
    const h = (19 * a + b - d - g + 15) % 30;
    const i = Math.floor(c / 4);
    const k = c % 4;
    const l = (32 + 2 * e + 2 * i - h - k) % 7;
    const m = Math.floor((a + 11 * h + 22 * l) / 451);
    const easterMonth = Math.floor((h + l - 7 * m + 114) / 31);
    const easterDay = ((h + l - 7 * m + 114) % 31) + 1;

    const set = new Set([
        _isoUtcDate(y, 1, 1),   // Confraternização Universal
        _isoUtcDate(y, 4, 21),  // Tiradentes
        _isoUtcDate(y, 5, 1),   // Dia do Trabalho
        _isoUtcDate(y, 9, 7),   // Independência
        _isoUtcDate(y, 10, 12), // Nossa Senhora Aparecida
        _isoUtcDate(y, 11, 2),  // Finados
        _isoUtcDate(y, 11, 15), // Proclamação da República
        _isoUtcDate(y, 12, 24), // Véspera de Natal (sem pregão B3)
        _isoUtcDate(y, 12, 25), // Natal
        _isoUtcDate(y, 12, 31), // Véspera de Ano Novo (sem pregão B3)
        _addDaysUtcIso(y, easterMonth, easterDay, -48), // Carnaval (segunda)
        _addDaysUtcIso(y, easterMonth, easterDay, -47), // Carnaval (terça)
        _addDaysUtcIso(y, easterMonth, easterDay, -2),  // Sexta-Feira Santa
        _addDaysUtcIso(y, easterMonth, easterDay, 60),  // Corpus Christi
    ]);
    if (y >= 2024) {
        set.add(_isoUtcDate(y, 11, 20)); // Consciência Negra
    }
    _b3HolidayCache.set(y, set);
    return set;
}

function countWeekdaysBetween(fromIso, toIso) {
    if (!fromIso || !toIso || toIso <= fromIso) return 0;
    const cur = new Date(`${fromIso}T12:00:00Z`);
    const end = new Date(`${toIso}T12:00:00Z`);
    if (Number.isNaN(cur.getTime()) || Number.isNaN(end.getTime())) return 0;
    let count = 0;
    while (cur < end && count < 400) {
        cur.setUTCDate(cur.getUTCDate() + 1);
        const day = cur.getUTCDay();
        if (day !== 0 && day !== 6) {
            const iso = cur.toISOString().slice(0, 10);
            const hols = getB3HolidaysSet(cur.getUTCFullYear());
            if (!hols.has(iso)) count += 1;
        }
    }
    return count;
}

export default function OpenPositionChartPanel({
    openTrades = [],
    selectedTradeId = "",
    onSelectTradeId,
    liveQuotes = {},
    screenerRows = [],
    currentAnalyzeData = null,
    priceLookup,
    computeConservativeMtm,
    onOpenInSimulator,
    onStartClose,
}) {
    const activeTrade = useMemo(() => {
        if (!openTrades.length) return null;
        return openTrades.find((t) => t.id === selectedTradeId) || openTrades[0];
    }, [openTrades, selectedTradeId]);

    const todayIso = getTodayBrtIso();

    const spotResolution = useMemo(() => {
        if (!activeTrade) return { spotNow: 0, spotSource: "—" };
        const sym = String(activeTrade.symbol || "").toUpperCase();
        const q = liveQuotes[sym];
        const qPx = Number(q?.last || q?.mid || q?.bid || q?.ask || 0);
        if (qPx > 0) {
            return { spotNow: qPx, spotSource: q?.quote_status === "LIVE_BOOK" ? "MT5 Ao vivo" : "Cotação cache" };
        }
        const scRow = (screenerRows || []).find((r) => String(r.symbol || "").toUpperCase() === sym);
        if (scRow && Number(scRow.spot) > 0) {
            return { spotNow: Number(scRow.spot), spotSource: "Screener" };
        }
        if (currentAnalyzeData && String(currentAnalyzeData.symbol || "").toUpperCase() === sym && Number(currentAnalyzeData.spot) > 0) {
            return { spotNow: Number(currentAnalyzeData.spot), spotSource: "Análise" };
        }
        return { spotNow: Number(activeTrade.spotEntry || 1), spotSource: "Entrada" };
    }, [activeTrade, liveQuotes, screenerRows, currentAnalyzeData]);

    const mtm = useMemo(() => {
        if (!activeTrade || !computeConservativeMtm) return null;
        return computeConservativeMtm(activeTrade, liveQuotes, priceLookup, currentAnalyzeData);
    }, [activeTrade, computeConservativeMtm, liveQuotes, priceLookup, currentAnalyzeData]);

    const [targetPrice, setTargetPrice] = useState(0);

    useEffect(() => {
        if (spotResolution.spotNow > 0) {
            setTargetPrice(Number(spotResolution.spotNow.toFixed(2)));
        }
    }, [activeTrade?.id, spotResolution.spotNow]);

    const remBdays = useMemo(() => {
        if (!activeTrade) return 1;
        const d = countWeekdaysBetween(todayIso, activeTrade.expiry);
        return Math.max(1, d || Number(activeTrade.bdays_entry || 1));
    }, [activeTrade, todayIso]);

    const deadlineBdays = useMemo(() => {
        if (!activeTrade?.exitDeadlineDate) return null;
        return countWeekdaysBetween(todayIso, activeTrade.exitDeadlineDate);
    }, [activeTrade, todayIso]);

    const chartModel = useMemo(() => {
        if (!activeTrade) return null;
        const spotNow = Math.max(0.01, spotResolution.spotNow);
        const lot = Math.max(1, Number(activeTrade.lot || 100));
        const unit = String(activeTrade.unit || "DEBIT").toUpperCase();
        const isCredit = unit === "CREDIT";
        const netEntry = Math.max(0.01, Number(activeTrade.netEntry || activeTrade.entry_net_exec || 0.01));
        const atmIv = Number(activeTrade.iv_entry || currentAnalyzeData?.atm_iv || 30);
        const selicRate = Number(currentAnalyzeData?.selic_rate || 0.1475);

        const normLegs = (activeTrade.legs || []).map((leg) => {
            const mtmLeg = (mtm?.mtmLegs || []).find((m) => m.ticker === leg.ticker && m.action === leg.action);
            const curMid = Number(mtmLeg?.mid || mtmLeg?.liq_px || leg.entry_mid || leg.entry_exec_px || leg.price || 0.05);
            return {
                action: leg.action,
                type: leg.type,
                strike: Number(leg.strike || spotNow),
                ticker: leg.ticker,
                price: curMid,
                mid: curMid,
                bid: Number(mtmLeg?.bid ?? leg.entry_bid ?? 0),
                ask: Number(mtmLeg?.ask ?? leg.entry_ask ?? 0),
                iv: atmIv,
            };
        });

        const simItem = {
            simKey: `JRN:${activeTrade.id}`,
            key: activeTrade.setupId || activeTrade.id,
            setupId: activeTrade.setupId || activeTrade.id,
            name: activeTrade.name,
            unit,
            net: netEntry,
            net_mid: Number(activeTrade.entryNetMid || netEntry),
            tpTargetDebit: activeTrade.tpTargetDebit,
            slTargetDebit: activeTrade.slTargetDebit,
            legs: normLegs,
            symbol: activeTrade.symbol,
        };

        const livePnlBrl =
            mtm?.pnlLiqBrl !== null && mtm?.pnlLiqBrl !== undefined
                ? Number(mtm.pnlLiqBrl)
                : mtm?.pnlMidBrl !== null && mtm?.pnlMidBrl !== undefined
                ? Number(mtm.pnlMidBrl)
                : null;

        const metrics = evalStructureMetrics({
            item: simItem,
            spot: spotNow,
            bdays: remBdays,
            atmIv,
            selicRate,
            lot,
            simNetUnit: netEntry,
            targetPrice: targetPrice > 0 ? targetPrice : spotNow,
            simDays: remBdays,
            ivShiftPct: 0,
            anchorPnlBrl: livePnlBrl,
        });

        const tpUnit = activeTrade.tpTargetDebit ? Number(activeTrade.tpTargetDebit) : null;
        const slUnit = activeTrade.slTargetDebit ? Number(activeTrade.slTargetDebit) : null;
        const tpPnlBrl = tpUnit !== null && tpUnit > 0 ? (isCredit ? netEntry - tpUnit : tpUnit - netEntry) * lot : null;
        const slPnlBrl = slUnit !== null && slUnit > 0 ? (isCredit ? netEntry - slUnit : slUnit - netEntry) * lot : null;

        // Telemetria Break-Even (BE)
        const bes = (metrics?.breakevens || []).map((bePx) => {
            const diffBrl = bePx - spotNow;
            const diffPct = (diffBrl / spotNow) * 100;
            return {
                price: bePx,
                diffBrl,
                diffPct,
                absPct: Math.abs(diffPct),
            };
        });

        let inProfitAtExp = false;
        if (metrics?.expAtTarget) {
            inProfitAtExp = metrics.evalAt(spotNow, 0, 0).pnlBrl >= 0;
        }

        // Termômetro unitário SL <- Entrada -> TP
        const curUnit = mtm?.liqUnit ?? mtm?.midUnit ?? null;
        let gaugePct = 50;
        let tpProgressPct = null;
        let floorUnit = slUnit !== null && slUnit > 0 ? slUnit : isCredit ? netEntry * 2 : 0;
        const ceilUnit = tpUnit !== null && tpUnit > 0 ? tpUnit : isCredit ? Math.max(0.01, netEntry * 0.5) : netEntry * 1.5;

        if (!isCredit) {
            const spanU = Math.max(0.01, ceilUnit - floorUnit);
            const refU = curUnit !== null ? curUnit : netEntry;
            gaugePct = Math.max(2, Math.min(98, ((refU - floorUnit) / spanU) * 100));
            if (tpUnit && tpUnit > netEntry && curUnit !== null) {
                tpProgressPct = Math.round(((curUnit - netEntry) / (tpUnit - netEntry)) * 100);
            }
        } else {
            // Para crédito: ganho é preço cair em direção a 0 / tpUnit; perda é subir em direção a slUnit
            const spanU = Math.max(0.01, floorUnit - ceilUnit);
            const refU = curUnit !== null ? curUnit : netEntry;
            gaugePct = Math.max(2, Math.min(98, ((floorUnit - refU) / spanU) * 100));
            if (tpUnit !== null && netEntry > tpUnit && curUnit !== null) {
                tpProgressPct = Math.round(((netEntry - curUnit) / (netEntry - tpUnit)) * 100);
            }
        }

        const entryGaugePct = !isCredit
            ? Math.max(4, Math.min(96, ((netEntry - floorUnit) / Math.max(0.01, ceilUnit - floorUnit)) * 100))
            : Math.max(4, Math.min(96, ((floorUnit - netEntry) / Math.max(0.01, floorUnit - ceilUnit)) * 100));

        return {
            spotNow,
            lot,
            unit,
            isCredit,
            netEntry,
            curUnit,
            livePnlBrl,
            tpUnit,
            slUnit,
            tpPnlBrl,
            slPnlBrl,
            metrics,
            bes,
            inProfitAtExp,
            gaugePct,
            entryGaugePct,
            tpProgressPct,
            floorUnit,
            ceilUnit,
        };
    }, [activeTrade, spotResolution.spotNow, mtm, remBdays, currentAnalyzeData, targetPrice]);

    if (!activeTrade || !chartModel) return null;

    const safeTarget = targetPrice > 0 ? targetPrice : chartModel.spotNow;
    const spotEntry = activeTrade.spotEntry ? Number(activeTrade.spotEntry) : null;
    const spotDeltaPct = spotEntry && spotEntry > 0 ? ((chartModel.spotNow - spotEntry) / spotEntry) * 100 : null;
    const distToTpUnit =
        chartModel.curUnit !== null && chartModel.tpUnit
            ? chartModel.isCredit
                ? chartModel.curUnit - chartModel.tpUnit
                : chartModel.tpUnit - chartModel.curUnit
            : null;
    const cushionToSlUnit =
        chartModel.curUnit !== null && chartModel.slUnit
            ? chartModel.isCredit
                ? chartModel.slUnit - chartModel.curUnit
                : chartModel.curUnit - chartModel.slUnit
            : null;

    return (
        <section
            style={{
                padding: "12px 14px",
                borderRadius: 10,
                background: "var(--mw-chrome)",
                border: "1px solid var(--mw-hairline-strong)",
                borderLeft: "3px solid #38bdf8",
                display: "flex",
                flexDirection: "column",
                gap: 12,
            }}
        >
            {/* Cabeçalho + Seletor de Operação Aberta */}
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
                <div>
                    <div style={{ fontSize: 13.5, fontWeight: 600, color: "var(--mw-text-1)" }}>
                        Raio-X Gráfico da Posição Aberta · {activeTrade.symbol} ({fmtDateBr(activeTrade.expiry).slice(0, 5)} · {remBdays} du)
                    </div>
                    <div style={{ fontSize: 11.5, color: "var(--mw-text-3)" }}>
                        {activeTrade.name} · lote {fmtInt(chartModel.lot)} · {spotResolution.spotSource}: R$ {fmtBrl(chartModel.spotNow)}
                    </div>
                </div>

                <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                    {onOpenInSimulator && (
                        <button
                            type="button"
                            className="mw-btn mw-btn-secondary"
                            style={{ borderColor: "rgba(56, 189, 248, 0.45)", color: "#7dd3fc" }}
                            onClick={() => onOpenInSimulator(activeTrade, chartModel.spotNow, remBdays)}
                        >
                            Simular cenários
                        </button>
                    )}
                    {onStartClose && (
                        <button
                            type="button"
                            className="mw-btn mw-btn-secondary"
                            onClick={() => onStartClose(activeTrade, mtm?.liqUnit ?? mtm?.midUnit ?? chartModel.netEntry)}
                        >
                            Encerrar
                        </button>
                    )}
                </div>
            </div>

            {openTrades.length > 1 && (
                <div className="mw-track" style={{ overflowX: "auto", maxWidth: "100%" }}>
                    {openTrades.map((pt) => {
                        const isSel = pt.id === activeTrade.id;
                        const ptMtm = computeConservativeMtm ? computeConservativeMtm(pt, liveQuotes, priceLookup, currentAnalyzeData) : null;
                        const pVal = ptMtm?.pnlLiqBrl ?? ptMtm?.pnlMidBrl ?? null;
                        return (
                            <button
                                key={pt.id}
                                type="button"
                                className="mw-btn mw-mono"
                                data-active={isSel ? "true" : "false"}
                                onClick={() => onSelectTradeId && onSelectTradeId(pt.id)}
                                style={{ fontSize: 11 }}
                            >
                                {isSel && <span className="mw-dot-accent" />}
                                <span>{pt.symbol}</span>
                                <span style={{ color: "var(--mw-text-3)" }}>({fmtDateBr(pt.expiry).slice(0, 5)})</span>
                                {pVal !== null && (
                                    <span style={{ color: pVal >= 0 ? "#4cc38a" : "#e5484d", fontWeight: 600 }}>
                                        {pVal >= 0 ? "+" : ""}R${fmtInt(pVal)}
                                    </span>
                                )}
                            </button>
                        );
                    })}
                </div>
            )}

            {/* Corpo em 2 Colunas: Gráfico Payoff (esq) | Proximidade SL / BE / TP (dir) */}
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 340px), 1fr))", gap: 12, alignItems: "start" }}>
                {/* Esquerda: Canvas com TP / SL / BE / Spot Entrada / Atual */}
                <div style={{ display: "flex", flexDirection: "column", gap: 8, minWidth: 0 }}>
                    <DualPayoffCanvas
                        metrics={chartModel.metrics}
                        spot={chartModel.spotNow}
                        targetPrice={safeTarget}
                        simDays={remBdays}
                        ivShiftPct={0}
                        onPickTarget={(px) => setTargetPrice(px)}
                        tpPnlBrl={chartModel.tpPnlBrl}
                        slPnlBrl={chartModel.slPnlBrl}
                        spotEntry={spotEntry}
                        livePnlBrl={chartModel.livePnlBrl}
                        showBeLabels={true}
                    />

                    <div className="mw-mono" style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: 8, fontSize: 10.5, color: "var(--mw-text-3)" }}>
                        <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
                            <span style={{ color: "#38bdf8" }}>— Hoje ({remBdays} du)</span>
                            <span style={{ color: "#4cc38a" }}>— Vencimento</span>
                            {chartModel.tpPnlBrl !== null && <span style={{ color: "#4cc38a" }}>--- TP</span>}
                            {chartModel.slPnlBrl !== null && <span style={{ color: "#e5484d" }}>--- SL</span>}
                            {spotEntry && <span style={{ color: "#a3a9b8" }}>¦ Entr. {fmtBrl(spotEntry)}</span>}
                            <span style={{ color: "#d4a259" }}>¦ Alvo {fmtBrl(safeTarget)}</span>
                        </div>
                        <span>Clique/arraste para testar preço</span>
                    </div>

                    {/* Controle rápido Preço Alvo + Leitura Hoje vs Vencimento */}
                    <div
                        style={{
                            padding: "8px 10px",
                            borderRadius: 8,
                            background: "var(--mw-bg)",
                            border: "1px solid var(--mw-hairline)",
                            display: "flex",
                            flexDirection: "column",
                            gap: 6,
                        }}
                    >
                        <div className="mw-mono" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, fontSize: 11 }}>
                            <span style={{ color: "var(--mw-text-2)" }}>
                                Simular {activeTrade.symbol} em <strong style={{ color: "#d4a259" }}>R$ {fmtBrl(safeTarget)}</strong>
                            </span>
                            <div style={{ display: "flex", gap: 10 }}>
                                <span style={{ color: chartModel.metrics.todayAtTarget.pnlBrl >= 0 ? "#4cc38a" : "#e5484d" }}>
                                    Hoje: {chartModel.metrics.todayAtTarget.pnlBrl >= 0 ? "+" : ""}R$ {fmtBrl(chartModel.metrics.todayAtTarget.pnlBrl)}
                                </span>
                                <span style={{ color: chartModel.metrics.expAtTarget.pnlBrl >= 0 ? "#4cc38a" : "#e5484d" }}>
                                    Venc: {chartModel.metrics.expAtTarget.pnlBrl >= 0 ? "+" : ""}R$ {fmtBrl(chartModel.metrics.expAtTarget.pnlBrl)}
                                </span>
                            </div>
                        </div>
                        <input
                            type="range"
                            min={Number(chartModel.metrics.chartXMin.toFixed(2))}
                            max={Number(chartModel.metrics.chartXMax.toFixed(2))}
                            step={0.05}
                            value={Math.min(chartModel.metrics.chartXMax, Math.max(chartModel.metrics.chartXMin, safeTarget))}
                            onChange={(e) => setTargetPrice(Number(e.target.value))}
                        />
                    </div>
                </div>

                {/* Direita: Cards de Proximidade SL / BE / TP / Tempo */}
                <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                    {/* 1. Termômetro SL ↔ Entrada ↔ TP */}
                    <div
                        style={{
                            padding: "10px 12px",
                            borderRadius: 8,
                            background: "var(--mw-bg)",
                            border: "1px solid var(--mw-hairline)",
                            display: "flex",
                            flexDirection: "column",
                            gap: 8,
                        }}
                    >
                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                            <span style={{ fontSize: 12, fontWeight: 600, color: "var(--mw-text-1)" }}>
                                Régua de Execução (SL ↔ Entrada ↔ TP)
                            </span>
                            {chartModel.tpProgressPct !== null && (
                                <span
                                    className="mw-mono"
                                    style={{
                                        fontSize: 11,
                                        fontWeight: 600,
                                        color: chartModel.tpProgressPct >= 0 ? "#4cc38a" : "#e5484d",
                                    }}
                                >
                                    {chartModel.tpProgressPct}% do TP
                                </span>
                            )}
                        </div>

                        {/* Barra visual */}
                        <div style={{ position: "relative", height: 10, borderRadius: 5, background: "linear-gradient(90deg, rgba(229,72,77,0.35) 0%, rgba(163,169,184,0.22) 45%, rgba(76,195,138,0.42) 100%)", border: "1px solid var(--mw-hairline)" }}>
                            {/* Marcador Entrada */}
                            <div
                                title={`Entrada R$ ${fmtBrl(chartModel.netEntry)}`}
                                style={{
                                    position: "absolute",
                                    left: `${chartModel.entryGaugePct}%`,
                                    top: -2,
                                    bottom: -2,
                                    width: 2,
                                    background: "#a3a9b8",
                                    transform: "translateX(-50%)",
                                }}
                            />
                            {/* Marcador Atual */}
                            <div
                                title={`Atual R$ ${fmtBrl(chartModel.curUnit ?? chartModel.netEntry)}`}
                                style={{
                                    position: "absolute",
                                    left: `${chartModel.gaugePct}%`,
                                    top: "50%",
                                    width: 12,
                                    height: 12,
                                    borderRadius: "50%",
                                    background: "#38bdf8",
                                    border: "2px solid #eef0f5",
                                    transform: "translate(-50%, -50%)",
                                }}
                            />
                        </div>

                        <div className="mw-mono" style={{ display: "flex", justifyContent: "space-between", fontSize: 10.5, gap: 6, flexWrap: "wrap" }}>
                            <span style={{ color: "#e5484d" }}>
                                {chartModel.slUnit ? `SL R$ ${fmtBrl(chartModel.slUnit)}` : "Sem SL fixo (0 / tempo)"}
                            </span>
                            <span style={{ color: "var(--mw-text-2)" }}>
                                Entr. R$ {fmtBrl(chartModel.netEntry)} · <strong style={{ color: "#38bdf8" }}>Atual R$ {fmtBrl(chartModel.curUnit ?? chartModel.netEntry)}</strong>
                            </span>
                            <span style={{ color: "#4cc38a" }}>
                                {chartModel.tpUnit ? `TP R$ ${fmtBrl(chartModel.tpUnit)}` : "TP livre"}
                            </span>
                        </div>

                        <div className="mw-mono" style={{ display: "flex", justifyContent: "space-between", gap: 8, flexWrap: "wrap", fontSize: 10.5, color: "var(--mw-text-3)" }}>
                            <span>
                                {distToTpUnit !== null
                                    ? distToTpUnit <= 0
                                        ? "Alvo TP atingido!"
                                        : `Falta p/ TP: R$ ${fmtBrl(distToTpUnit)}/op`
                                    : "—"}
                            </span>
                            <span>
                                {cushionToSlUnit !== null
                                    ? cushionToSlUnit <= 0
                                        ? "No nível de Stop!"
                                        : `Folga p/ SL: R$ ${fmtBrl(cushionToSlUnit)}/op`
                                    : activeTrade.exitRule || "Encerramento no prazo"}
                            </span>
                        </div>
                    </div>

                    {/* 2. Distância até Break-Even (BE) no Vencimento */}
                    <div
                        style={{
                            padding: "10px 12px",
                            borderRadius: 8,
                            background: "var(--mw-bg)",
                            border: "1px solid var(--mw-hairline)",
                            display: "flex",
                            flexDirection: "column",
                            gap: 6,
                        }}
                    >
                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                            <span style={{ fontSize: 12, fontWeight: 600, color: "var(--mw-text-1)" }}>
                                Break-Even (BE no vencimento)
                            </span>
                            <span
                                className="mw-mono"
                                style={{
                                    fontSize: 10.5,
                                    fontWeight: 500,
                                    padding: "1px 6px",
                                    borderRadius: 4,
                                    color: chartModel.inProfitAtExp ? "#4cc38a" : "#d4a259",
                                    background: chartModel.inProfitAtExp ? "#10231b" : "#211d17",
                                    border: `1px solid ${chartModel.inProfitAtExp ? "rgba(76, 195, 138, 0.35)" : "rgba(212, 162, 89, 0.35)"}`,
                                }}
                            >
                                {chartModel.inProfitAtExp ? "Spot na faixa de lucro" : "Abaixo do BE no venc."}
                            </span>
                        </div>

                        {chartModel.bes.length === 0 ? (
                            <div style={{ fontSize: 11, color: "var(--mw-text-3)" }}>Sem ponto de BE no intervalo do gráfico.</div>
                        ) : (
                            <div className="mw-mono" style={{ display: "flex", flexDirection: "column", gap: 4, fontSize: 11 }}>
                                {chartModel.bes.map((be, idx) => (
                                    <div key={idx} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                                        <span style={{ color: "var(--mw-text-2)" }}>
                                            {chartModel.bes.length > 1 ? (idx === 0 ? "BE Inferior" : "BE Superior") : "Ponto BE"}:{" "}
                                            <strong style={{ color: "#eef0f5" }}>R$ {fmtBrl(be.price)}</strong>
                                        </span>
                                        <span style={{ color: be.diffBrl >= 0 ? "#4cc38a" : "#e5484d" }}>
                                            {be.diffBrl >= 0 ? "+" : ""}R$ {fmtBrl(be.diffBrl)} ({be.diffPct >= 0 ? "+" : ""}
                                            {fmtBrl(be.diffPct, 2)}% do spot)
                                        </span>
                                    </div>
                                ))}
                            </div>
                        )}
                    </div>

                    {/* 3 & 4. Resumo Spot / P&L + Prazo Operacional */}
                    <div style={{ display: "grid", gridTemplateColumns: "repeat(2, minmax(0, 1fr))", gap: 8 }}>
                        <div style={{ padding: "9px 10px", borderRadius: 8, background: "var(--mw-bg)", border: "1px solid var(--mw-hairline)" }}>
                            <div style={{ fontSize: 10.5, color: "var(--mw-text-3)" }}>Spot &amp; MTM Atual</div>
                            <div
                                className="mw-mono"
                                style={{
                                    fontSize: 14,
                                    fontWeight: 700,
                                    color: (chartModel.livePnlBrl || 0) >= 0 ? "#4cc38a" : "#e5484d",
                                    marginTop: 2,
                                }}
                            >
                                {chartModel.livePnlBrl !== null
                                    ? `${chartModel.livePnlBrl >= 0 ? "+" : ""}R$ ${fmtBrl(chartModel.livePnlBrl)}`
                                    : "Aguardando"}
                            </div>
                            <div className="mw-mono" style={{ fontSize: 10, color: "var(--mw-text-3)", marginTop: 2 }}>
                                Spot {spotEntry ? `${fmtBrl(spotEntry)} → ` : ""}
                                {fmtBrl(chartModel.spotNow)}
                                {spotDeltaPct !== null ? ` (${spotDeltaPct >= 0 ? "+" : ""}${fmtBrl(spotDeltaPct, 1)}%)` : ""}
                            </div>
                        </div>

                        <div style={{ padding: "9px 10px", borderRadius: 8, background: "var(--mw-bg)", border: "1px solid var(--mw-hairline)" }}>
                            <div style={{ fontSize: 10.5, color: "var(--mw-text-3)" }}>Prazo &amp; Regra</div>
                            <div
                                className="mw-mono"
                                style={{
                                    fontSize: 13.5,
                                    fontWeight: 700,
                                    color: deadlineBdays !== null && deadlineBdays <= 2 ? "#d4a259" : "var(--mw-text-1)",
                                    marginTop: 2,
                                }}
                            >
                                {activeTrade.exitDeadlineDate
                                    ? `${fmtDateBr(activeTrade.exitDeadlineDate).slice(0, 5)} (${deadlineBdays} du)`
                                    : `${fmtDateBr(activeTrade.expiry).slice(0, 5)} (${remBdays} du)`}
                            </div>
                            <div className="mw-mono" style={{ fontSize: 10, color: "var(--mw-text-3)", marginTop: 2 }}>
                                MFE {fmtBrl(activeTrade.mfe_liq_brl, 0)} · MAE {fmtBrl(activeTrade.mae_liq_brl, 0)}
                            </div>
                        </div>
                    </div>
                </div>
            </div>
        </section>
    );
}
