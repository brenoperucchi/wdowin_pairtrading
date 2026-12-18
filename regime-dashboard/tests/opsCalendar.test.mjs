import test from "node:test";
import assert from "node:assert/strict";
import { opsCalendarTrades } from "../src/utils/opsCalendar.js";

// Calendário das operações do motor único (18/12/2026): mesmas operações da Estratégia 1 e 2 do gráfico.
const CAL = {
    ok: true,
    days: [
        {
            date: "2026-12-17",
            WIN: { source: "reconstruido", exits: {
                card_op: [{ label: "V1", side: -1, entry_time: "11:40", exit_time: "11:50", pts: 155, status: "ENCERRADA", exit_reason: "oposto" }],
                fixo: [{ label: "V1", side: -1, entry_time: "11:40", exit_time: "12:20", pts: 240, status: "ENCERRADA", exit_reason: "alvo" }],
            } },
            WDO: { source: "reconstruido", exits: {
                card_op: [{ label: "C1", side: 1, entry_time: "10:05", exit_time: "10:30", pts: -3.5, status: "ENCERRADA", exit_reason: "stop" }],
            } },
        },
        {
            date: "2026-12-18",
            WIN: { source: "ao_vivo", exits: {
                card_op: [{ label: "C2", side: 1, entry_time: "12:05", pts: 0, status: "EM_OPERACAO" }],
                fixo: [],
            } },
        },
    ],
};

test("Estratégia 1: WIN em R$ 0,20/pt e WDO em R$ 10/pt, custo B3 por contrato", () => {
    const { closed, open, liveStart } = opsCalendarTrades(CAL, { exits: "card_op" });
    assert.equal(closed.length, 2);
    const win = closed.find((t) => t.asset === "WIN");
    assert.equal(win.pnl, 31);
    assert.equal(win.pnl_est_cost, 29);
    assert.equal(win.robot, "WIN Estratégia 1");
    assert.equal(win.reason, "sinal oposto");
    const wdo = closed.find((t) => t.asset === "WDO");
    assert.equal(wdo.pnl, -35);
    assert.equal(wdo.pnl_est_cost, -40);
    assert.equal(open.length, 1);
    assert.equal(open[0].robot, "WIN Estratégia 1");
    assert.equal(liveStart, "2026-12-18");
});

test("Estratégia 2 só existe no WIN; 'as duas' soma as duas saídas", () => {
    const e2 = opsCalendarTrades(CAL, { exits: "fixo" }).closed;
    assert.deepEqual(e2.map((t) => [t.asset, t.pts]), [["WIN", 240]]);
    const both = opsCalendarTrades(CAL, { exits: "both", winCtr: 2 }).closed;
    assert.equal(both.length, 3);
    assert.equal(both.filter((t) => t.asset === "WIN").reduce((s, t) => s + t.pnl, 0), (155 + 240) * 0.2 * 2);
});

test("sem calendário publicado: nada (a tela mostra o aviso)", () => {
    assert.deepEqual(opsCalendarTrades(null), { closed: [], open: [], liveStart: "" });
    assert.deepEqual(opsCalendarTrades({ ok: false }), { closed: [], open: [], liveStart: "" });
});
