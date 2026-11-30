// Lógica pura da tela de Publicações: junção de posts e mídias da Meta, filtros, totais e ações.
import test from "node:test";
import assert from "node:assert/strict";
import {
    PAGE_SIZE, buildRows, captionPreview, eventDetail, eventLabel, explainSyncError, filterRows, formatCount, inferAsset, matchesFilters, metricValue, pageSlice,
    readAsset, readPage, readSource, readStatus, rowActions, studioLink, summarize, syncSummary,
} from "../src/marketing/publicationsLogic.js";

const post = (o) => ({ id: "p1", kind: "end_of_day", asset: "WIN", ref_date: "2026-11-26", status: "published", caption: "WIN", created_at: "2026-11-26T20:00:00+00:00", published_at: "2026-11-26T21:00:00+00:00", remote: null, ...o });
const remote = (o) => ({ external_id: "m1", caption: "Resumo (WDO)", posted_at: "2026-11-19T21:00:00+0000", permalink: "https://instagram.com/p/m1", metrics: {}, like_count: 3, comments_count: 1, missing: false, ...o });

test("URL com valor desconhecido volta ao padrão", () => {
    assert.equal(readStatus("open"), "open");
    assert.equal(readStatus("<x>"), "all");
    assert.equal(readSource("external"), "external");
    assert.equal(readSource(""), "all");
    assert.equal(readAsset("wdo"), "WDO");
    assert.equal(readAsset("PETR4"), "all");
    for (const bad of ["0", "-1", "x", "", null]) assert.equal(readPage(bad), 1, String(bad));
});

test("posts do sistema e mídias de fora entram juntos, da mais nova para a mais antiga", () => {
    const rows = buildRows([post({ id: "a" }), post({ id: "b", published_at: "2026-11-27T21:00:00+00:00" })], [remote()]);
    assert.deepEqual(rows.map((r) => r.id), ["b", "a", "m1"]);
    assert.equal(rows[2].source, "external");
});

test("o ativo de uma mídia de fora vem da legenda", () => {
    assert.equal(inferAsset("Resumo do pregão (WDO)"), "WDO");
    assert.equal(inferAsset("sem ativo"), "");
    assert.equal(inferAsset(null), "");
    assert.equal(buildRows([], [remote()])[0].asset, "WDO");
});

test("mídia que sumiu da Meta aparece como removida, mesmo sendo nosso post publicado", () => {
    const [row] = buildRows([post({ remote: remote({ missing: true }) })], []);
    assert.equal(row.status, "removed");
    assert.equal(matchesFilters(row, { status: "published" }), false);
    assert.equal(matchesFilters(row, { status: "removed" }), true);
});

test("métricas: usa insights e, sem eles, curtidas e comentários da própria mídia", () => {
    const withInsights = buildRows([post({ remote: remote({ metrics: { views: 150, likes: 9 } }) })], [])[0];
    assert.equal(metricValue(withInsights, "views"), 150);
    assert.equal(metricValue(withInsights, "likes"), 9);
    const bare = buildRows([post({ remote: remote() })], [])[0];
    assert.equal(metricValue(bare, "views"), null);
    assert.equal(metricValue(bare, "likes"), 3);
    assert.equal(metricValue(bare, "comments"), 1);
    assert.equal(metricValue(buildRows([post()], [])[0], "likes"), null);
});

test("filtros por situação, origem e ativo", () => {
    const rows = buildRows([
        post({ id: "pub" }),
        post({ id: "draft", status: "draft", asset: "WDO", published_at: "", ref_date: "2026-11-28" }),
        post({ id: "rej", status: "rejected", published_at: "", ref_date: "2026-11-24" }),
    ], [remote()]);
    const ids = (f) => filterRows(rows, f).map((r) => r.id).sort();
    assert.deepEqual(ids({ status: "open" }), ["draft"]);
    assert.deepEqual(ids({ status: "published" }), ["m1", "pub"]);
    assert.deepEqual(ids({ status: "closed" }), ["rej"]);
    assert.deepEqual(ids({ source: "external" }), ["m1"]);
    assert.deepEqual(ids({ asset: "WDO" }), ["draft", "m1"]);
    assert.deepEqual(ids({ status: "published", source: "system", asset: "WIN" }), ["pub"]);
});

test("totais contam só o que está no ar e ignoram as removidas", () => {
    const rows = buildRows([
        post({ id: "a", remote: remote({ external_id: "x", metrics: { views: 100, reach: 80, likes: 5, comments: 2, saved: 1, shares: 1 } }) }),
        post({ id: "b", remote: remote({ external_id: "y", missing: true, metrics: { views: 999, reach: 999 } }) }),
        post({ id: "c", status: "draft", published_at: "" }),
    ], [remote({ metrics: { views: 50, reach: 40 } })]);
    const s = summarize(rows);
    assert.equal(s.published, 2);
    assert.equal(s.views, 150);
    assert.equal(s.reach, 120);
    assert.equal(s.interactions, 9 + 3 + 1);
    assert.equal(s.open, 1);
    assert.equal(s.removed, 1);
    assert.equal(s.withMetrics, 2);
});

