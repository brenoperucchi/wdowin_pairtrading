import test from "node:test";
import assert from "node:assert/strict";
import { WORKSPACE_TABS, WORKSPACE_TAB_FROM_URL, WORKSPACE_TAB_TO_URL } from "../src/utils/workspaceTabs.js";

test("toda aba do terminal tem valor na URL e volta para a mesma aba", () => {
    for (const t of WORKSPACE_TABS) {
        assert.ok(WORKSPACE_TAB_TO_URL[t.id], `aba ${t.id} sem valor na URL: o clique não mudaria nada`);
        assert.equal(WORKSPACE_TAB_FROM_URL[WORKSPACE_TAB_TO_URL[t.id]], t.id);
    }
});

test("Radar Opções existe e vai para ?tab=radar-opcoes", () => {
    assert.equal(WORKSPACE_TAB_TO_URL.OPTIONS_RADAR, "radar-opcoes");
    assert.equal(WORKSPACE_TAB_FROM_URL["radar-opcoes"], "OPTIONS_RADAR");
});

test("valores da URL não se repetem", () => {
    const urls = WORKSPACE_TABS.map((t) => t.url);
    assert.equal(new Set(urls).size, urls.length);
});

test("toda aba do terminal indica o recurso do plano que a libera", () => {
    assert.deepEqual(WORKSPACE_TABS.map((t) => t.feature), ["cockpit", "xray", "stat_arb", "radar"]);
});
