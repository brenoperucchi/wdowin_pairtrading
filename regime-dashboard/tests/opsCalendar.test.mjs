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

// Operação aberta entra no calendário marcada no último preço que o publicador viu (18/12/2026: o dia mostrava R$ 19
// porque a C2 aberta valia zero, além de somar o WDO e descontar custo).
test("aberta é marcada no último preço do pregão", () => {
    const cal = { ok: true, days: [{ date: "2026-12-18", WIN: { source: "ao_vivo", last_close: 168000, last_time: "17:45",
        exits: { card_op: [{ label: "V1", side: -1, status: "ENCERRADA", entry_price: 166965, pts: 155, entry_time: "11:40", exit_time: "11:50" },
            { label: "C2", side: 1, status: "EM_OPERACAO", entry_price: 166830, entry_time: "12:05" }], fixo: [] } } }] };
    const r = opsCalendarTrades(cal, { exits: "both", winCtr: 1, wdoCtr: 1 });
    assert.equal(r.closed.length, 1);
    assert.equal(r.open.length, 1);
    assert.equal(r.open[0].pts, 1170);
    assert.equal(r.open[0].pnl, 234);
    assert.equal(r.open[0].t_out, "17:45");
    const sem = opsCalendarTrades({ ok: true, days: [{ date: "2026-12-18", WIN: { exits: { card_op: [{ label: "C2", side: 1, status: "EM_OPERACAO", entry_price: 166830 }] } } }] });
    assert.equal(sem.open[0].pnl, 0);
});
