import { useEffect, useMemo, useRef, useState } from "react";

const TRADING_DAYS_YEAR = 252;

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

function fmtPctSigned(val, dec = 1) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
    const num = Number(val);
    return `${num >= 0 ? "+" : ""}${num.toFixed(dec).replace(".", ",")}%`;
}

function normPdf(x) {
    return Math.exp(-0.5 * x * x) / Math.sqrt(2 * Math.PI);
}

function normCdf(x) {
    const a1 = 0.254829592;
    const a2 = -0.284496736;
    const a3 = 1.421413741;
    const a4 = -1.453152027;
    const a5 = 1.061405429;
    const p = 0.3275911;
    const sign = x < 0 ? -1 : 1;
    const ax = Math.abs(x) / Math.SQRT2;
    const t = 1 / (1 + p * ax);
    const y = 1 - (((((a5 * t + a4) * t + a3) * t + a2) * t + a1) * t) * Math.exp(-ax * ax);
    return 0.5 * (1 + sign * y);
}

function normalizeSigma(rawIv, fallbackIv) {
    const pick = Number(rawIv) > 0 ? Number(rawIv) : Number(fallbackIv) > 0 ? Number(fallbackIv) : 30;
    const dec = pick > 2 ? pick / 100 : pick;
    return Math.max(0.05, Math.min(2.5, dec));
}

function bsLegPriceGreeks(S, K, T, r, sigma, type) {
    const isCall = type === "CE";
    if (S <= 0 || K <= 0) {
        return { price: 0, delta: 0, gamma: 0, theta: 0, vega: 0 };
    }
    if (T <= 1e-6) {
        const intr = isCall ? Math.max(0, S - K) : Math.max(0, K - S);
        const d = isCall ? (S > K ? 1 : S === K ? 0.5 : 0) : S < K ? -1 : S === K ? -0.5 : 0;
        return { price: intr, delta: d, gamma: 0, theta: 0, vega: 0 };
    }
    const sqrtT = Math.sqrt(T);
    const d1 = (Math.log(S / K) + (r + 0.5 * sigma * sigma) * T) / (sigma * sqrtT);
    const d2 = d1 - sigma * sqrtT;
    const disc = Math.exp(-r * T);
    const pdf1 = normPdf(d1);

    const price = isCall
        ? S * normCdf(d1) - K * disc * normCdf(d2)
        : K * disc * normCdf(-d2) - S * normCdf(-d1);
    const delta = isCall ? normCdf(d1) : normCdf(d1) - 1;
    const gamma = pdf1 / (S * sigma * sqrtT);
    const thetaAnnual = isCall
        ? (-S * pdf1 * sigma) / (2 * sqrtT) - r * K * disc * normCdf(d2)
        : (-S * pdf1 * sigma) / (2 * sqrtT) + r * K * disc * normCdf(-d2);
    const theta = thetaAnnual / TRADING_DAYS_YEAR;
    const vega = (S * pdf1 * sqrtT) / 100;
    return { price, delta, gamma, theta, vega };
}

export function evalStructureMetrics({ item, spot, bdays, atmIv, selicRate, lot, simNetUnit, targetPrice, simDays, ivShiftPct, anchorPnlBrl = null }) {
    const legs = item?.legs || [];
    const safeSpot = Math.max(0.01, Number(spot) || 1);
    const safeLot = Math.max(1, Number(lot) || 100);
    const safeBdays = Math.max(1, Number(bdays) || 1);
    const isCredit = item?.unit === "CREDIT";
    const isCoveredCall = item?.key === "covered_call" || item?.setupId === "covered_call";
    const netUnit = Math.max(0.01, Number(simNetUnit) || Number(item?.net) || 0.01);
    const baseNetMid = Math.max(0.01, Number(item?.net_mid) || Number(item?.net) || netUnit);
    const r = Math.max(0, Number(selicRate) || 0.1475);

    const strikes = legs.map((l) => Number(l.strike || safeSpot)).filter((v) => v > 0);
    const minK = strikes.length ? Math.min(...strikes, safeSpot) : safeSpot;
    const maxK = strikes.length ? Math.max(...strikes, safeSpot) : safeSpot;
    const span = Math.max(maxK - minK, safeSpot * 0.28);
    const xMin = Math.max(0.01, Math.min(minK, safeSpot) - span * 0.9);
    const xMax = Math.max(maxK, safeSpot) + span * 0.9;

    const cashInitUnit = isCredit ? netUnit : -netUnit;
    const initialPosBrl = cashInitUnit * safeLot;

    const expPayoffUnit = (px) => {
        let val = isCoveredCall ? px - safeSpot : 0;
        for (const leg of legs) {
            const k = Number(leg.strike || 0);
            const intr = leg.type === "CE" ? Math.max(0, px - k) : Math.max(0, k - px);
            val += leg.action === "BUY" ? intr : -intr;
        }
        return val + cashInitUnit;
    };

    const gridPts = [];
    const steps = 360;
    for (let i = 0; i <= steps; i++) {
        const px = xMin + ((xMax - xMin) * i) / steps;
        gridPts.push({ x: px, y: expPayoffUnit(px) });
    }

    const breakevens = [];
    for (let i = 0; i < gridPts.length - 1; i++) {
        const a = gridPts[i];
        const b = gridPts[i + 1];
        if ((a.y <= 0 && b.y >= 0) || (a.y >= 0 && b.y <= 0)) {
            const dy = b.y - a.y;
            if (Math.abs(dy) > 1e-9) {
                const bx = a.x + ((0 - a.y) * (b.x - a.x)) / dy;
                if (!breakevens.length || Math.abs(breakevens[breakevens.length - 1] - bx) > 0.02) {
                    breakevens.push(Number(bx.toFixed(2)));
                }
            }
        }
    }

    const netCallUnits = legs.reduce((acc, l) => (l.type === "CE" ? acc + (l.action === "BUY" ? 1 : -1) : acc), 0);
    const upsideSlope = (isCoveredCall ? 1 : 0) + netCallUnits;
    const unlimitedProfit = upsideSlope > 0;
    const unlimitedLoss = upsideSlope < 0;

    let maxY = -Infinity;
    let minY = Infinity;
    for (const p of gridPts) {
        if (p.y > maxY) maxY = p.y;
        if (p.y < minY) minY = p.y;
    }

    const zeroDownsideY = expPayoffUnit(0.01);
    if (zeroDownsideY > maxY) maxY = zeroDownsideY;
    if (zeroDownsideY < minY) minY = zeroDownsideY;

    const maxProfitUnit = unlimitedProfit ? null : Math.max(0, Number(maxY.toFixed(4)));
    const maxLossUnit = unlimitedLoss ? null : Math.max(0, Number(Math.max(0, -minY).toFixed(4)));

    const maxProfitBrl = maxProfitUnit !== null ? maxProfitUnit * safeLot : null;
    const maxLossBrl = maxLossUnit !== null ? maxLossUnit * safeLot : null;
    const maxProfitPct =
        maxProfitBrl !== null && maxLossBrl !== null && maxLossBrl > 0.01
            ? (maxProfitBrl / maxLossBrl) * 100
            : null;

    let symmetry = null;
    let symmetryLabel = "Estrutura mista";
    let rrText = "—";
    if (unlimitedProfit && maxLossUnit !== null && maxLossUnit > 0) {
        symmetryLabel = "Assimétrico positivo (ganho ilimitado)";
        rrText = "1 : ∞";
    } else if (unlimitedLoss) {
        symmetryLabel = "Risco ilimitado na alta";
        rrText = "∞ : 1";
    } else if (maxProfitUnit !== null && maxLossUnit !== null && maxLossUnit > 0.001) {
        symmetry = maxProfitUnit / maxLossUnit;
        if (symmetry >= 1.15) {
            symmetryLabel = "Risco assimétrico positivo";
        } else if (symmetry >= 0.85) {
            symmetryLabel = "Risco equilibrado (~1:1)";
        } else {
            symmetryLabel = "Risco assimétrico negativo";
        }
        if (symmetry >= 1) {
            rrText = `1 : ${symmetry.toFixed(1).replace(".", ",")}`;
        } else if (symmetry > 0.01) {
            rrText = `${(1 / symmetry).toFixed(1).replace(".", ",")} : 1`;
        }
    }

    const symLabel = item?.symbol || "o ativo";
    let breakevenSentence = "Sem ponto de equilíbrio no intervalo";
    if (breakevens.length === 1) {
        const be = breakevens[0];
        const testHigh = expPayoffUnit(be + Math.max(0.2, safeSpot * 0.03));
        const testLow = expPayoffUnit(Math.max(0.01, be - Math.max(0.2, safeSpot * 0.03)));
        if (testHigh > testLow) {
            breakevenSentence = `Lucra se ${symLabel} acima de R$ ${fmtBrl(be)}`;
        } else {
            breakevenSentence = `Lucra se ${symLabel} abaixo de R$ ${fmtBrl(be)}`;
        }
    } else if (breakevens.length === 2) {
        const [b1, b2] = breakevens;
        const midPt = (b1 + b2) / 2;
        if (expPayoffUnit(midPt) >= 0) {
            breakevenSentence = `Lucra entre R$ ${fmtBrl(b1)} e R$ ${fmtBrl(b2)}`;
        } else {
            breakevenSentence = `Lucra abaixo de R$ ${fmtBrl(b1)} ou acima de R$ ${fmtBrl(b2)}`;
        }
    }

    const notionalLegsBrl = legs.reduce((acc, l) => acc + Math.max(0.01, Number(l.price || l.mid || 0)) * safeLot, 0);
    const b3CostsBrl = Math.max(0.1, Number((notionalLegsBrl * 0.0007).toFixed(2)));

    // Calibração Black-Scholes T+0 ancorada no MTM real ao vivo (se informado) ou no Mid justo
    const hasLiveAnchor = anchorPnlBrl !== null && anchorPnlBrl !== undefined && Number.isFinite(Number(anchorPnlBrl)) && Number(simDays) > 0;
    const TAnchor = (hasLiveAnchor ? Math.max(Number(simDays), 0.25) : safeBdays) / TRADING_DAYS_YEAR;
    let bsAnchorAtSpot = 0;
    for (const leg of legs) {
        const sig0 = normalizeSigma(leg.iv, atmIv);
        const bs0 = bsLegPriceGreeks(safeSpot, Number(leg.strike || safeSpot), TAnchor, r, sig0, leg.type);
        bsAnchorAtSpot += (leg.action === "BUY" ? 1 : -1) * bs0.price;
    }
    let anchorDiff;
    if (hasLiveAnchor) {
        const targetUnitPnl = Number(anchorPnlBrl) / safeLot;
        const unitShift = targetUnitPnl - cashInitUnit - bsAnchorAtSpot;
        anchorDiff = unitShift * (safeBdays / Math.max(Number(simDays), 0.25));
    } else {
        const marketFairAnchor = isCredit ? -baseNetMid : baseNetMid;
        anchorDiff = marketFairAnchor - bsAnchorAtSpot;
    }

    const evalAt = (px, daysLeft, shiftPct) => {
        const d = Math.max(0, Number(daysLeft) || 0);
        if (d === 0) {
            const unitPnl = expPayoffUnit(px);
            let delta = isCoveredCall ? 1 : 0;
            for (const leg of legs) {
                const k = Number(leg.strike || 0);
                const sign = leg.action === "BUY" ? 1 : -1;
                const intrD = leg.type === "CE" ? (px > k ? 1 : 0) : px < k ? -1 : 0;
                delta += sign * intrD;
            }
            return {
                pnlBrl: unitPnl * safeLot,
                delta: delta * safeLot,
                theta: 0,
                gamma: 0,
                vega: 0,
            };
        }
        const T = Math.max(d, 0.25) / TRADING_DAYS_YEAR;
        let modelVal = isCoveredCall ? px - safeSpot : 0;
        let delta = isCoveredCall ? 1 : 0;
        let gamma = 0;
        let theta = 0;
        let vega = 0;
        for (const leg of legs) {
            const sig = Math.max(0.05, normalizeSigma(leg.iv, atmIv) + (Number(shiftPct) || 0) / 100);
            const g = bsLegPriceGreeks(px, Number(leg.strike || safeSpot), T, r, sig, leg.type);
            const sign = leg.action === "BUY" ? 1 : -1;
            modelVal += sign * g.price;
            delta += sign * g.delta;
            gamma += sign * g.gamma;
            theta += sign * g.theta;
            vega += sign * g.vega;
        }
        const bias = anchorDiff * (d / safeBdays);
        const unitPnl = modelVal + bias + cashInitUnit;
        return {
            pnlBrl: unitPnl * safeLot,
            delta: delta * safeLot,
            theta: theta * safeLot,
            gamma: gamma * safeLot,
            vega: vega * safeLot,
        };
    };

    const safeTarget = Math.max(0.01, Number(targetPrice) || safeSpot);
    const todayAtTarget = evalAt(safeTarget, simDays, ivShiftPct);
    const expAtTarget = evalAt(safeTarget, 0, 0);

    const chartXMin = Math.max(0.01, Math.min(minK, safeSpot, safeTarget) - span * 0.65);
    const chartXMax = Math.max(maxK, safeSpot, safeTarget) + span * 0.65;

    return {
        isCredit,
        isCoveredCall,
        netUnit,
        baseNetMid,
        initialPosBrl,
        maxProfitUnit,
        maxProfitBrl,
        maxProfitPct,
        maxLossUnit,
        maxLossBrl,
        unlimitedProfit,
        unlimitedLoss,
        symmetry,
        symmetryLabel,
        rrText,
        breakevens,
        breakevenSentence,
        b3CostsBrl,
        todayAtTarget,
        expAtTarget,
        evalAt,
        chartXMin,
        chartXMax,
    };
}

