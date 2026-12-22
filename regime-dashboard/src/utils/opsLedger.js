// Operações da divergência: um motor só (core/div_ops_ledger.py, no servidor).
//
// Toda tela que mostra operação (gráfico, manual, prévia e estúdio do card, legenda) lê daqui. A fonte é o registro
// gravado barra a barra pelo publicador (caminho_a.ops_ledger, no snapshot do dia). Para um dia sem registro, o
// servidor roda o mesmo motor na hora (POST /api/compass/operacoes) e devolve marcado como "reconstruido".
// Nada de operação é calculado no navegador.
import { useEffect, useState } from "react";
import { getAnchorCode, parseTimeToMinutes } from "./instagramSignalMetrics.js";

/** Saídas disponíveis por ativo. A da URL é ?saida=fixa (sem parâmetro = stop do card + sinal oposto).
 * Na tela: Estratégia 1 = stop do card + sinal oposto; Estratégia 2 = fixa 280/240 (pedido do Breno, 18/12/2026). */
export const OPS_EXITS = {
    WIN: [
        { id: "card_op", label: "Estratégia 1", url: "", rule: "stop atrás do pivô (+15 pts, mínimo 100 da entrada); sai no sinal oposto ou às 17:55" },
        { id: "fixo", label: "Estratégia 2", url: "fixa", rule: "stop 280 pts, alvo 240 pts, no máximo 2 horas; sai às 17:55" },
    ],
    WDO: [
        { id: "card_op", label: "Estratégia 1", url: "", rule: "stop atrás do pivô (+1,0 pt, mínimo 3,0 da entrada); sai no sinal oposto ou às 17:55" },
    ],
};

export function opsExitsFor(asset) {
    return String(asset || "").toUpperCase() === "WDO" ? OPS_EXITS.WDO : OPS_EXITS.WIN;
}

/** Chave da saída a partir do parâmetro da URL, respeitando o que o ativo tem. */
export function exitKeyFromParam(param, asset) {
    const list = opsExitsFor(asset);
    const want = String(param || "") === "fixa" ? "fixo" : "card_op";
    return list.some((e) => e.id === want) ? want : list[0].id;
}

/**
 * Saídas escolhidas (pode ser mais de uma, Breno 22/12/2026): ?saida= vazio = Estratégia 1, "fixa" = Estratégia 2,
 * "ambas" = as duas juntas, "nenhuma" = gráfico sem estratégia. Só as que o ativo tem.
 */
export function exitKeysFromParam(param, asset) {
    const ids = opsExitsFor(asset).map((e) => e.id);
    const p = String(param || "");
    if (p === "nenhuma") return [];
    const want = p === "ambas" ? ["card_op", "fixo"] : [p === "fixa" ? "fixo" : "card_op"];
    const got = want.filter((id) => ids.includes(id));
    return got.length ? got : [ids[0]];
}

/** Valor de ?saida= depois de clicar numa estratégia: liga ou desliga ela; pode ficar sem nenhuma (livre). */
export function toggleExitParam(param, asset, id) {
    const cur = exitKeysFromParam(param, asset);
    const next = cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id];
    if (!next.length) return "nenhuma";
    if (next.includes("card_op") && next.includes("fixo")) return "ambas";
    return next[0] === "fixo" ? "fixa" : "";
}

/** As operações das saídas escolhidas numa lista só, cada uma com a saída de origem (para chave e etiqueta). */
export function mergeLedgerExits(ledger, keys, asset) {
    const exits = ledger?.exits;
    if (!exits) return null;
    const present = keys.filter((k) => exits[k]);
    if (!present.length) return null;
    const multi = present.length > 1;
    const short = Object.fromEntries(opsExitsFor(asset).map((e, i) => [e.id, `E${i + 1}`]));
    const seen = new Set();
    const ops = [];
    for (const k of present) {
        for (const op of exits[k].ops || []) {
            const entryKey = `${op.label}|${op.entry_time}`;
            ops.push({
                ...op,
                _exitId: k,
                _key: `${k}-${op.label}`,
                _tagLabel: multi ? `${op.label} ${short[k]}` : op.label,
                _dupEntry: seen.has(entryKey),
            });
            seen.add(entryKey);
        }
    }
    return { ops, exitIds: present, entries: seen.size };
}

const isoDay = (v) => String(v || "").slice(0, 10);

