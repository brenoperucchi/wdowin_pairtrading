// Issue #5 do Miqueias: o botão "Hist + linha" não tinha efeito porque o subpainel ficava preso em SWING_DIVERGENCIA.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { flowViewLabel, nextFlowView } from "../src/utils/flowView.js";

test("o botão percorre fluxo com operações e os três modos da janela de fluxo", () => {
    let st = { flowSubMode: "SWING_DIVERGENCIA", smWinVisualMode: "HIST_LINE" };
    const seen = [];
    for (let i = 0; i < 5; i += 1) {
        seen.push(flowViewLabel(st.flowSubMode, st.smWinVisualMode));
        st = nextFlowView(st.flowSubMode, st.smWinVisualMode);
    }
    assert.deepEqual(seen, ["Fluxo + operações", "Hist + linha", "Linha", "Histograma", "Fluxo + operações"]);
});

test("o painel liga o botão ao modo do subpainel (setFlowSubMode)", () => {
    const src = fs.readFileSync(new URL("../src/components/IntradayCompassPanel.jsx", import.meta.url), "utf8");
    assert.match(src, /nextFlowView\(flowSubMode, smWinVisualMode\)/);
    assert.match(src, /setFlowSubMode\(nx\.flowSubMode\)/);
});
