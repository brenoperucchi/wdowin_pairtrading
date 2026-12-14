import test from "node:test";
import assert from "node:assert/strict";
import { fmtAge, fmtKb, fmtMs, overallVerdict, toneFor, verdictView } from "../src/admin/perfLogic.js";

test("fmtMs e fmtKb em português, com traço para vazio", () => {
    assert.equal(fmtMs(340), "340 ms");
    assert.equal(fmtMs(2740), "2,7 s");
    assert.equal(fmtMs(0), "—");
    assert.equal(fmtKb(703), "703 KB");
    assert.equal(fmtKb(1126), "1,1 MB");
});

test("toneFor usa os limiares do servidor", () => {
    assert.equal(toneFor(3000, 5000, 9000), "ok");
    assert.equal(toneFor(6000, 5000, 9000), "warn");
    assert.equal(toneFor(9500, 5000, 9000), "neg");
    assert.equal(toneFor(0, 5000), "muted");
});

test("fmtAge", () => {
    assert.equal(fmtAge(12), "há 12 s");
    assert.equal(fmtAge(300), "há 5 min");
    assert.equal(fmtAge(7200), "há 2 h");
});

test("veredito desconhecido cai em sem dados; o geral mostra o pior caso", () => {
    assert.equal(verdictView("xyz").label, "Sem dados");
    assert.equal(overallVerdict([{ verdict: "ok" }, { verdict: "rede_api" }]), "rede_api");
    assert.equal(overallVerdict([]), "sem_dados");
});