test("paginação nunca passa do fim nem fica abaixo de 1", () => {
    const rows = Array.from({ length: PAGE_SIZE + 3 }, (_, i) => ({ key: i }));
    assert.equal(pageSlice(rows, 1).items.length, PAGE_SIZE);
    assert.equal(pageSlice(rows, 2).items.length, 3);
    assert.equal(pageSlice(rows, 99).page, 2);
    assert.equal(pageSlice(rows, 0).page, 1);
    assert.equal(pageSlice([], 1).pages, 1);
});

test("ações seguem a regra do servidor: publicado não apaga, aprovado sai da fila antes", () => {
    const mk = (status, extra = {}) => rowActions(buildRows([post({ status, ...extra })], [])[0]);
    assert.equal(mk("draft").remove, true);
    assert.equal(mk("rejected").remove, true);
    assert.equal(mk("failed").remove, true);
    assert.equal(mk("approved").remove, false);
    assert.equal(mk("approved").withdraw, true);
    assert.match(mk("approved").removeBlockedReason, /fila/);
    assert.equal(mk("published").remove, false);
    assert.equal(mk("published", { external_id: "m1" }).removeOnInstagram, true);
    assert.equal(mk("published", { external_id: "" }).removeOnInstagram, false);
    assert.match(mk("published", { external_id: "" }).removeBlockedReason, /app do Instagram/);
    assert.equal(mk("published", { external_id: "m1", remote: remote({ missing: true }) }).removeOnInstagram, false);
    assert.equal(mk("draft").removeOnInstagram, false);
    assert.equal(mk("approved").removeOnInstagram, false);
    assert.match(mk("publishing").removeBlockedReason, /publicada agora/);
    assert.equal(mk("draft").withdraw, false);
    assert.equal(mk("published", { remote: remote() }).openInstagram, true);
    assert.equal(mk("published", { remote: remote({ missing: true }) }).openInstagram, false);
    assert.equal(rowActions(buildRows([], [remote()])[0]).remove, false);
});

test("link do estúdio só para o post de fim do dia de WIN/WDO", () => {
    assert.equal(studioLink(buildRows([post({ id: "z" })], [])[0]), "/admin/marketing/create?tab=win&date=2026-11-26&post=z");
    assert.equal(studioLink(buildRows([post({ kind: "other" })], [])[0]), "");
    assert.equal(studioLink(buildRows([], [remote()])[0]), "");
});

test("erro da Meta em palavras claras", () => {
    assert.match(explainSyncError("OAuthException 10: (#10) Application does not have permission"), /permissão/);
    assert.match(explainSyncError("META_PERMISSION"), /renovar o token/);
    assert.match(explainSyncError("NOT_CONFIGURED"), /não está configurado/);
    assert.equal(explainSyncError("falha de rede"), "falha de rede");
    assert.ok(explainSyncError("").length > 5);
});

test("contagem em pt-BR; vazio vira traço", () => {
    assert.equal(formatCount(null), "—");
    assert.equal(formatCount(undefined), "—");
    assert.equal(formatCount(1234), (1234).toLocaleString("pt-BR"));
    assert.equal(formatCount(0), "0");
});

test("prévia da legenda: primeira linha não vazia, cortada com reticências", () => {
    assert.equal(captionPreview("\n\n  Resumo do dia  \nsegunda linha"), "Resumo do dia");
    assert.equal(captionPreview(null), "");
    const long = "x".repeat(200);
    const out = captionPreview(long, 20);
    assert.equal(out.length, 20);
    assert.ok(out.endsWith("…"));
    assert.equal(captionPreview("curta", 20), "curta");
});

test("resultado da atualização em uma frase, com singular e plural", () => {
    assert.equal(syncSummary({ synced: 12, with_metrics: 10, removed_on_instagram: 2 }), "12 publicações lidas, 10 com métricas, 2 removidas no Instagram");
    assert.equal(syncSummary({ synced: 1, with_metrics: 0, removed_on_instagram: 1 }), "1 publicação lida, 0 com métricas, 1 removida no Instagram");
    assert.equal(syncSummary(null), "0 publicações lidas, 0 com métricas, 0 removidas no Instagram");
});

test("registro do post: ação em português e detalhe só quando há erro ou motivo", () => {
    assert.equal(eventLabel("withdrawn"), "Tirado da fila");
    assert.equal(eventLabel("algo_novo"), "algo_novo");
    assert.equal(eventDetail('{"code":"X","error":"Token vencido"}'), "Token vencido");
    assert.equal(eventDetail({ why: "card mudou" }), "card mudou");
    assert.equal(eventDetail("{}"), "");
    assert.equal(eventDetail("texto solto"), "texto solto");
    assert.equal(eventDetail(null), "");
});
