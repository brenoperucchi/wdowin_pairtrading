// Estratégias 1 e 2 juntas no gráfico (Breno, 22/12/2026): ?saida= vazio | fixa | ambas.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { exitKeysFromParam, mergeLedgerExits, toggleExitParam } from "../src/utils/opsLedger.js";

test("parâmetro vira a lista de saídas, respeitando o ativo", () => {
    assert.deepEqual(exitKeysFromParam("", "WIN"), ["card_op"]);
    assert.deepEqual(exitKeysFromParam("fixa", "WIN"), ["fixo"]);
    assert.deepEqual(exitKeysFromParam("ambas", "WIN"), ["card_op", "fixo"]);
    assert.deepEqual(exitKeysFromParam("ambas", "WDO"), ["card_op"]);
    assert.deepEqual(exitKeysFromParam("fixa", "WDO"), ["card_op"]);
});

test("clicar soma ou tira; dá para ficar sem nenhuma", () => {
    assert.equal(toggleExitParam("", "WIN", "fixo"), "ambas");
    assert.equal(toggleExitParam("ambas", "WIN", "card_op"), "fixa");
    assert.equal(toggleExitParam("ambas", "WIN", "fixo"), "");
    assert.equal(toggleExitParam("", "WIN", "card_op"), "nenhuma");
    assert.equal(toggleExitParam("fixa", "WIN", "fixo"), "nenhuma");
    assert.equal(toggleExitParam("nenhuma", "WIN", "fixo"), "fixa");
    assert.equal(toggleExitParam("nenhuma", "WIN", "card_op"), "");
    assert.deepEqual(exitKeysFromParam("nenhuma", "WIN"), []);
});

test("as duas juntas: um marcador por entrada e etiqueta com a estratégia", () => {
    const op = { label: "C1", entry_time: "2026-12-22T10:20:00" };
    const ledger = { exits: { card_op: { ops: [op] }, fixo: { ops: [op] } } };
    const both = mergeLedgerExits(ledger, ["card_op", "fixo"], "WIN");
    assert.equal(both.ops.length, 2);
    assert.equal(both.entries, 1);
    assert.deepEqual(both.ops.map((o) => [o._tagLabel, o._dupEntry, o._key]), [["C1 E1", false, "card_op-C1"], ["C1 E2", true, "fixo-C1"]]);
    const one = mergeLedgerExits(ledger, ["fixo"], "WIN");
    assert.equal(one.ops[0]._tagLabel, "C1");
    assert.equal(mergeLedgerExits(null, ["card_op"], "WIN"), null);
    assert.equal(mergeLedgerExits(ledger, [], "WIN"), null);
});

test("barra numa linha só, sem o seletor M5/M1", () => {
    const panel = fs.readFileSync(new URL("../src/components/IntradayCompassPanel.jsx", import.meta.url), "utf8");
    assert.match(panel, /const SHOW_TF_SWITCH = false;/);
    assert.match(panel, /data-testid="ops-strategy"\s+style=\{\{ marginLeft: "auto", order: 99 \}\}/);
});