export function DualPayoffCanvas({
    metrics,
    spot,
    targetPrice,
    simDays,
    ivShiftPct,
    onPickTarget,
    tpPnlBrl = null,
    slPnlBrl = null,
    spotEntry = null,
    livePnlBrl = null,
    showBeLabels = true,
}) {
    const canvasRef = useRef(null);
    const draggingRef = useRef(false);

    useEffect(() => {
        const canvas = canvasRef.current;
        if (!canvas || !metrics) return;
        const draw = () => {
        const dpr = window.devicePixelRatio || 1;
        const rect = canvas.getBoundingClientRect();
        const width = Math.max(320, rect.width || 540);
        const height = 204;
        canvas.width = width * dpr;
        canvas.height = height * dpr;
        const ctx = canvas.getContext("2d");
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx.clearRect(0, 0, width, height);

        const xMin = metrics.chartXMin;
        const xMax = metrics.chartXMax;
        const steps = 96;
        const expPts = [];
        const todayPts = [];
        for (let i = 0; i <= steps; i++) {
            const px = xMin + ((xMax - xMin) * i) / steps;
            expPts.push({ x: px, y: metrics.evalAt(px, 0, 0).pnlBrl });
            todayPts.push({ x: px, y: metrics.evalAt(px, simDays, ivShiftPct).pnlBrl });
        }

        const hasTp = tpPnlBrl !== null && tpPnlBrl !== undefined && Number.isFinite(Number(tpPnlBrl));
        const hasSl = slPnlBrl !== null && slPnlBrl !== undefined && Number.isFinite(Number(slPnlBrl));
        const hasLive = livePnlBrl !== null && livePnlBrl !== undefined && Number.isFinite(Number(livePnlBrl));
        const allY = [...expPts.map((p) => p.y), ...todayPts.map((p) => p.y), 0];
        if (hasTp) allY.push(Number(tpPnlBrl));
        if (hasSl) allY.push(Number(slPnlBrl));
        if (hasLive) allY.push(Number(livePnlBrl));
        const yMinRaw = Math.min(...allY);
        const yMaxRaw = Math.max(...allY);
        const ySpan = Math.max(yMaxRaw - yMinRaw, 10);
        const yMin = yMinRaw - ySpan * 0.14;
        const yMax = yMaxRaw + ySpan * 0.14;

        const padL = 56;
        const padR = 26;
        const padT = 16;
        const padB = 26;
        const toX = (v) => padL + ((v - xMin) / (xMax - xMin)) * (width - padL - padR);
        const toY = (v) => height - padB - ((v - yMin) / (yMax - yMin)) * (height - padT - padB);
        const y0 = toY(0);

        // Grid discreto
        ctx.strokeStyle = "rgba(238, 240, 245, 0.06)";
        ctx.lineWidth = 1;
        for (let g = 0; g <= 4; g++) {
            const gy = padT + ((height - padT - padB) * g) / 4;
            ctx.beginPath();
            ctx.moveTo(padL, gy);
            ctx.lineTo(width - padR, gy);
            ctx.stroke();

            const yVal = yMax - ((yMax - yMin) * g) / 4;
            ctx.fillStyle = "#7e879c";
            ctx.font = '400 10px "IBM Plex Mono", monospace';
            ctx.textAlign = "right";
            const lbl = Math.abs(yVal) >= 1000 ? `${(yVal / 1000).toFixed(1)}k` : `${Math.round(yVal)}`;
            ctx.fillText(lbl, padL - 6, gy + 3);
        }

        // Eixo X ticks
        ctx.textAlign = "center";
        for (let g = 0; g <= 4; g++) {
            const pxVal = xMin + ((xMax - xMin) * g) / 4;
            const gx = toX(pxVal);
            ctx.fillStyle = "#7e879c";
            ctx.font = '400 10px "IBM Plex Mono", monospace';
            ctx.fillText(pxVal.toFixed(2), gx, height - 8);
        }

        // Linha zero
        ctx.strokeStyle = "rgba(238, 240, 245, 0.22)";
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(padL, y0);
        ctx.lineTo(width - padR, y0);
        ctx.stroke();

        // Curva Vencimento (0 du) com preenchimento fosco
        for (let i = 0; i < expPts.length - 1; i++) {
            const p1 = expPts[i];
            const p2 = expPts[i + 1];
            const x1 = toX(p1.x);
            const y1 = toY(p1.y);
            const x2 = toX(p2.x);
            const y2 = toY(p2.y);
            const isPos = (p1.y + p2.y) * 0.5 >= 0;

            ctx.fillStyle = isPos ? "rgba(76, 195, 138, 0.14)" : "rgba(229, 72, 77, 0.14)";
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

        // Curva Hoje / T+0 em azul
        if (simDays > 0) {
            ctx.strokeStyle = "#38bdf8";
            ctx.lineWidth = 2;
            ctx.beginPath();
            todayPts.forEach((p, idx) => {
                const cx = toX(p.x);
                const cy = toY(p.y);
                if (idx === 0) ctx.moveTo(cx, cy);
                else ctx.lineTo(cx, cy);
            });
            ctx.stroke();
        }

        // Spot vertical
        const sx = toX(spot);
        if (sx >= padL && sx <= width - padR) {
            ctx.save();
            ctx.setLineDash([3, 3]);
            ctx.strokeStyle = "rgba(125, 211, 252, 0.5)";
            ctx.beginPath();
            ctx.moveTo(sx, padT);
            ctx.lineTo(sx, height - padB);
            ctx.stroke();
            ctx.restore();
            ctx.fillStyle = "#7dd3fc";
            ctx.textAlign = "left";
            ctx.font = '500 10px "IBM Plex Mono", monospace';
            ctx.fillText(`Spot ${Number(spot).toFixed(2)}`, Math.min(sx + 4, width - 92), padT + 10);
        }

        // Preço Alvo vertical + marcadores
        const tx = toX(targetPrice);
        if (tx >= padL && tx <= width - padR) {
            ctx.save();
            ctx.setLineDash([4, 3]);
            ctx.strokeStyle = "rgba(212, 162, 89, 0.85)";
            ctx.beginPath();
            ctx.moveTo(tx, padT);
            ctx.lineTo(tx, height - padB);
            ctx.stroke();
            ctx.restore();

            const tyExp = toY(metrics.expAtTarget.pnlBrl);
            const tyToday = toY(metrics.todayAtTarget.pnlBrl);
            ctx.fillStyle = "#eef0f5";
            ctx.beginPath();
            ctx.arc(tx, tyExp, 3.2, 0, Math.PI * 2);
            ctx.fill();
            if (simDays > 0) {
                ctx.fillStyle = "#38bdf8";
                ctx.beginPath();
                ctx.arc(tx, tyToday, 3.6, 0, Math.PI * 2);
                ctx.fill();
            }
        }

        // Linhas horizontais TP / SL
        if (hasTp) {
            const tpVal = Number(tpPnlBrl);
            const yTp = toY(tpVal);
            if (yTp >= padT && yTp <= height - padB) {
                ctx.save();
                ctx.setLineDash([5, 4]);
                ctx.strokeStyle = "rgba(76, 195, 138, 0.78)";
                ctx.lineWidth = 1.25;
                ctx.beginPath();
                ctx.moveTo(padL, yTp);
                ctx.lineTo(width - padR, yTp);
                ctx.stroke();
                ctx.restore();

                const tpLbl = `TP ${tpVal >= 0 ? "+" : ""}R$ ${Math.round(tpVal)}`;
                ctx.font = '600 9.5px "IBM Plex Mono", monospace';
                const tw = ctx.measureText(tpLbl).width + 8;
                const rx = width - padR - tw - 2;
                const ry = Math.max(padT + 2, yTp - 13);
                ctx.fillStyle = "rgba(16, 35, 27, 0.92)";
                ctx.fillRect(rx, ry, tw, 13);
                ctx.fillStyle = "#4cc38a";
                ctx.textAlign = "left";
                ctx.fillText(tpLbl, rx + 4, ry + 9.5);
            }
        }
        if (hasSl) {
            const slVal = Number(slPnlBrl);
            const ySl = toY(slVal);
            if (ySl >= padT && ySl <= height - padB) {
                ctx.save();
                ctx.setLineDash([5, 4]);
                ctx.strokeStyle = "rgba(229, 72, 77, 0.8)";
                ctx.lineWidth = 1.25;
                ctx.beginPath();
                ctx.moveTo(padL, ySl);
                ctx.lineTo(width - padR, ySl);
                ctx.stroke();
                ctx.restore();

                const slLbl = `SL ${slVal >= 0 ? "+" : "-"}R$ ${Math.abs(Math.round(slVal))}`;
                ctx.font = '600 9.5px "IBM Plex Mono", monospace';
                const sw = ctx.measureText(slLbl).width + 8;
                const rx = width - padR - sw - 2;
                const ry = Math.min(height - padB - 14, ySl + 2);
                ctx.fillStyle = "rgba(38, 19, 22, 0.92)";
                ctx.fillRect(rx, ry, sw, 13);
                ctx.fillStyle = "#e5484d";
                ctx.textAlign = "left";
                ctx.fillText(slLbl, rx + 4, ry + 9.5);
            }
        }

        // Spot Entrada (referência discreta quando difere do spot atual)
        if (spotEntry && Number(spotEntry) > 0 && Math.abs(Number(spotEntry) - Number(spot)) / Math.max(1, Number(spot)) > 0.002) {
            const ex = toX(Number(spotEntry));
            if (ex >= padL && ex <= width - padR) {
                ctx.save();
                ctx.setLineDash([2, 3]);
                ctx.strokeStyle = "rgba(163, 169, 184, 0.5)";
                ctx.lineWidth = 1;
                ctx.beginPath();
                ctx.moveTo(ex, padT);
                ctx.lineTo(ex, height - padB);
                ctx.stroke();
                ctx.restore();
                ctx.fillStyle = "#a3a9b8";
                ctx.textAlign = "left";
                ctx.font = '500 9.5px "IBM Plex Mono", monospace';
                ctx.fillText(`Entr. ${Number(spotEntry).toFixed(2)}`, Math.min(ex + 3, width - 82), height - padB - 4);
            }
        }

        // Break-evens
        let lastBeLabelX = -Infinity;
        (metrics.breakevens || []).forEach((be) => {
            if (be >= xMin && be <= xMax) {
                const bx = toX(be);
                ctx.fillStyle = "#eef0f5";
                ctx.beginPath();
                ctx.arc(bx, y0, 3.8, 0, Math.PI * 2);
                ctx.fill();
                if (showBeLabels && bx - lastBeLabelX >= 56) {
                    const beLbl = `BE ${Number(be).toFixed(2)}`;
                    ctx.font = '500 9.5px "IBM Plex Mono", monospace';
                    ctx.fillStyle = "#eef0f5";
                    ctx.textAlign = "center";
                    const lblY = y0 > padT + 22 ? y0 - 7 : y0 + 14;
                    ctx.fillText(beLbl, Math.max(padL + 26, Math.min(width - padR - 26, bx)), lblY);
                    lastBeLabelX = bx;
                }
            }
        });

        // Marcador MTM atual no spot atual
        if (hasLive && spot >= xMin && spot <= xMax) {
            const lx = toX(spot);
            const ly = toY(Number(livePnlBrl));
            ctx.fillStyle = "#eef0f5";
            ctx.beginPath();
            ctx.arc(lx, ly, 5.2, 0, Math.PI * 2);
            ctx.fill();
            ctx.fillStyle = Number(livePnlBrl) >= 0 ? "#4cc38a" : "#38bdf8";
            ctx.beginPath();
            ctx.arc(lx, ly, 3.4, 0, Math.PI * 2);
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
    }, [metrics, spot, targetPrice, simDays, ivShiftPct, tpPnlBrl, slPnlBrl, spotEntry, livePnlBrl, showBeLabels]);

    const handlePointer = (e) => {
        const canvas = canvasRef.current;
        if (!canvas || !metrics || !onPickTarget) return;
        const rect = canvas.getBoundingClientRect();
        const padL = 56;
        const padR = 26;
        const relX = e.clientX - rect.left;
        const frac = Math.max(0, Math.min(1, (relX - padL) / Math.max(1, rect.width - padL - padR)));
        const px = metrics.chartXMin + frac * (metrics.chartXMax - metrics.chartXMin);
        onPickTarget(Number(px.toFixed(2)));
    };

    return (
        <canvas
            ref={canvasRef}
            onMouseDown={(e) => {
                draggingRef.current = true;
                handlePointer(e);
            }}
            onMouseMove={(e) => {
                if (draggingRef.current) handlePointer(e);
            }}
            onMouseUp={() => {
                draggingRef.current = false;
            }}
            onMouseLeave={() => {
                draggingRef.current = false;
            }}
            title="Clique ou arraste no gráfico para testar o Preço Alvo"
            style={{
                width: "100%",
                height: 204,
                display: "block",
                borderRadius: 8,
                border: "1px solid var(--mw-hairline)",
                background: "var(--mw-chrome)",
                cursor: "crosshair",
            }}
        />
    );
}

export default function OptionsMontageSimulator({
    open = false,
    embedded = false,
    onClose,
    onExpandModal,
    onOpenChain,
    optionsList = [],
    selectedItem = null,
    selectedKey = "",
    onSelectKey,
    spot = 0,
    bdays = 15,
    atmIv = 30,
    selicRate = 0.1475,
    symbol = "PETR4",
    expiry = "",
    expiryLabel = "",
    isOverride = false,
    defaultLot = 100,
    activeMode = "PAPER",
    simpleMode = true,
    onRegisterSimulated,
}) {
    const [simLot, setSimLot] = useState(defaultLot || 100);
    const [simNetUnit, setSimNetUnit] = useState(0);
    const [targetPrice, setTargetPrice] = useState(0);
    const [simDays, setSimDays] = useState(bdays || 1);
    const [ivShiftPct, setIvShiftPct] = useState(0);
    const [editLegsMode, setEditLegsMode] = useState(false);
    const [legPrices, setLegPrices] = useState([]);

    const legsSig = (selectedItem?.legs || []).map((l) => `${l.action}:${l.ticker}:${l.strike}:${l.price}`).join("|");
    const itemSig = `${embedded ? "E" : "M"}|${open ? 1 : 0}|${symbol}|${expiry}|${selectedItem?.simKey || ""}|${legsSig}`;

    useEffect(() => {
        if ((!open && !embedded) || !selectedItem) return;
        const baseNet = Math.max(0.01, Number(selectedItem.net) || 0.01);
        setSimLot(defaultLot || 100);
        setSimNetUnit(Number(baseNet.toFixed(2)));
        setTargetPrice(Number((Number(spot) || 1).toFixed(2)));
        setSimDays(Math.max(0, Number(bdays) || 0));
        setIvShiftPct(0);
        setEditLegsMode(false);
        setLegPrices((selectedItem.legs || []).map((l) => Number(Number(l.price || l.mid || 0).toFixed(2))));
    }, [itemSig]);

    useEffect(() => {
        if (!open || embedded) return undefined;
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
    }, [open, embedded, onClose]);

    useEffect(() => {
        if (defaultLot && defaultLot > 0) setSimLot(defaultLot);
    }, [defaultLot]);

    const itemWithSymbol = useMemo(() => {
        if (!selectedItem) return null;
        return { ...selectedItem, symbol };
    }, [selectedItem, symbol]);

    const refPrices = useMemo(() => {
        if (!selectedItem) {
            return { apregoar: 0.1, idealMid: 0.1, book: 0.1, spreadUnit: 0, minSlider: 0.02, maxSlider: 1, isTwoLegVertical: false, width: 0 };
        }
        const legs = selectedItem.legs || [];
        const isCredit = selectedItem.unit === "CREDIT";
        const book = Math.max(0.01, Number(selectedItem.net) || 0.01);
        const idealMid = Math.max(0.01, Number(selectedItem.net_mid) || book);
        const computedSpread = legs.reduce((acc, l) => {
            const b = Number(l.bid || 0);
            const a = Number(l.ask || 0);
            return acc + (b > 0 && a >= b ? a - b : 0);
        }, 0);
        const spreadUnit = Math.max(Number(selectedItem.spread_cost_unit) || 0, computedSpread, Math.abs(book - idealMid));
        const edgeStep = Math.max(0.02, spreadUnit > 0 ? spreadUnit * 0.35 : idealMid * 0.1);
        const apregoar = isCredit
            ? Number((idealMid + edgeStep).toFixed(2))
            : Number(Math.max(0.02, idealMid - edgeStep).toFixed(2));

        const sameTypeTwoLegs = legs.length === 2 && legs[0]?.type === legs[1]?.type;
        const width = sameTypeTwoLegs ? Math.abs(Number(legs[0].strike) - Number(legs[1].strike)) : 0;
        const isTwoLegVertical = sameTypeTwoLegs && width > 0.05;

        const minSlider = Math.max(0.02, Number((Math.min(apregoar, idealMid, book) * 0.45).toFixed(2)));
        let maxSlider = Number((Math.max(apregoar, idealMid, book) * 1.65).toFixed(2));
        if (isTwoLegVertical) {
            maxSlider = Math.min(maxSlider, Number(Math.max(minSlider + 0.04, width - 0.02).toFixed(2)));
        }

        return { apregoar, idealMid, book, spreadUnit, minSlider, maxSlider, isTwoLegVertical, width };
    }, [selectedItem]);

    const metrics = useMemo(() => {
        if (!itemWithSymbol) return null;
        return evalStructureMetrics({
            item: itemWithSymbol,
            spot,
            bdays,
            atmIv,
            selicRate,
            lot: simLot,
            simNetUnit,
            targetPrice,
            simDays,
            ivShiftPct,
        });
    }, [itemWithSymbol, spot, bdays, atmIv, selicRate, simLot, simNetUnit, targetPrice, simDays, ivShiftPct]);

    const scenarios = useMemo(() => {
        if (!itemWithSymbol) return [];
        const isCredit = itemWithSymbol.unit === "CREDIT";
        const book = refPrices.book;
        const mid = refPrices.idealMid;
        const clampUnit = (v) => {
            const cLo = Math.max(0.02, v);
            return refPrices.isTwoLegVertical && refPrices.width > 0.05
                ? Number(Math.min(cLo, refPrices.width - 0.02).toFixed(2))
                : Number(cLo.toFixed(2));
        };
        const list = isCredit
            ? [
                  { id: "apregoando_20", label: "Apregoando (+20%)", px: clampUnit(mid * 1.2) },
                  { id: "desconto_10", label: "Melhor (+10%)", px: clampUnit(mid * 1.1) },
                  { id: "ideal_mid", label: "Ideal · Mid", px: clampUnit(mid) },
                  { id: "mercado_book", label: "A Mercado (Book)", px: clampUnit(book) },
                  { id: "caro_15", label: "Pior (-15%)", px: clampUnit(book * 0.85) },
              ]
            : [
                  { id: "apregoando_20", label: "Apregoando (-20%)", px: clampUnit(mid * 0.8) },
                  { id: "desconto_10", label: "Desconto (-10%)", px: clampUnit(mid * 0.9) },
                  { id: "ideal_mid", label: "Ideal · Mid", px: clampUnit(mid) },
                  { id: "mercado_book", label: "A Mercado (Book)", px: clampUnit(book) },
                  { id: "caro_15", label: "Caro (+15%)", px: clampUnit(book * 1.15) },
              ];

        return list.map((sc) => {
            const ev = evalStructureMetrics({
                item: itemWithSymbol,
                spot,
                bdays,
                atmIv,
                selicRate,
                lot: simLot,
                simNetUnit: sc.px,
                targetPrice,
                simDays,
                ivShiftPct,
            });
            const diffVsBookBrl = isCredit ? (sc.px - book) * simLot : (book - sc.px) * simLot;
            return { ...sc, ev, diffVsBookBrl };
        });
    }, [itemWithSymbol, refPrices, spot, bdays, atmIv, selicRate, simLot, targetPrice, simDays, ivShiftPct]);

    const simTargets = useMemo(() => {
        if (!selectedItem) return { tpPnlBrl: null, slPnlBrl: null };
        const isCr = selectedItem.unit === "CREDIT";
        const tpU = selectedItem.tpTargetDebit ? Number(selectedItem.tpTargetDebit) : null;
        const slU = selectedItem.slTargetDebit ? Number(selectedItem.slTargetDebit) : null;
        const tpPnlBrl = tpU !== null && tpU > 0 ? (isCr ? simNetUnit - tpU : tpU - simNetUnit) * simLot : null;
        const slPnlBrl = slU !== null && slU > 0 ? (isCr ? simNetUnit - slU : slU - simNetUnit) * simLot : null;
        return { tpPnlBrl, slPnlBrl };
    }, [selectedItem, simNetUnit, simLot]);

    if (!open && !embedded) return null;

    if (embedded && (!selectedItem || !metrics)) {
        return (
            <section
                className="mw-card"
                style={{
                    padding: 20,
                    display: "flex",
                    flexDirection: "column",
                    alignItems: "flex-start",
                    justifyContent: "center",
                    gap: 10,
                    minHeight: 340,
                }}
            >
                <div style={{ fontSize: 14, fontWeight: 600, color: "var(--mw-text-1)" }}>
                    Simulador &amp; Payoff ({symbol || "B3"})
                </div>
                <div style={{ fontSize: 12, color: "var(--mw-text-3)" }}>
                    Selecione uma oportunidade ou estratégia ao lado, ou abra a Grade de Opções para montar pernas customizadas.
                </div>
                {onOpenChain && (
                    <button
                        type="button"
                        className="mw-btn mw-btn-secondary"
                        style={{ borderColor: "rgba(56, 189, 248, 0.45)", color: "#7dd3fc" }}
                        onClick={onOpenChain}
                    >
                        Abrir Grade de Opções
                    </button>
                )}
            </section>
        );
    }

    if (!selectedItem || !metrics) return null;

    const isCredit = selectedItem.unit === "CREDIT";
    const diffBookUnit = isCredit ? simNetUnit - refPrices.book : refPrices.book - simNetUnit;
    const diffBookBrl = diffBookUnit * simLot;
    const diffBookPct = refPrices.book > 0 ? (diffBookUnit / refPrices.book) * 100 : 0;

    const spreadOverMidPct = isCredit
        ? refPrices.idealMid > 0
            ? ((refPrices.idealMid - refPrices.book) / refPrices.idealMid) * 100
            : 0
        : refPrices.idealMid > 0
        ? ((refPrices.book - refPrices.idealMid) / refPrices.idealMid) * 100
        : 0;
    const spreadPenaltyBrl = Math.max(0, (isCredit ? refPrices.idealMid - refPrices.book : refPrices.book - refPrices.idealMid) * simLot);

    const handleReset = () => {
        setSimNetUnit(refPrices.book);
        setTargetPrice(Number((Number(spot) || 1).toFixed(2)));
        setSimDays(Math.max(0, Number(bdays) || 0));
        setIvShiftPct(0);
        setLegPrices((selectedItem.legs || []).map((l) => Number(Number(l.price || l.mid || 0).toFixed(2))));
    };

    const handleLegPriceChange = (idx, rawVal) => {
        const val = Math.max(0, Number(String(rawVal).replace(",", ".")) || 0);
        const next = [...legPrices];
        next[idx] = val;
        setLegPrices(next);
        const signedSum = (selectedItem.legs || []).reduce(
            (acc, leg, i) => acc + (Number(next[i] ?? leg.price ?? 0) * (leg.action === "BUY" ? 1 : -1)),
            0
        );
        const newNet = Math.max(0.02, Math.abs(signedSum));
        setSimNetUnit(Number(newNet.toFixed(2)));
    };

    const targetMin = Number(metrics.chartXMin.toFixed(2));
    const targetMax = Number(metrics.chartXMax.toFixed(2));

    const innerPanel = (
        <div
            style={
                embedded
                    ? {
                          display: "flex",
                          flexDirection: "column",
                          background: "var(--mw-card)",
                          border: "1px solid var(--mw-hairline)",
                          borderRadius: 10,
                          overflow: "hidden",
                      }
                    : {
                          width: "min(1120px, 96vw)",
                          maxHeight: "92vh",
                          display: "flex",
                          flexDirection: "column",
                          background: "var(--mw-bg)",
                          border: "1px solid var(--mw-hairline)",
                          borderRadius: 10,
                          overflow: "hidden",
                      }
            }
        >
            {/* Cabeçalho */}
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
                <div>
                    <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                        <h3 style={{ margin: 0, fontSize: 14, fontWeight: 600, color: "var(--mw-text-1)" }}>
                            Simulador de Montagem · {symbol}
                            {expiryLabel ? ` (${expiryLabel} · ${bdays} du)` : ""}
                        </h3>
                        <span
                            className="mw-mono"
                            style={{
                                fontSize: 10.5,
                                fontWeight: 500,
                                color: isCredit ? "#4cc38a" : "#38bdf8",
                                background: isCredit ? "#10231b" : "rgba(56, 189, 248, 0.12)",
                                border: `1px solid ${isCredit ? "rgba(76, 195, 138, 0.35)" : "rgba(56, 189, 248, 0.35)"}`,
                                padding: "1px 7px",
                                borderRadius: 4,
                            }}
                        >
                            {isCredit ? "CRÉDITO" : "DÉBITO"}
                        </span>
                    </div>
                    <div style={{ fontSize: 11, color: "var(--mw-text-3)", marginTop: 2 }}>
                        Curva azul (Hoje) vs Vencimento, métricas de risco e preço ideal de montagem
                    </div>
                </div>

                <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                    {!isOverride && optionsList.length > 1 && (
                        <select
                            value={selectedKey}
                            onChange={(e) => onSelectKey && onSelectKey(e.target.value)}
                            style={{
                                height: 30,
                                padding: "0 10px",
                                borderRadius: 6,
                                border: "1px solid var(--mw-hairline)",
                                background: "var(--mw-bg)",
                                color: "var(--mw-text-1)",
                                fontSize: 12,
                                maxWidth: 260,
                            }}
                        >
                            {optionsList.map((opt) => (
                                <option key={opt.simKey} value={opt.simKey}>
                                    {opt.group === "Setups Validados (4A)" ? "[Setup 4A] " : ""}
                                    {opt.name}
                                </option>
                            ))}
                        </select>
                    )}

                    <div style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                        <span style={{ fontSize: 11, color: "var(--mw-text-3)" }}>Qtd:</span>
                        {[100, 300, 500, 1000].map((q) => (
                            <button
                                key={q}
                                type="button"
                                className="mw-btn mw-btn-secondary"
                                style={{
                                    padding: "3px 7px",
                                    fontSize: 11,
                                    borderColor: simLot === q ? "rgba(56, 189, 248, 0.5)" : undefined,
                                    color: simLot === q ? "#7dd3fc" : undefined,
                                }}
                                onClick={() => setSimLot(q)}
                            >
                                {q}
                            </button>
                        ))}
                        <input
                            type="number"
                            min={100}
                            step={100}
                            value={simLot}
                            onChange={(e) => setSimLot(Math.max(1, Number(e.target.value) || 100))}
                            className="mw-mono"
                            style={{
                                width: 62,
                                height: 28,
                                padding: "0 6px",
                                borderRadius: 6,
                                border: "1px solid var(--mw-hairline)",
                                background: "var(--mw-bg)",
                                color: "var(--mw-text-1)",
                                fontSize: 11.5,
                            }}
                        />
                    </div>

                    {onOpenChain && (
                        <button
                            type="button"
                            className="mw-btn mw-btn-secondary"
                            style={{ borderColor: "rgba(56, 189, 248, 0.45)", color: "#7dd3fc" }}
                            onClick={onOpenChain}
                        >
                            Grade de Opções
                        </button>
                    )}

                    {embedded && onExpandModal && (
                        <button type="button" className="mw-btn mw-btn-secondary" onClick={onExpandModal}>
                            Tela cheia
                        </button>
                    )}

                    <button type="button" className="mw-btn mw-btn-secondary" onClick={handleReset}>
                        Resetar
                    </button>
                    {!embedded && onClose && (
                        <button
                            type="button"
                            className="mw-btn mw-btn-secondary"
                            style={{ borderColor: "rgba(229, 72, 77, 0.35)", color: "var(--mw-text-1)" }}
                            onClick={onClose}
                        >
                            Fechar (Esc)
                        </button>
                    )}
                </div>
            </div>

            {/* Corpo */}
            <div style={{ padding: "12px 14px", overflowY: embedded ? "visible" : "auto", display: "flex", flexDirection: "column", gap: 12 }}>

            {/* Faixa de Controles (Preço Alvo, Prazo, Vol) */}
            <div
                style={{
                    display: "grid",
                    gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))",
                    gap: 10,
                    padding: "8px 10px",
                    borderRadius: 8,
                    background: "var(--mw-chrome)",
                    border: "1px solid var(--mw-hairline)",
                }}
            >
                <label style={{ display: "flex", flexDirection: "column", gap: 4, fontSize: 11, color: "var(--mw-text-2)" }}>
                    <div className="mw-mono" style={{ display: "flex", justifyContent: "space-between" }}>
                        <span>Preço alvo ({symbol})</span>
                        <strong style={{ color: "#d4a259", fontWeight: 600 }}>R$ {fmtBrl(targetPrice)}</strong>
                    </div>
                    <input
                        type="range"
                        min={targetMin}
                        max={targetMax}
                        step={0.05}
                        value={Math.min(targetMax, Math.max(targetMin, targetPrice))}
                        onChange={(e) => setTargetPrice(Number(e.target.value))}
                    />
                </label>

                <label style={{ display: "flex", flexDirection: "column", gap: 4, fontSize: 11, color: "var(--mw-text-2)" }}>
                    <div className="mw-mono" style={{ display: "flex", justifyContent: "space-between" }}>
                        <span>Simular saída com</span>
                        <strong style={{ color: "#38bdf8", fontWeight: 600 }}>{simDays} du restantes</strong>
                    </div>
                    <input
                        type="range"
                        min={0}
                        max={Math.max(1, bdays)}
                        step={1}
                        value={simDays}
                        onChange={(e) => setSimDays(Number(e.target.value))}
                    />
                </label>

                {!simpleMode && (
                    <label style={{ display: "flex", flexDirection: "column", gap: 4, fontSize: 11, color: "var(--mw-text-2)" }}>
                        <div className="mw-mono" style={{ display: "flex", justifyContent: "space-between" }}>
                            <span>Choque na Vol (IV)</span>
                            <strong style={{ color: "var(--mw-text-1)", fontWeight: 600 }}>
                                {ivShiftPct >= 0 ? "+" : ""}
                                {ivShiftPct}%
                            </strong>
                        </div>
                        <input
                            type="range"
                            min={-12}
                            max={15}
                            step={1}
                            value={ivShiftPct}
                            onChange={(e) => setIvShiftPct(Number(e.target.value))}
                        />
                    </label>
                )}

                <div className="mw-mono" style={{ display: "flex", flexDirection: "column", justifyContent: "center", fontSize: 11, color: "var(--mw-text-3)" }}>
                    <div>
                        Selic: <strong style={{ color: "var(--mw-text-1)", fontWeight: 600 }}>{fmtBrl(selicRate * 100, 2)}% a.a.</strong>
                    </div>
                    <div>
                        IV ATM: <strong style={{ color: "var(--mw-text-1)", fontWeight: 600 }}>{fmtBrl(atmIv, 1)}%</strong> · Venc. {bdays} du
                    </div>
                </div>
            </div>

            {/* Grade Principal: Gráfico + Tabela Hoje/Vencimento (esq) | Métricas de Risco (dir) */}
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(290px, 1fr))", gap: 12, alignItems: "start" }}>
                {/* Esquerda */}
                <div style={{ display: "flex", flexDirection: "column", gap: 10, minWidth: 0 }}>
                    <div>
                        <DualPayoffCanvas
                            metrics={metrics}
                            spot={spot}
                            targetPrice={targetPrice}
                            simDays={simDays}
                            ivShiftPct={ivShiftPct}
                            onPickTarget={(px) => setTargetPrice(px)}
                            tpPnlBrl={simTargets.tpPnlBrl}
                            slPnlBrl={simTargets.slPnlBrl}
                        />
                        <div className="mw-mono" style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: 8, marginTop: 6, fontSize: 10.5, color: "var(--mw-text-3)" }}>
                            <div style={{ display: "flex", gap: 12, flexWrap: "wrap" }}>
                                <span style={{ color: "#38bdf8" }}>— Hoje ({simDays} du)</span>
                                <span style={{ color: "#4cc38a" }}>— Vencimento (0 du)</span>
                                <span style={{ color: "#d4a259" }}>¦ Alvo R$ {fmtBrl(targetPrice)}</span>
                                {simTargets.tpPnlBrl !== null && <span style={{ color: "#4cc38a" }}>--- TP</span>}
                                {simTargets.slPnlBrl !== null && <span style={{ color: "#e5484d" }}>--- SL</span>}
                            </div>
                            <span>Clique ou arraste no gráfico para mover o Preço Alvo</span>
                        </div>
                    </div>

                    {/* Tabela Hoje vs Vencimento no Preço Alvo */}
                    <div style={{ overflowX: "auto", borderRadius: 8, border: "1px solid var(--mw-hairline)", background: "var(--mw-chrome)" }}>
                        <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 11.5 }}>
                            <thead>
                                <tr style={{ borderBottom: "1px solid var(--mw-hairline)", color: "var(--mw-text-3)", textAlign: "left" }}>
                                    <th style={{ padding: "6px 8px", fontWeight: 500 }}>Cenário em R$ {fmtBrl(targetPrice)}</th>
                                    <th style={{ padding: "6px 8px", fontWeight: 500 }}>Financeiro</th>
                                    <th style={{ padding: "6px 8px", fontWeight: 500 }}>Delta</th>
                                    <th style={{ padding: "6px 8px", fontWeight: 500 }}>Theta (/du)</th>
                                    {!simpleMode && <th style={{ padding: "6px 8px", fontWeight: 500 }}>Gama</th>}
                                    {!simpleMode && <th style={{ padding: "6px 8px", fontWeight: 500 }}>Vega</th>}
                                </tr>
                            </thead>
                            <tbody className="mw-mono">
                                <tr style={{ borderBottom: "1px solid var(--mw-hairline)" }}>
                                    <td style={{ padding: "6px 8px", color: "#38bdf8", fontWeight: 500 }}>{simDays} dias úteis</td>
                                    <td
                                        style={{
                                            padding: "6px 8px",
                                            fontWeight: 600,
                                            color: metrics.todayAtTarget.pnlBrl >= 0 ? "var(--mw-pos)" : "var(--mw-neg)",
                                        }}
                                    >
                                        {metrics.todayAtTarget.pnlBrl >= 0 ? "+" : ""}R$ {fmtBrl(metrics.todayAtTarget.pnlBrl)}
                                    </td>
                                    <td style={{ padding: "6px 8px", color: "var(--mw-text-2)" }}>{fmtBrl(metrics.todayAtTarget.delta, 1)}</td>
                                    <td
                                        style={{
                                            padding: "6px 8px",
                                            color: metrics.todayAtTarget.theta >= 0 ? "var(--mw-pos)" : "var(--mw-neg)",
                                        }}
                                    >
                                        R$ {fmtBrl(metrics.todayAtTarget.theta, 2)}
                                    </td>
                                    {!simpleMode && <td style={{ padding: "6px 8px", color: "var(--mw-text-2)" }}>{fmtBrl(metrics.todayAtTarget.gamma, 2)}</td>}
                                    {!simpleMode && <td style={{ padding: "6px 8px", color: "var(--mw-text-2)" }}>R$ {fmtBrl(metrics.todayAtTarget.vega, 2)}</td>}
                                </tr>
                                <tr>
                                    <td style={{ padding: "6px 8px", color: "var(--mw-text-1)", fontWeight: 500 }}>0 dias (Venc.)</td>
                                    <td
                                        style={{
                                            padding: "6px 8px",
                                            fontWeight: 600,
                                            color: metrics.expAtTarget.pnlBrl >= 0 ? "var(--mw-pos)" : "var(--mw-neg)",
                                        }}
                                    >
                                        {metrics.expAtTarget.pnlBrl >= 0 ? "+" : ""}R$ {fmtBrl(metrics.expAtTarget.pnlBrl)}
                                    </td>
                                    <td style={{ padding: "6px 8px", color: "var(--mw-text-2)" }}>{fmtBrl(metrics.expAtTarget.delta, 1)}</td>
                                    <td style={{ padding: "6px 8px", color: "var(--mw-text-3)" }}>R$ 0,00</td>
                                    {!simpleMode && <td style={{ padding: "6px 8px", color: "var(--mw-text-3)" }}>0,00</td>}
                                    {!simpleMode && <td style={{ padding: "6px 8px", color: "var(--mw-text-3)" }}>R$ 0,00</td>}
                                </tr>
                            </tbody>
                        </table>
                    </div>

                    {/* Pernas + edição opcional */}
                    <div style={{ padding: "8px 10px", borderRadius: 8, background: "var(--mw-chrome)", border: "1px solid var(--mw-hairline)" }}>
                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 6 }}>
                            <span style={{ fontSize: 11.5, fontWeight: 500, color: "var(--mw-text-1)" }}>
                                Pernas da estrutura ({fmtInt(simLot)} opções)
                            </span>
                            <button
                                type="button"
                                className="mw-btn mw-btn-secondary"
                                style={{ fontSize: 10.5, padding: "2px 8px" }}
                                onClick={() => setEditLegsMode((v) => !v)}
                            >
                                {editLegsMode ? "Fechar edição" : "Editar preço por perna"}
                            </button>
                        </div>
                        <div className="mw-mono" style={{ display: "flex", flexDirection: "column", gap: 4, fontSize: 11 }}>
                            {(selectedItem.legs || []).map((leg, idx) => (
                                <div key={`${leg.ticker}_${idx}`} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                                    <div>
                                        <span style={{ color: leg.action === "BUY" ? "var(--mw-pos)" : "var(--mw-neg)", fontWeight: 600 }}>
                                            {leg.action === "BUY" ? "COMPRA" : "VENDA"}
                                        </span>{" "}
                                        <span style={{ color: "var(--mw-text-1)" }}>{leg.ticker}</span>{" "}
                                        <span style={{ color: "var(--mw-text-3)" }}>({leg.type} {fmtBrl(leg.strike)})</span>
                                    </div>
                                    <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                                        <span style={{ color: "var(--mw-text-3)", fontSize: 10.5 }}>
                                            {leg.bid > 0 && leg.ask > 0 ? `Book ${fmtBrl(leg.bid)}×${fmtBrl(leg.ask)}` : `Mid ${fmtBrl(leg.mid || leg.price)}`}
                                        </span>
                                        {editLegsMode ? (
                                            <input
                                                type="number"
                                                step={0.01}
                                                min={0}
                                                value={legPrices[idx] ?? leg.price}
                                                onChange={(e) => handleLegPriceChange(idx, e.target.value)}
                                                className="mw-mono"
                                                style={{
                                                    width: 68,
                                                    height: 24,
                                                    padding: "0 6px",
                                                    borderRadius: 5,
                                                    border: "1px solid var(--mw-hairline)",
                                                    background: "var(--mw-bg)",
                                                    color: "#38bdf8",
                                                    fontSize: 11,
                                                }}
                                            />
                                        ) : (
                                            <span style={{ color: "var(--mw-text-1)" }}>R$ {fmtBrl(leg.price)}</span>
                                        )}
                                    </div>
                                </div>
                            ))}
                        </div>
                    </div>
                </div>

                {/* Direita: Métricas de risco e payoff */}
                <div
                    style={{
                        padding: "12px 14px",
                        borderRadius: 8,
                        background: "var(--mw-chrome)",
                        border: "1px solid var(--mw-hairline)",
                        display: "flex",
                        flexDirection: "column",
                        gap: 8,
                    }}
                >
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, borderBottom: "1px solid var(--mw-hairline)", paddingBottom: 8 }}>
                        <div>
                            <div style={{ fontSize: 13, fontWeight: 600, color: "var(--mw-text-1)" }}>{selectedItem.name}</div>
                            <div style={{ fontSize: 10.5, color: "var(--mw-text-3)" }}>
                                {selectedItem.group} · Montagem simulada a R$ {fmtBrl(simNetUnit)}/op
                            </div>
                        </div>
                    </div>

                    {[
                        {
                            title: "Posição inicial",
                            sub: isCredit ? "Você recebe na montagem" : "Você paga na montagem",
                            val: `${metrics.initialPosBrl >= 0 ? "+" : "-"}R$ ${fmtBrl(Math.abs(metrics.initialPosBrl))}`,
                            extra: `R$ ${fmtBrl(simNetUnit)}/op`,
                            color: isCredit ? "var(--mw-pos)" : "var(--mw-neg)",
                        },
                        {
                            title: "Lucro máximo estimado",
                            sub: "Na data do vencimento",
                            val: metrics.unlimitedProfit
                                ? "Ilimitado"
                                : `+R$ ${fmtBrl(metrics.maxProfitBrl)}`,
                            extra: metrics.maxProfitPct !== null ? fmtPctSigned(metrics.maxProfitPct, 1) : "",
                            color: "var(--mw-pos)",
                        },
                        {
                            title: "Risco máximo estimado",
                            sub: "Na data do vencimento",
                            val: metrics.unlimitedLoss
                                ? "Ilimitado"
                                : `-R$ ${fmtBrl(metrics.maxLossBrl)}`,
                            extra: !metrics.unlimitedLoss ? "(-100%)" : "",
                            color: "var(--mw-neg)",
                        },
                        {
                            title: "Simetria de risco",
                            sub: metrics.symmetryLabel,
                            val: metrics.symmetry !== null ? fmtBrl(metrics.symmetry, 2) : metrics.unlimitedProfit ? "∞" : "—",
                            extra: "",
                            color:
                                metrics.symmetry !== null
                                    ? metrics.symmetry >= 1.15
                                        ? "var(--mw-pos)"
                                        : metrics.symmetry >= 0.85
                                        ? "#d4a259"
                                        : "var(--mw-neg)"
                                    : metrics.unlimitedProfit
                                    ? "var(--mw-pos)"
                                    : "var(--mw-neg)",
                        },
                        {
                            title: "Risco / Retorno",
                            sub: "Relação aproximada",
                            val: metrics.rrText,
                            extra: "",
                            color: "var(--mw-text-1)",
                        },
                        {
                            title: "Break-even",
                            sub: metrics.breakevenSentence,
                            val: (metrics.breakevens || []).map((b) => `R$ ${fmtBrl(b)}`).join(" / ") || "—",
                            extra: "",
                            color: "var(--mw-text-1)",
                        },
                        {
                            title: "Custos B3 estimados",
                            sub: "Emolumentos e registro (~0,07%)",
                            val: `R$ ${fmtBrl(metrics.b3CostsBrl)}`,
                            extra: "",
                            color: "var(--mw-text-2)",
                        },
                    ].map((row) => (
                        <div
                            key={row.title}
                            style={{
                                display: "flex",
                                justifyContent: "space-between",
                                alignItems: "center",
                                gap: 10,
                                paddingBottom: 6,
                                borderBottom: "1px solid var(--mw-hairline)",
                            }}
                        >
                            <div>
                                <div style={{ fontSize: 11.5, fontWeight: 500, color: "var(--mw-text-1)" }}>{row.title}</div>
                                <div style={{ fontSize: 10.5, color: "var(--mw-text-3)" }}>{row.sub}</div>
                            </div>
                            <div className="mw-mono" style={{ textAlign: "right" }}>
                                <div style={{ fontSize: 12.5, fontWeight: 600, color: row.color }}>{row.val}</div>
                                {row.extra && <div style={{ fontSize: 10, color: row.color }}>{row.extra}</div>}
                            </div>
                        </div>
                    ))}

                    {onRegisterSimulated && (
                        <button
                            type="button"
                            className="mw-btn mw-btn-secondary"
                            style={{ marginTop: 4, borderColor: "rgba(56, 189, 248, 0.45)", color: "#7dd3fc" }}
                            onClick={() => onRegisterSimulated(selectedItem, simLot, simNetUnit)}
                        >
                            + {activeMode} com preço simulado (R$ {fmtBrl(simNetUnit)}/op)
                        </button>
                    )}
                </div>
            </div>

            {/* Bloco Inferior: Régua & Sensibilidade "Ganhar na Montagem" */}
            <div
                style={{
                    padding: "12px 14px",
                    borderRadius: 8,
                    background: "var(--mw-chrome)",
                    border: "1px solid var(--mw-hairline)",
                    display: "flex",
                    flexDirection: "column",
                    gap: 10,
                }}
            >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
                    <div>
                        <div style={{ fontSize: 13, fontWeight: 600, color: "var(--mw-text-1)" }}>
                            Preço de Montagem — Como sair ganhando na entrada
                        </div>
                        <div style={{ fontSize: 11, color: "var(--mw-text-3)" }}>
                            Compare montar apregoando no book, no preço ideal (Mid) ou agredindo a mercado — clique em qualquer referência ou cenário
                        </div>
                    </div>

                    <div
                        className="mw-mono"
                        style={{
                            fontSize: 11,
                            fontWeight: 500,
                            padding: "4px 9px",
                            borderRadius: 6,
                            background: diffBookBrl >= 0 ? "#10231b" : "#261316",
                            color: diffBookBrl >= 0 ? "#4cc38a" : "#e5484d",
                            border: `1px solid ${diffBookBrl >= 0 ? "rgba(76, 195, 138, 0.35)" : "rgba(229, 72, 77, 0.35)"}`,
                        }}
                    >
                        {diffBookBrl >= 0
                            ? `Economia vs Book: +R$ ${fmtBrl(diffBookBrl)} (${fmtPctSigned(diffBookPct, 1)})`
                            : `Pagando acima do Book: -R$ ${fmtBrl(Math.abs(diffBookBrl))} (${fmtPctSigned(diffBookPct, 1)})`}
                    </div>
                </div>

                {/* 3 Pílulas de Referência */}
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))", gap: 8 }}>
                    {[
                        {
                            id: "apregoar",
                            title: isCredit ? "Apregoando (Alvo melhor)" : "Apregoando (Alvo barato)",
                            px: refPrices.apregoar,
                            color: "#4cc38a",
                            bg: "#10231b",
                            border: "rgba(76, 195, 138, 0.35)",
                        },
                        {
                            id: "idealMid",
                            title: "Preço Ideal (Mid justo)",
                            px: refPrices.idealMid,
                            color: "#38bdf8",
                            bg: "rgba(56, 189, 248, 0.1)",
                            border: "rgba(56, 189, 248, 0.35)",
                        },
                        {
                            id: "book",
                            title: "A Mercado agora (Book)",
                            px: refPrices.book,
                            color: "#d4a259",
                            bg: "#211d17",
                            border: "rgba(212, 162, 89, 0.35)",
                        },
                    ].map((ref) => {
                        const active = Math.abs(simNetUnit - ref.px) < 0.009;
                        return (
                            <button
                                key={ref.id}
                                type="button"
                                onClick={() => setSimNetUnit(ref.px)}
                                style={{
                                    textAlign: "left",
                                    padding: "8px 10px",
                                    borderRadius: 6,
                                    background: active ? ref.bg : "var(--mw-bg)",
                                    border: `1px solid ${active ? ref.border : "var(--mw-hairline)"}`,
                                    cursor: "pointer",
                                    display: "flex",
                                    justifyContent: "space-between",
                                    alignItems: "center",
                                }}
                            >
                                <div>
                                    <div style={{ fontSize: 11, color: "var(--mw-text-2)" }}>{ref.title}</div>
                                    <div className="mw-mono" style={{ fontSize: 13, fontWeight: 600, color: ref.color, marginTop: 2 }}>
                                        R$ {fmtBrl(ref.px)}/op
                                    </div>
                                </div>
                                <div className="mw-mono" style={{ fontSize: 11, color: "var(--mw-text-3)" }}>
                                    R$ {fmtBrl(ref.px * simLot)}
                                </div>
                            </button>
                        );
                    })}
                </div>

                {spreadOverMidPct >= 8 && spreadPenaltyBrl > 0.5 && (
                    <div
                        style={{
                            padding: "7px 10px",
                            borderRadius: 6,
                            background: "#211d17",
                            border: "1px solid rgba(212, 162, 89, 0.35)",
                            color: "#d4a259",
                            fontSize: 11.5,
                        }}
                    >
                        Evitar agredir o book agora: pagar a mercado custa <strong style={{ fontWeight: 600 }}>R$ {fmtBrl(spreadPenaltyBrl)}</strong> ({fmtBrl(spreadOverMidPct, 1)}%) acima do Mid justo. Vale apregoar próximo de R$ {fmtBrl(refPrices.idealMid)}/op.
                    </div>
                )}

                {/* Slider do Preço de Montagem */}
                <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
                    <span style={{ fontSize: 11.5, color: "var(--mw-text-2)", minWidth: 160 }}>
                        Testar preço de montagem:
                    </span>
                    <input
                        type="range"
                        min={refPrices.minSlider}
                        max={refPrices.maxSlider}
                        step={0.01}
                        value={Math.min(refPrices.maxSlider, Math.max(refPrices.minSlider, simNetUnit))}
                        onChange={(e) => setSimNetUnit(Number(e.target.value))}
                        style={{ flex: "1 1 220px" }}
                    />
                    <div style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                        <span className="mw-mono" style={{ fontSize: 11.5, color: "var(--mw-text-3)" }}>R$</span>
                        <input
                            type="number"
                            step={0.01}
                            min={0.01}
                            value={simNetUnit}
                            onChange={(e) => setSimNetUnit(Math.max(0.01, Number(e.target.value) || 0.01))}
                            className="mw-mono"
                            style={{
                                width: 78,
                                height: 28,
                                padding: "0 8px",
                                borderRadius: 6,
                                border: "1px solid var(--mw-hairline)",
                                background: "var(--mw-bg)",
                                color: "#38bdf8",
                                fontSize: 12,
                                fontWeight: 600,
                            }}
                        />
                        <span className="mw-mono" style={{ fontSize: 11, color: "var(--mw-text-3)" }}>/op</span>
                    </div>
                </div>

                {/* Tabela de Sensibilidade (5 cenários clicáveis) */}
                <div style={{ overflowX: "auto" }}>
                    <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 11.5 }}>
                        <thead>
                            <tr style={{ borderBottom: "1px solid var(--mw-hairline)", color: "var(--mw-text-3)", textAlign: "left" }}>
                                <th style={{ padding: "6px 8px", fontWeight: 500 }}>Cenário de Montagem</th>
                                <th style={{ padding: "6px 8px", fontWeight: 500 }}>Preço/op</th>
                                <th style={{ padding: "6px 8px", fontWeight: 500 }}>Posição Inicial</th>
                                <th style={{ padding: "6px 8px", fontWeight: 500 }}>Lucro Máx. (R$ e %)</th>
                                <th style={{ padding: "6px 8px", fontWeight: 500 }}>Simetria / R:R</th>
                                <th style={{ padding: "6px 8px", fontWeight: 500 }}>Break-even</th>
                                <th style={{ padding: "6px 8px", fontWeight: 500, textAlign: "right" }}>Vantagem vs Book</th>
                            </tr>
                        </thead>
                        <tbody className="mw-mono">
                            {scenarios.map((sc) => {
                                const isActive = Math.abs(simNetUnit - sc.px) < 0.009;
                                return (
                                    <tr
                                        key={sc.id}
                                        onClick={() => setSimNetUnit(sc.px)}
                                        style={{
                                            borderBottom: "1px solid var(--mw-hairline)",
                                            cursor: "pointer",
                                            background: isActive ? "rgba(56, 189, 248, 0.08)" : undefined,
                                        }}
                                    >
                                        <td style={{ padding: "6px 8px", fontFamily: "inherit", color: isActive ? "#7dd3fc" : "var(--mw-text-1)", fontWeight: isActive ? 600 : 400 }}>
                                            {sc.label}
                                        </td>
                                        <td style={{ padding: "6px 8px", color: "#38bdf8", fontWeight: 500 }}>R$ {fmtBrl(sc.px)}</td>
                                        <td style={{ padding: "6px 8px", color: isCredit ? "var(--mw-pos)" : "var(--mw-neg)" }}>
                                            {sc.ev.initialPosBrl >= 0 ? "+" : "-"}R$ {fmtBrl(Math.abs(sc.ev.initialPosBrl))}
                                        </td>
                                        <td style={{ padding: "6px 8px", color: "var(--mw-pos)" }}>
                                            {sc.ev.unlimitedProfit
                                                ? "Ilimitado"
                                                : `+R$ ${fmtBrl(sc.ev.maxProfitBrl)} (${sc.ev.maxProfitPct !== null ? fmtPctSigned(sc.ev.maxProfitPct, 0) : "—"})`}
                                        </td>
                                        <td style={{ padding: "6px 8px", color: "var(--mw-text-1)" }}>
                                            {sc.ev.symmetry !== null ? `${fmtBrl(sc.ev.symmetry, 2)} (${sc.ev.rrText})` : sc.ev.rrText}
                                        </td>
                                        <td style={{ padding: "6px 8px", color: "var(--mw-text-2)" }}>
                                            {(sc.ev.breakevens || []).map((b) => `R$ ${fmtBrl(b)}`).join(" / ") || "—"}
                                        </td>
                                        <td
                                            style={{
                                                padding: "6px 8px",
                                                textAlign: "right",
                                                color: sc.diffVsBookBrl > 0.01 ? "var(--mw-pos)" : sc.diffVsBookBrl < -0.01 ? "var(--mw-neg)" : "var(--mw-text-3)",
                                            }}
                                        >
                                            {Math.abs(sc.diffVsBookBrl) <= 0.01
                                                ? "Referência (0)"
                                                : `${sc.diffVsBookBrl >= 0 ? "+" : "-"}R$ ${fmtBrl(Math.abs(sc.diffVsBookBrl))}`}
                                        </td>
                                    </tr>
                                );
                            })}
                        </tbody>
                    </table>
                </div>
            </div>
            </div>
        </div>
    );

    if (embedded) return innerPanel;

    return (
        <div
            onClick={(e) => {
                if (e.target === e.currentTarget && onClose) onClose();
            }}
            role="dialog"
            aria-modal="true"
            aria-label={`Simulador de Montagem ${symbol}`}
            style={{
                position: "fixed",
                inset: 0,
                zIndex: 1000,
                background: "rgba(6, 9, 15, 0.82)",
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                padding: 14,
            }}
        >
            {innerPanel}
        </div>
    );
}
