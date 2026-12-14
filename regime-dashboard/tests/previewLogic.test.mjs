import test from "node:test";
import assert from "node:assert/strict";
import { PREVIEW_TABS, previewAsset, previewFileName, readPreviewDate, readPreviewFormat, readPreviewTab } from "../src/admin/previewLogic.js";

test("abas da Visualização: índice, dólar e vídeo; valor estranho na URL cai em WIN", () => {
    assert.deepEqual(PREVIEW_TABS.map((t) => t.key), ["win", "wdo", "video"]);
    assert.equal(readPreviewTab("wdo"), "wdo");
    assert.equal(readPreviewTab("video"), "video");
    for (const bad of ["", "xyz", "WIN", null, undefined]) assert.equal(readPreviewTab(bad), "win", String(bad));
    assert.equal(previewAsset("win"), "WIN");
    assert.equal(previewAsset("wdo"), "WDO");
    assert.equal(previewAsset("video"), "");
});

test("formato e data vêm da URL só quando válidos", () => {
    assert.equal(readPreviewFormat("STORIES"), "STORIES");
    assert.equal(readPreviewFormat("CAROUSEL_2"), "CAROUSEL_2");
    assert.equal(readPreviewFormat("png"), "FEED");
    assert.equal(readPreviewDate("2026-12-11"), "2026-12-11");
    assert.equal(readPreviewDate("11/12/2026"), "");
});

test("nome do arquivo baixado", () => {
    assert.equal(previewFileName("WIN", "2026-12-11", "FEED"), "win-2026-12-11-feed.png");
    assert.equal(previewFileName("WDO", "2026-12-11", "CAROUSEL_1"), "wdo-2026-12-11-carousel1.png");
    assert.equal(previewFileName("WIN", "", "STORIES"), "win-sem-data-stories.png");
});
