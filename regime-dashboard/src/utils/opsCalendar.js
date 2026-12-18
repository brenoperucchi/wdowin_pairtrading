// Calendário das operações do motor único (pedido do Breno, 18/12/2026): o registro de cada pregão (core/div_ops_ledger.py),
// resumido pelo publicador e servido em GET /api/compass/operacoes/calendario. São as mesmas operações que o gráfico
// desenha na Estratégia 1 e 2; aqui só se converte para o formato da tela do calendário (LiveTradingCalendar).
import { BRL_PER_PT, EXIT_REASON_TXT, opsExitsFor } from "./opsLedger.js";

// Custo B3 por contrato, o mesmo do motor (10 pts no WIN = R$ 2; 0,5 pt no WDO = R$ 5)
export const OPS_CAL_COST_BRL = { WIN: 2.0, WDO: 5.0 };

/** Escolha de estratégia do calendário: "card_op" (Estratégia 1), "fixo" (Estratégia 2) ou "both" (as duas somadas). */
export const OPS_CAL_CHOICES = [["card_op", "Estratégia 1"], ["fixo", "Estratégia 2"], ["both", "As duas"]];

/**
 * Operações do calendário no formato da tela.
 * @returns {{closed: object[], open: object[], liveStart: string}}
 */
export function opsCalendarTrades(cal, { exits = "card_op", winCtr = 1, wdoCtr = 1 } = {}) {
    const closed = [];
    const open = [];
    let liveStart = "";
    if (!cal?.ok || !Array.isArray(cal.days)) return { closed, open, liveStart };
    for (const day of cal.days) {
        for (const asset of ["WIN", "WDO"]) {
            const rec = day?.[asset];
            if (!rec?.exits) continue;
            const isLive = rec.source === "ao_vivo";
            if (isLive && (!liveStart || day.date < liveStart)) liveStart = day.date;
            const mult = asset === "WIN" ? winCtr : wdoCtr;
            for (const ex of opsExitsFor(asset)) {
                if (exits !== "both" && ex.id !== exits) continue;
                (rec.exits[ex.id] || []).forEach((op, i) => {
                    const pts = Number(op.pts || 0);
                    const gross = pts * BRL_PER_PT[asset] * mult;
                    const t = {
                        id: `${day.date}-${asset}-${ex.id}-${op.label}-${i}`,
                        strategy_id: `${asset}_${ex.id}`,
                        date: day.date,
                        is_live: isLive,
                        robot: `${asset} ${ex.label}`,
                        name: ex.rule,
                        asset,
                        side: Number(op.side) > 0 ? 1 : -1,
                        lots: mult,
                        t_in: op.entry_time || "",
                        t_out: op.exit_time || "",
                        px_in: op.entry_price,
                        px_out: op.exit_price,
                        pts,
                        reason: EXIT_REASON_TXT[op.exit_reason] || op.exit_reason || "",
                        pnl: gross,
                        pnl_est_cost: gross - OPS_CAL_COST_BRL[asset] * mult,
                    };
                    if (op.status === "ENCERRADA") {
                        closed.push(t);
                        return;
                    }
                    // aberta: marcada no último preço que o publicador viu (mesma conta do gráfico e da aba Negociações)
                    const last = Number(rec.last_close);
                    const entry = Number(op.entry_price);
                    const fpts = last > 0 && entry > 0 ? (last - entry) * (Number(op.side) > 0 ? 1 : -1) : 0;
                    const fGross = fpts * BRL_PER_PT[asset] * mult;
                    open.push({
                        ...t, pts: fpts, pnl: fGross, pnl_est_cost: fGross - OPS_CAL_COST_BRL[asset] * mult,
                        t_out: rec.last_time || "", px_out: last > 0 ? last : null, reason: "em operação",
                    });
                });
            }
        }
    }
    return { closed, open, liveStart };
}
