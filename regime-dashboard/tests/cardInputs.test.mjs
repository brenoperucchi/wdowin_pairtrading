// Entradas do card: barras, walls e operações do motor único (registro do snapshot ou POST /api/compass/operacoes).
import test from "node:test";
import assert from "node:assert/strict";
import { extractCardBase, loadCardInputs } from "../src/marketing/studio/cardInputs.js";
import { exitKeyFromParam, ledgerFromPayload } from "../src/utils/opsLedger.js";

const bars6 = Array.from({ length: 6 }, (_, i) => ({ time: `09:${10 + i}`, open: 1, high: 2, low: 0, close: 1 }));
const LED = { date: "2026-12-16", source: "ao_vivo", exits: { card_op: { ops: [] } } };

test("extractCardBase tira o dia anterior e filtra as estratégias do painel", () => {
    const base = extractCardBase({
        session_date: "2026-11-26T00:00",
        all_walls: [{ type: "Wall", price: 1 }],
        caminho_a: {
            m5_dealer_vs_flow_series: [{ time: "09:00", is_prev_day: true }, { time: "09:05" }, { is_prev_day: false }],
            signals_log: [{ strategy_id: "SYM_DIV_WIN" }, { strategy_id: "EST_04" }],
        },
    }, "WIN");
    assert.equal(base.bars.length, 1);
    assert.equal(base.sessionDate, "2026-11-26");
    assert.deepEqual(base.signalsLog.map((s) => s.strategy_id), ["SYM_DIV_WIN"]);
});

test("sem barras suficientes devolve vazio sem chamar o motor", async () => {
    let calls = 0;
    const r = await loadCardInputs({ etapa1: { WIN: { caminho_a: { m5_dealer_vs_flow_series: [{ time: "09:00" }] } } }, asset: "WIN", fetchOps: async () => { calls += 1; return {}; } });
    assert.equal(r.status, "sem_barras");
    assert.equal(calls, 0);
});

test("registro gravado no snapshot dispensa o motor; sem ele, o servidor roda o mesmo motor", async () => {
    let calls = 0;
    const etapa1 = (led) => ({ selected_date: "2026-12-16", WIN: { session_date: "2026-12-16", caminho_a: { m5_dealer_vs_flow_series: bars6, ops_ledger: led } } });
    const a = await loadCardInputs({ etapa1: etapa1(LED), asset: "WIN", fetchOps: async () => { calls += 1; return {}; } });
    assert.equal(calls, 0);
    assert.equal(a.status, "registro");
    assert.equal(a.ledger, LED);
    const b = await loadCardInputs({ etapa1: etapa1(null), asset: "WIN", fetchOps: async (body) => { calls += 1; assert.equal(body.date, "2026-12-16"); return { ok: true, ledger: LED }; } });
    assert.equal(calls, 1);
    assert.equal(b.status, "motor");
});

test("registro de outro pregão não é usado", () => {
    assert.equal(ledgerFromPayload({ caminho_a: { ops_ledger: LED } }, "2026-12-17"), null);
    assert.equal(ledgerFromPayload({ caminho_a: { ops_ledger: LED } }, "2026-12-16"), LED);
});

test("falha de rede tenta duas vezes e acaba em erro_motor sem quebrar", async () => {
    let calls = 0;
    const r = await loadCardInputs({ etapa1: { WIN: { caminho_a: { m5_dealer_vs_flow_series: bars6 } } }, asset: "WIN", fetchOps: async () => { calls += 1; throw new Error("rede"); } });
    assert.equal(calls, 2);
    assert.equal(r.status, "erro_motor");
    assert.equal(r.ledger, null);
});

test("saída da URL: WIN aceita a fixa; WDO só tem a do card", () => {
    assert.equal(exitKeyFromParam("", "WIN"), "card_op");
    assert.equal(exitKeyFromParam("fixa", "WIN"), "fixo");
    assert.equal(exitKeyFromParam("fixa", "WDO"), "card_op");
});
