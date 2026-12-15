import test from "node:test";
import assert from "node:assert/strict";
import { captionBody, finalCaption, placeClosing, DISCLAIMER } from "../src/utils/marketingCaption.js";

const RAW = "Magic Walls — Resumo do pregão · Mini-Índice (WIN) (Qui, 26/11/2026)\n\n• #1 · 11:35 · X Venda (175.105) → +1.325 pts\n\nTotal: 1 sinais.";

test("captionBody devolve o corpo sem os avisos fixos (fim do dia)", () => {
    const full = finalCaption(RAW, "end_of_day", "WIN");
    assert.ok(full.includes(DISCLAIMER) && full.includes("#MagicWalls"));
    assert.equal(captionBody(full), RAW);
});

test("finalCaption(captionBody(x)) reproduz x: sem aviso duplicado", () => {
    const full = finalCaption(RAW, "end_of_day", "WDO");
    assert.equal(finalCaption(captionBody(full), "end_of_day", "WDO"), full);
    assert.equal(full.split(DISCLAIMER).length - 1, 1);
});

test("captionBody tira o aviso com emoji do painel e aceita texto sem aviso", () => {
    assert.equal(captionBody(`${RAW}\n⚠️ Conteúdo educacional. Sem recomendação de investimento.`), RAW);
    assert.equal(captionBody(RAW), RAW);
    assert.equal(captionBody(""), "");
    assert.equal(captionBody(null), "");
});

test("legenda de outro tipo (manhã) também volta ao corpo", () => {
    const full = finalCaption("Walls de hoje no WIN.", "morning", "WIN");
    assert.equal(captionBody(full), "Walls de hoje no WIN.");
});

const STUDY = "Estudo quantitativo de caráter estritamente educacional. Não constitui recomendação de investimento.";
const CLOSE = "Abra o painel e veja cada sinal. 👀";

test("placeClosing põe o fechamento antes do aviso 'Estudo quantitativo'", () => {
    const b = `Gancho.\n\nResumo\n@magicwallsb3\n\n${STUDY}`;
    const out = placeClosing(`${b}\n\n${CLOSE}`, CLOSE);
    assert.equal(out, `Gancho.\n\nResumo\n@magicwallsb3\n\n${CLOSE}\n\n${STUDY}`);
});

test("placeClosing não mexe quando não há aviso no texto ou o fechamento não está no fim", () => {
    const semAviso = `Gancho.\n\nResumo\n\n${CLOSE}`;
    assert.equal(placeClosing(semAviso, CLOSE), semAviso);
    const outro = `Gancho.\n\n${STUDY}\n\nOutro final`;
    assert.equal(placeClosing(outro, CLOSE), outro);
    assert.equal(placeClosing(outro, ""), outro);
});

test("finalCaption tira o parágrafo 'Estudo quantitativo' do painel e mantém um só aviso educacional", () => {
    const raw = `Gancho.\n\nResumo\n@magicwallsb3\n\n${STUDY}`;
    const full = finalCaption(raw, "end_of_day", "WIN");
    assert.ok(!full.includes("Estudo quantitativo"));
    assert.equal(full.split(DISCLAIMER).length - 1, 1);
    assert.ok(full.includes("@magicwallsb3\n\nEste resumo mostra"));
});

test("placeClosing e finalCaption juntos: fechamento depois da divulgação, sem aviso repetido", () => {
    const raw = `Gancho.\n\nResumo\n@magicwallsb3\n\n${STUDY}`;
    const full = finalCaption(placeClosing(`${raw}\n\n${CLOSE}`, CLOSE), "end_of_day", "WIN");
    assert.ok(full.includes(`@magicwallsb3\n\n${CLOSE}\n\nEste resumo mostra`));
    assert.ok(!full.includes("Estudo quantitativo"));
});

test("configureNotices troca os avisos fixos e recusa aviso educacional sem a frase exigida", async () => {
    const { configureNotices } = await import("../src/utils/marketingCaption.js");
    try {
        configureNotices({ result_notice: "Aviso novo.", past_notice: "Passado novo.", disclaimer: `${DISCLAIMER} Extra.` });
        const full = finalCaption("Corpo", "end_of_day", "WIN");
        assert.ok(full.includes("Aviso novo.") && full.includes(`${DISCLAIMER} Extra. Passado novo.`));
        configureNotices({ disclaimer: "Sem a frase exigida." });
        assert.ok(finalCaption("Corpo", "end_of_day", "WIN").includes(DISCLAIMER));
    } finally {
        configureNotices({});
    }
});
