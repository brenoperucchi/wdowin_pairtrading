// Pure utilities for computing daily signal performance metrics & layout
// for the Magic Walls Instagram Card generator (Stories 9:16 & Feed/Carousel 4:5).

export function parseTimeToMinutes(timeStr) {
    if (!timeStr) return -1;
    const clean = String(timeStr).slice(0, 5);
    const [hh, mm] = clean.split(":");
    const h = parseInt(hh, 10);
    const m = parseInt(mm, 10);
    if (Number.isNaN(h) || Number.isNaN(m)) return -1;
    return h * 60 + m;
}

export function formatBrNumber(val, decimals = 0) {
    const n = Number(val);
    if (!Number.isFinite(n)) return "—";
    return n.toLocaleString("pt-BR", {
        minimumFractionDigits: decimals,
        maximumFractionDigits: decimals,
    });
}

export function formatPtsLabel(pts, isWdo = false, withSign = true) {
    const n = Number(pts);
    if (!Number.isFinite(n)) return "0 pts";
    const dec = isWdo ? 1 : 0;
    const rounded = isWdo ? Math.round(n * 10) / 10 : Math.round(n);
    const sign = withSign ? (rounded > 0 ? "+" : rounded < 0 ? "-" : "") : (rounded < 0 ? "-" : "");
    return `${sign}${formatBrNumber(Math.abs(rounded), dec)} pts`;
}

