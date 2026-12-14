import test from "node:test";
import assert from "node:assert/strict";
import { canUseFeature, terminalMode } from "../src/utils/terminalMode.js";

// Build de produção: modo manual forçado (VITE_MANUAL_ONLY) e Walls & Fluxo forçado.
const prod = { manualOnly: true, forceWallsFlow: true, saas: true, route: "", port: "" };
const run = (access, extra = {}) => terminalMode({ ...prod, user: { plan: "x", access }, ...extra });

test("com ao menos um recurso do terminal, o painel abre no terminal, mesmo no build de produção", () => {
    for (const a of [["cockpit"], ["xray"], ["stat_arb"], ["cockpit", "xray", "stat_arb", "radar", "matador"]]) {
        assert.deepEqual(run(a), { manual: false, wallsFlow: false, fullUser: true }, a.join());
    }
});

test("sem recurso do terminal (só radar, só matador ou nada) fica no modo manual", () => {
    for (const a of [[], ["radar"], ["matador"], ["radar", "matador"]]) {
        const r = run(a);
        assert.equal(r.manual, true, a.join());
        assert.equal(r.wallsFlow, true, a.join());
    }
});

test("o caminho /manual é sempre o modo manual, até para quem tem tudo", () => {
    assert.equal(run(["cockpit"], { route: "manual" }).manual, true);
});

test("sem a lista (API antiga) vale a regra por plano de antes", () => {
    const local = { ...prod, manualOnly: false, forceWallsFlow: false };
    assert.equal(terminalMode({ ...local, user: { plan: "core" } }).manual, true);
    assert.equal(terminalMode({ ...local, user: { plan: "trial" } }).manual, true);
    assert.equal(terminalMode({ ...local, user: { plan: "pro" } }).manual, false);
});

test("sem login SaaS a lista é ignorada", () => {
    const r = terminalMode({ ...prod, saas: false, user: { access: ["cockpit"] } });
    assert.equal(r.fullUser, false);
    assert.equal(r.manual, true);
});

test("canUseFeature: com a lista só o que está nela; sem a lista, sem bloqueio", () => {
    const u = { access: ["radar"] };
    assert.equal(canUseFeature({ saas: true, user: u }, "radar"), true);
    assert.equal(canUseFeature({ saas: true, user: u }, "matador"), false);
    assert.equal(canUseFeature({ saas: true, user: { plan: "pro" } }, "matador"), true);
    assert.equal(canUseFeature({ saas: false, user: u }, "matador"), true);
});
