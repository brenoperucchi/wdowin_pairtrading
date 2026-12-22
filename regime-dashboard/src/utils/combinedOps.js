import { opsCapitalDay } from "./opsLedger.js";

/**
 * Carteira combinada do dia na visão dupla (visual do card do Miqueias, 22/12/2026), só com o registro congelado:
 * WIN Estratégias 1 e 2 + WDO Estratégia 1, 1 contrato cada. Abertas entram pelo último preço e ficam por último.
 */
export function combinedOpsDay(winLedger, wdoLedger, winBars, wdoBars) {
    const win = opsCapitalDay(winLedger, winBars || [], "WIN", 1, "todas");
    const wdo = opsCapitalDay(wdoLedger, wdoBars || [], "WDO", 1, "todas");
    const rows = [...win.rows.map((r) => ({ ...r, asset: "WIN" })), ...wdo.rows.map((r) => ({ ...r, asset: "WDO" }))]
        .sort((a, b) => (a.open - b.open) || a.exitTime.localeCompare(b.exitTime) || a.entryTime.localeCompare(b.entryTime));
    const points = [{ time: "09:00", brl: 0, asset: null }];
    let cum = 0;
    let peak = 0;
    let maxDd = 0;
    let gain = 0;
    let loss = 0;
    for (const r of rows) {
        cum += r.brl;
        if (!r.open) {
            if (r.brl >= 0) gain += r.brl;
            else loss += -r.brl;
        }
        peak = Math.max(peak, cum);
        maxDd = Math.max(maxDd, peak - cum);
        points.push({ time: r.exitTime, brl: cum, asset: r.asset, open: r.open, label: `${r.label} ${r.strategy}` });
    }
    return {
        winBrl: win.totalBrl, wdoBrl: wdo.totalBrl, totalBrl: cum, count: rows.length, open: rows.filter((r) => r.open).length,
        profitFactor: loss > 0 ? gain / loss : null, maxDdBrl: maxDd, points,
    };
}