/** Registro gravado que veio no snapshot do ativo, se for do mesmo pregão. */
export function ledgerFromPayload(assetPayload, date) {
    const led = assetPayload?.caminho_a?.ops_ledger;
    if (!led || typeof led !== "object" || !led.exits) return null;
    if (date && isoDay(led.date) && isoDay(led.date) !== isoDay(date)) return null;
    return led;
}

/** Corpo do POST /api/compass/operacoes (mesmas barras e walls que o gráfico usa). */
export function buildOpsRequest(asset, date, bars, walls) {
    return {
        asset: String(asset || "WIN").toUpperCase() === "WDO" ? "WDO" : "WIN",
        date: isoDay(date),
        bars: (bars || [])
            .filter((pt) => pt && !pt.is_prev_day && pt.time && pt.is_bar_closed !== false)
            .map((pt) => ({
                time: String(pt.time).slice(0, 5), open: Number(pt.open), high: Number(pt.high), low: Number(pt.low),
                close: Number(pt.close), wave: Number(pt.smart_swing_wave ?? pt.wave ?? 0),
            })),
        walls: (walls || []).filter((w) => w && w.price != null).map((w) => ({ type: w.type, price: Number(w.price) })),
    };
}

/**
 * Registro do pregão: o do snapshot ou, sem ele, o do motor no servidor.
 * @param {(body: object) => Promise<object>} fetchOps faz o POST e devolve o JSON ({ ok, ledger })
 */
export async function loadLedger({ assetPayload, asset, date, bars, walls, fetchOps }) {
    const fromSnap = ledgerFromPayload(assetPayload, date);
    if (fromSnap) return { ledger: fromSnap, status: "registro" };
    const body = buildOpsRequest(asset, date, bars, walls);
    if (body.bars.length < 5) return { ledger: null, status: "sem_barras" };
    for (let attempt = 0; attempt < 2; attempt += 1) {
        try {
            const r = await fetchOps(body);
            if (r && r.ok && r.ledger) return { ledger: r.ledger, status: "motor" };
        } catch {
            /* tenta de novo */
        }
    }
    return { ledger: null, status: "erro_motor" };
}

