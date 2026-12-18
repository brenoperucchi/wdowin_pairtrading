import test from "node:test";
import assert from "node:assert/strict";
import { anchorMiddle } from "../src/utils/anchorMiddle.js";

// Aba "Negociações" presa ao gráfico (18/12/2026): em monitor alto o meio da janela ficava abaixo do gráfico.
test("monitor alto: a aba fica no meio do gráfico, não no meio da janela", () => {
    const rect = { top: 120, bottom: 680, height: 560 };
    assert.equal(anchorMiddle(rect, 2160), 400);
});

test("gráfico cortado pela janela: meio da parte visível", () => {
    assert.equal(anchorMiddle({ top: -200, bottom: 400, height: 600 }, 900), 200);
    assert.equal(anchorMiddle({ top: 500, bottom: 1300, height: 800 }, 900), 700);
});

test("quase fora da tela: acompanha o meio do gráfico", () => {
    assert.equal(anchorMiddle({ top: -560, bottom: 40, height: 600 }, 900), -260);
});

test("sem gráfico medido: null (a aba volta ao meio da janela)", () => {
    assert.equal(anchorMiddle(null, 900), null);
    assert.equal(anchorMiddle({ top: 0, bottom: 0, height: 0 }, 900), null);
});