export function formatSessionDateBr(dateStr) {
    if (!dateStr) {
        const now = new Date();
        const dd = String(now.getDate()).padStart(2, "0");
        const mm = String(now.getMonth() + 1).padStart(2, "0");
        const yyyy = now.getFullYear();
        return { short: `${dd}/${mm}/${yyyy}`, iso: `${yyyy}-${mm}-${dd}`, weekday: "" };
    }
    const clean = String(dateStr).trim().slice(0, 10);
    const m = clean.match(/^(\d{4})-(\d{2})-(\d{2})$/);
    if (!m) {
        return { short: clean, iso: clean.replace(/\//g, "-"), weekday: "" };
    }
    const [, yyyy, mm, dd] = m;
    const d = new Date(Number(yyyy), Number(mm) - 1, Number(dd));
    const days = ["Dom", "Seg", "Ter", "Qua", "Qui", "Sex", "Sáb"];
    const weekday = Number.isFinite(d.getDay()) ? days[d.getDay()] : "";
    return {
        short: `${dd}/${mm}/${yyyy}`,
        iso: `${yyyy}-${mm}-${dd}`,
        weekday,
    };
}

export function getAnchorCode(dv) {
    const anchorUpper = String(dv?.anchor || "").toUpperCase();
    const hasWall = anchorUpper.includes("WALL") || Boolean(dv?.nearWall);
    const hasExtremo = anchorUpper.includes("EXTREMO");
    if (hasWall && hasExtremo) return "XW";
    if (hasWall) return "W";
    if (hasExtremo) return "X";
    return "D";
}


/**
 * FONTE ÚNICA da regra de sinais (stop e proteção). Tudo que mostra ou usa essa regra (cálculo, legenda, card,
 * estúdio de Marketing, rascunhos automáticos) lê daqui. Mudou a regra? Mude só estes números (e a lógica de
 * core/div_ops_ledger.py, o motor único das operações); o texto do critério e os rótulos acompanham sozinhos.
 *   protectPts: pontos a favor para o sinal ficar "protegido" · minStopPts: distância mínima do stop à entrada ·
 *   stopPadPts: folga atrás do extremo do pivô.
 */
export const SIGNAL_RULES = {
    WIN: { protectPts: 150, minStopPts: 100, stopPadPts: 15 },
    WDO: { protectPts: 4.0, minStopPts: 3.0, stopPadPts: 1.0 },
};

export function signalRulesFor(symKey) {
    return String(symKey || "").toUpperCase() === "WDO" ? SIGNAL_RULES.WDO : SIGNAL_RULES.WIN;
}

const fmtRulePts = (n) => `${Number.isInteger(n) ? n : n.toFixed(1).replace(".", ",")} pt${n === 1 ? "" : "s"}`;

/** Textos da regra gerados a partir de SIGNAL_RULES (nunca digitados à mão em outro arquivo). */
export function describeSignalRule(symKey) {
    const r = signalRulesFor(symKey);
    const protTxt = fmtRulePts(r.protectPts);
    return {
        protTxt,
        ruleTxt: `Critério: stop atrás do extremo do pivô (+${fmtRulePts(r.stopPadPts)}, mínimo ${fmtRulePts(r.minStopPts)} da entrada) · proteção após +${protTxt} a favor.`,
    };
}

// As operações (entrada, stop, saída e resultado) vêm do motor único no servidor: ver ./opsLedger.js.

/**
 * Computes collision-free (x, y) coordinates for circular numbered badges on the chart.
 * Separates top (sell) and bottom (buy) markers and staggers vertically when horizontally close.
 */
export function computeCollisionFreeMarkers(signals, { toX, toY, bars, plotTop, plotBot, plotLeft, plotRight, radius = 19 }) {
    const placed = [];
    const minDistX = radius * 2.55;
    const stepY = radius * 2.35;

    const topGroup = [];
    const botGroup = [];

    signals.forEach((sig) => {
        const bar = bars[sig.entryIdx];
        const x = toX(sig.entryIdx);
        const anchorY = sig.isBull
            ? toY(Number(bar?.low ?? sig.entryPrice))
            : toY(Number(bar?.high ?? sig.entryPrice));
        const clampedX = Math.max(plotLeft + radius + 4, Math.min(plotRight - radius - 4, x));

        const item = {
            sig,
            candleX: x,
            candleY: anchorY,
            badgeX: clampedX,
            badgeY: sig.isBull ? anchorY + radius + 16 : anchorY - radius - 16,
        };
        if (sig.isBull) botGroup.push(item);
        else topGroup.push(item);
    });

    // Resolve overlaps in top group
    topGroup.sort((a, b) => a.badgeX - b.badgeX);
    for (let i = 0; i < topGroup.length; i += 1) {
        const cur = topGroup[i];
        cur.badgeY = Math.max(plotTop + radius + 6, Math.min(plotBot - radius - 6, cur.badgeY));
        for (let pass = 0; pass < 4; pass += 1) {
            let collided = false;
            for (let j = 0; j < i; j += 1) {
                const prev = topGroup[j];
                if (Math.abs(cur.badgeX - prev.badgeX) < minDistX && Math.abs(cur.badgeY - prev.badgeY) < stepY * 0.92) {
                    const tryUp = prev.badgeY - stepY;
                    if (tryUp >= plotTop + radius + 4) {
                        cur.badgeY = tryUp;
                    } else {
                        cur.badgeY = Math.min(plotBot - radius - 6, prev.badgeY + stepY);
                    }
                    collided = true;
                }
            }
            if (!collided) break;
        }
        placed.push(cur);
    }

    // Resolve overlaps in bottom group
    botGroup.sort((a, b) => a.badgeX - b.badgeX);
    for (let i = 0; i < botGroup.length; i += 1) {
        const cur = botGroup[i];
        cur.badgeY = Math.max(plotTop + radius + 6, Math.min(plotBot - radius - 6, cur.badgeY));
        for (let pass = 0; pass < 4; pass += 1) {
            let collided = false;
            for (let j = 0; j < i; j += 1) {
                const prev = botGroup[j];
                if (Math.abs(cur.badgeX - prev.badgeX) < minDistX && Math.abs(cur.badgeY - prev.badgeY) < stepY * 0.92) {
                    const tryDown = prev.badgeY + stepY;
                    if (tryDown <= plotBot - radius - 4) {
                        cur.badgeY = tryDown;
                    } else {
                        cur.badgeY = Math.max(plotTop + radius + 6, prev.badgeY - stepY);
                    }
                    collided = true;
                }
            }
            if (!collided) break;
        }
        placed.push(cur);
    }

    placed.sort((a, b) => a.sig.num - b.sig.num);
    return placed;
}

/**
 * Generates a ready-to-paste institutional Instagram caption (Ink Azul brand voice, zero emojis)
 * listing all active signals transparently including stops.
 */
export function buildInstagramCaption({ symKey, dateInfo, activeSignals, summary, handle, ruleText = "" }) {
    const isWdo = String(symKey || "").toUpperCase() === "WDO";
    const dec = isWdo ? 1 : 0;
    const assetName = isWdo ? "Mini-Dólar (WDO)" : "Mini-Índice (WIN)";
    const header = `Magic Walls — Resumo do pregão · ${assetName} (${dateInfo.weekday ? `${dateInfo.weekday}, ` : ""}${dateInfo.short})`;
    if (!activeSignals.length) {
        return `${header}\n\nSem operações no pregão.`;
    }
    const reasonTxt = { stop: "Stop", alvo: "Alvo", oposto: "Saída no sinal oposto", tempo: "Saída por tempo", fim: "Saída no fim do dia" };
    const lines = activeSignals.map((s) => {
        const dirWord = s.isBull ? "Compra" : "Venda";
        const head = `• ${s.label} · ${s.entryTime} · ${s.anchorCode} ${dirWord} (${formatBrNumber(s.entryPrice, dec)})`;
        if (s.isOpen) return `${head} → em operação (${formatPtsLabel(s.resultPts, isWdo)} no fechamento)`;
        const bestTag = s.isBest ? " [melhor do dia]" : "";
        return `${head} → ${reasonTxt[s.exitReason] || "Saída"} ${formatPtsLabel(s.resultPts, isWdo)} (${formatBrNumber(s.exitPrice, dec)} às ${s.exitTime})${bestTag}`;
    });
    const openTxt = summary.openCount > 0 ? ` · ${summary.openCount} em operação` : "";
    const sumTxt = `Total: ${summary.totalSignals} operaç${summary.totalSignals === 1 ? "ão" : "ões"} (${summary.winCount} positiva${summary.winCount === 1 ? "" : "s"}, ${summary.lossCount} negativa${summary.lossCount === 1 ? "" : "s"}${openTxt}) · Resultado do dia: ${formatPtsLabel(summary.netPts, isWdo)}, antes de custos`;
    const cleanHandle = handle ? handle.trim() : "@magicwallsb3";
    const footer = [
        `Terminal GEX + Fluxo Smart Money: www.magicwalls.com.br`,
        cleanHandle,
        "",
        "Estudo quantitativo de caráter estritamente educacional. Não constitui recomendação de investimento.",
    ].join("\n");

    return [header, "", ...lines, "", sumTxt, ruleText, "", footer]
        .join("\n")
        .replace(/\n{3,}/g, "\n\n");
}