/** Hook: registro do pregão para um ativo. `key` muda quando o pregão ou as barras fechadas mudam. */
export function useOpsLedger({ assetPayload, asset, date, bars, walls, fetchOps, enabled = true }) {
    const snap = ledgerFromPayload(assetPayload, date);
    const closedCount = (bars || []).filter((pt) => pt && !pt.is_prev_day && pt.time && pt.is_bar_closed !== false).length;
    const key = `${asset}|${isoDay(date)}|${closedCount}`;
    const [state, setState] = useState({ key: "", ledger: null, status: "idle" });
    useEffect(() => {
        if (!enabled || snap) return undefined;
        let cancelled = false;
        loadLedger({ assetPayload, asset, date, bars, walls, fetchOps }).then((r) => {
            if (!cancelled) setState({ key, ...r });
        });
        return () => { cancelled = true; };
        // key resume pregão + barras fechadas
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [key, enabled, Boolean(snap)]);
    if (!enabled) return { ledger: null, status: "idle" };
    if (snap) return { ledger: snap, status: "registro" };
    return state.key === key ? state : { ledger: state.ledger, status: "loading" };
}

const ENDED_BY = { oposto: "SINAL_OPOSTO", fim: "FECHAMENTO", stop: "STOP", alvo: "ALVO", tempo: "TEMPO" };
export const EXIT_REASON_TXT = { stop: "stop", alvo: "alvo", oposto: "sinal oposto", tempo: "tempo máximo", fim: "fim do dia" };

/**
 * Operações do registro no formato que o card, a legenda e o gráfico desenham.
 * O "resultado" é sempre a saída real da operação (não existe mais "melhor ponto").
 */
export function ledgerToSignals(ledger, exitKey, bars = [], symKey = "WIN", excludedIds = null) {
    const isWdo = String(symKey || "").toUpperCase() === "WDO";
    const round = (v) => (isWdo ? Math.round(Number(v || 0) * 10) / 10 : Math.round(Number(v || 0)));
    const exit = ledger?.exits?.[exitKey] || null;
    const empty = {
        allSignals: [], activeSignals: [],
        summary: {
            totalSignals: 0, buyCount: 0, sellCount: 0, winCount: 0, stopCount: 0, neutralCount: 0, lossCount: 0,
            bestSignal: null, grossMfePts: 0, totalStopPts: 0, netPts: 0, totalMfePts: 0, avgMfePts: 0, positiveCount: 0,
            openCount: 0, protectThresholdPts: 0,
        },
        exit, rebuilt: ledger?.source === "reconstruido",
    };
    if (!exit || !Array.isArray(exit.ops) || exit.ops.length === 0) return empty;
    const day = (bars || []).filter((pt) => pt && !pt.is_prev_day && pt.time);
    const idxOf = (t) => {
        const k = String(t || "").slice(0, 5);
        return k ? day.findIndex((pt) => String(pt.time).slice(0, 5) === k) : -1;
    };
    const lastClose = day.length ? Number(day[day.length - 1].close) : NaN;
    const signals = exit.ops.map((op, i) => {
        const isBull = op.side > 0;
        const isOpen = op.status === "EM_OPERACAO";
        const entryIdx = idxOf(op.entry_time);
        const exitIdx = isOpen ? day.length - 1 : idxOf(op.exit_time);
        const exitPx = isOpen ? lastClose : Number(op.exit_price);
        const pts = isOpen ? (Number.isFinite(lastClose) ? op.side * (lastClose - op.entry_price) : 0) : Number(op.pts || 0);
        const isStopped = !isOpen && op.exit_reason === "stop";
        const pivotIdx = idxOf(op.f2_time);
        const prevIdx = idxOf(op.f1_time);
        const exitTime = isOpen ? String(day[day.length - 1]?.time || op.entry_time).slice(0, 5) : op.exit_time;
        const durationMin = Math.max(0, parseTimeToMinutes(exitTime) - parseTimeToMinutes(op.entry_time));
        return {
            id: `${isBull ? "B" : "S"}_${op.entry_time}_${op.label}`,
            rawIdx: i,
            num: i + 1,
            label: op.label,
            dir: op.side,
            isBull,
            directionLabel: isBull ? "COMPRA" : "VENDA",
            anchorCode: getAnchorCode({ anchor: op.anchor }),
            anchorText: op.anchor || "Divergência",
            entryIdx,
            entryTime: op.entry_time,
            entryPrice: Number(op.entry_price),
            knownTime: op.entry_time,
            triggerTime: op.trigger_time,
            pivotIdx: pivotIdx >= 0 ? pivotIdx : entryIdx,
            pivotTime: op.f2_time,
            pivotPrice: Number(op.pivot_price),
            prevIdx: prevIdx >= 0 ? prevIdx : (pivotIdx >= 0 ? pivotIdx : entryIdx),
            prevTime: op.f1_time,
            prevPrice: Number(op.f1_price ?? op.pivot_price),
            prevWave: Number(day[prevIdx]?.smart_swing_wave ?? day[prevIdx]?.wave ?? 0),
            currWave: Number(day[pivotIdx]?.smart_swing_wave ?? day[pivotIdx]?.wave ?? 0),
            stopPrice: Number(op.stop_price),
            stopLabel: "Stop",
            stopPts: round(Math.abs(op.entry_price - op.stop_price)),
            targetPrice: op.target_price != null ? Number(op.target_price) : null,
            isOpen,
            isStopped,
            isProtected: !isOpen && !isStopped && pts > 0,
            status: isOpen ? "OPEN" : isStopped ? "STOP" : pts > 0 ? "PROTECTED" : "NEUTRAL",
            stopIdx: isStopped ? exitIdx : -1,
            stopTime: isStopped ? op.exit_time : "",
            exitReason: isOpen ? "aberta" : op.exit_reason,
            exitIdx,
            exitTime,
            exitPrice: exitPx,
            windowEndIdx: exitIdx,
            windowEndTime: exitTime,
            endedBy: isOpen ? "EM_OPERACAO" : (ENDED_BY[op.exit_reason] || "FECHAMENTO"),
            // Campos que o card usava para o "melhor ponto": agora são a saída real
            bestPx: exitPx,
            bestIdx: exitIdx,
            peakTime: exitTime,
            mfePts: round(pts),
            resultPts: round(pts),
            durationMin,
            isBest: false,
            catchup: Boolean(op.catchup),
            openedAt: op.opened_at,
        };
    });
    const excluded = excludedIds instanceof Set ? excludedIds : new Set(excludedIds || []);
    const active = signals.filter((s) => !excluded.has(s.id));
    const done = active.filter((s) => !s.isOpen);
    const best = done.reduce((b, s) => (s.resultPts > 0 && (!b || s.resultPts > b.resultPts) ? s : b), null);
    if (best) best.isBest = true;
    const net = round(done.reduce((a, s) => a + s.resultPts, 0));
    const gross = round(done.filter((s) => s.resultPts > 0).reduce((a, s) => a + s.resultPts, 0));
    const losses = round(-done.filter((s) => s.resultPts <= 0).reduce((a, s) => a + s.resultPts, 0));
    return {
        allSignals: signals,
        activeSignals: active,
        summary: {
            totalSignals: active.length,
            buyCount: active.filter((s) => s.isBull).length,
            sellCount: active.filter((s) => !s.isBull).length,
            winCount: done.filter((s) => s.resultPts > 0).length,
            lossCount: done.filter((s) => s.resultPts <= 0).length,
            stopCount: done.filter((s) => s.isStopped).length,
            neutralCount: active.length - done.length,
            openCount: active.length - done.length,
            bestSignal: best,
            grossMfePts: gross,
            totalStopPts: losses,
            netPts: net,
            totalMfePts: net,
            avgMfePts: done.length ? round(net / done.length) : 0,
            positiveCount: done.filter((s) => s.resultPts > 0).length,
            protectThresholdPts: 0,
        },
        exit,
        rebuilt: ledger?.source === "reconstruido",
    };
}

/** Descrição da regra da saída escolhida (para legenda e card). */
export function describeOpsRule(asset, exitKey) {
    const e = opsExitsFor(asset).find((x) => x.id === exitKey) || opsExitsFor(asset)[0];
    return `Regra: entrada no gatilho da divergência V3.2 (barra M5 fechada), uma operação por vez; ${e.rule}.`;
}

// R$ por ponto por contrato (B3): WIN R$ 0,20 · WDO R$ 10,00
export const BRL_PER_PT = { WIN: 0.2, WDO: 10.0 };

/**
 * Capital do dia a partir das operações do motor único (uma saída do registro). Encerradas valem `pts`; a aberta é
 * marcada no último fechamento. Pontos antes de custos, como o gráfico.
 * @returns {{rows: object[], points: {time: string, brl: number, pts: number, win: boolean|null}[], totalPts: number,
 *            totalBrl: number, profitFactor: number|null, maxDdBrl: number, count: number}}
 */
export function opsCapital(ops, bars, asset, contracts = 1) {
    const k = (BRL_PER_PT[asset] ?? BRL_PER_PT.WIN) * contracts;
    const last = (bars || []).filter((b) => b && b.time).slice(-1)[0];
    const rows = (ops || []).map((op) => {
        const open = op.status !== "ENCERRADA";
        const pts = open
            ? (last ? (Number(last.close) - Number(op.entry_price)) * (op.side > 0 ? 1 : -1) : 0)
            : Number(op.pts || 0);
        return {
            label: op.label, side: op.side > 0 ? 1 : -1, entryTime: op.entry_time, entryPrice: Number(op.entry_price),
            exitTime: open ? (last ? String(last.time).slice(0, 5) : op.entry_time) : op.exit_time,
            exitReason: open ? null : op.exit_reason, open, pts, brl: pts * k,
        };
    });
    const points = [{ time: "09:00", brl: 0, pts: 0, win: null }];
    let cum = 0;
    let peak = 0;
    let maxDd = 0;
    let gain = 0;
    let loss = 0;
    for (const r of rows) {
        cum += r.pts;
        if (!r.open) {
            if (r.pts >= 0) gain += r.pts;
            else loss += -r.pts;
        }
        peak = Math.max(peak, cum);
        maxDd = Math.max(maxDd, peak - cum);
        points.push({ time: r.exitTime, brl: cum * k, pts: cum, win: r.open ? null : r.pts >= 0 });
    }
    return {
        rows, points, totalPts: cum, totalBrl: cum * k,
        profitFactor: loss > 0 ? gain / loss : (gain > 0 ? null : 0), maxDdBrl: maxDd * k, count: rows.length,
    };
}

const hhmm = (t) => String(t || "").slice(0, 5);

/**
 * MFE e MAE de uma operação em pontos (máximo a favor e máximo contra, desde a entrada até a saída), medidos nas barras
 * M5. Na barra da saída por stop ou alvo o preço pode ter passado do nível depois que a operação fechou: ali o lado que
 * fechou fica limitado ao próprio stop ou alvo. Sem barras no intervalo, devolve null.
 */
export function opsExcursion(op, bars, lastTime = "") {
    const e = Number(op.entry_price);
    const side = op.side > 0 ? 1 : -1;
    const open = op.status !== "ENCERRADA";
    const t0 = hhmm(op.entry_time);
    const t1 = open ? hhmm(lastTime) : hhmm(op.exit_time);
    if (!(e > 0) || !t0 || !t1) return { mfe: null, mae: null };
    let mfe = 0;
    let mae = 0;
    let seen = false;
    for (const b of bars || []) {
        const t = hhmm(b?.time);
        const hi = Number(b?.high);
        const lo = Number(b?.low);
        if (!t || t < t0 || t > t1 || !(hi > 0) || !(lo > 0)) continue;
        seen = true;
        let fav = side > 0 ? hi - e : e - lo;
        let adv = side > 0 ? lo - e : e - hi;
        if (!open && t === t1) {
            if (op.exit_reason === "stop") adv = Math.max(adv, Number(op.pts));
            if (op.exit_reason === "alvo") fav = Math.min(fav, Number(op.pts));
        }
        mfe = Math.max(mfe, fav);
        mae = Math.min(mae, adv);
    }
    if (!seen) return { mfe: null, mae: null };
    if (!open) {
        mfe = Math.max(mfe, Number(op.pts) || 0);
        mae = Math.min(mae, Number(op.pts) || 0);
    }
    return { mfe, mae };
}

/**
 * Capital do dia com uma ou todas as estratégias do registro (pedido do Breno, 18/12/2026).
 * `choice`: "todas" ou o id da saída ("card_op", "fixo"). A curva soma na ordem em que as operações fecharam (a aberta
 * entra por último, no último fechamento); a lista vem pela ordem de horário pedida em `order` ("desc" = mais novas
 * primeiro). Cada linha traz a estratégia, o MFE e o MAE.
 */
export function opsCapitalDay(ledger, bars, asset, contracts = 1, choice = "todas", order = "desc") {
    const k = (BRL_PER_PT[asset] ?? BRL_PER_PT.WIN) * contracts;
    const list = (bars || []).filter((b) => b && b.time);
    const last = list.slice(-1)[0];
    const lastTime = last ? hhmm(last.time) : "";
    const exits = opsExitsFor(asset).filter((x) => choice === "todas" || x.id === choice);
    const rows = [];
    for (const ex of exits) {
        for (const op of ledger?.exits?.[ex.id]?.ops || []) {
            const open = op.status !== "ENCERRADA";
            const pts = open
                ? (last ? (Number(last.close) - Number(op.entry_price)) * (op.side > 0 ? 1 : -1) : 0)
                : Number(op.pts || 0);
            const { mfe, mae } = opsExcursion(op, list, lastTime);
            rows.push({
                key: `${ex.id}-${op.label}-${op.entry_time}`, exitId: ex.id, strategy: ex.label,
                label: op.label, side: op.side > 0 ? 1 : -1, entryTime: hhmm(op.entry_time), entryPrice: Number(op.entry_price),
                exitTime: open ? (lastTime || hhmm(op.entry_time)) : hhmm(op.exit_time), exitReason: open ? null : op.exit_reason,
                open, pts, brl: pts * k, mfe, mae,
            });
        }
    }
    // curva: na ordem de fechamento; aberta por último
    const byClose = [...rows].sort((a, b) => (a.open - b.open) || a.exitTime.localeCompare(b.exitTime)
        || a.entryTime.localeCompare(b.entryTime));
    const points = [{ time: "09:00", brl: 0, pts: 0, win: null }];
    let cum = 0;
    let peak = 0;
    let maxDd = 0;
    let gain = 0;
    let loss = 0;
    let wins = 0;
    let closed = 0;
    const byStrategy = {};
    for (const r of byClose) {
        cum += r.pts;
        if (!r.open) {
            closed += 1;
            if (r.pts > 0) wins += 1;
            if (r.pts >= 0) gain += r.pts;
            else loss += -r.pts;
        }
        peak = Math.max(peak, cum);
        maxDd = Math.max(maxDd, peak - cum);
        points.push({ time: r.exitTime, brl: cum * k, pts: cum, win: r.open ? null : r.pts >= 0 });
        const s = (byStrategy[r.exitId] ||= { label: r.strategy, pts: 0, brl: 0, count: 0 });
        s.pts += r.pts;
        s.brl += r.brl;
        s.count += 1;
    }
    const dir = order === "asc" ? 1 : -1;
    rows.sort((a, b) => dir * (a.entryTime.localeCompare(b.entryTime) || a.exitTime.localeCompare(b.exitTime)
        || a.exitId.localeCompare(b.exitId)));
    return {
        rows, points, totalPts: cum, totalBrl: cum * k,
        profitFactor: loss > 0 ? gain / loss : (gain > 0 ? null : 0), maxDdBrl: maxDd * k, count: rows.length,
        winRate: closed ? wins / closed : null, byStrategy,
    };
}
