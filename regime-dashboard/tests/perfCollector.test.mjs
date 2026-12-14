import test from "node:test";
import assert from "node:assert/strict";
import { percentile, stat, endpointOf, summarizeResources, deviceLabel, connLabel } from "../src/utils/perfCollector.js";

test("percentil pega o valor certo e aguenta lista vazia", () => {
    const v = Array.from({ length: 100 }, (_, i) => i + 1);
    assert.equal(percentile(v, 50), 50);
    assert.equal(percentile(v, 95), 95);
    assert.equal(percentile([], 95), 0);
});

test("stat ordena, ignora lixo e calcula o tamanho médio em KB", () => {
    const s = stat([300, 100, NaN, 200, -1], { sizes: [2048, 4096], errors: 1 });
    assert.deepEqual(s, { n: 3, p50: 200, p95: 300, max: 300, kb: 3, err: 1 });
});

test("endpointOf só aceita a API e tira parâmetros e ids", () => {
    const o = "https://app.x.com";
    assert.equal(endpointOf("https://app.x.com/api/compass/etapa1?date=2026-12-14", o), "/api/compass/etapa1");
    assert.equal(endpointOf("/api/v1/admin/users/42/kick"), "/api/v1/admin/users/{id}/kick");
    assert.equal(endpointOf("/auth/me"), "/auth/me");
    assert.equal(endpointOf("https://app.x.com/assets/index.js", o), null);
    assert.equal(endpointOf("/api/v1/perf/sample"), null); // o próprio envio não entra na medição
    assert.equal(endpointOf("https://fonts.googleapis.com/css"), null);
});

test("summarizeResources agrupa por endpoint e conta erros", () => {
    const r = summarizeResources([
        { name: "/api/a?x=1", duration: 100, decodedBodySize: 1024, responseStatus: 200 },
        { name: "/api/a?x=2", duration: 300, decodedBodySize: 1024, responseStatus: 500 },
        { name: "/assets/x.js", duration: 999 },
    ]);
    assert.deepEqual(Object.keys(r), ["/api/a"]);
    assert.equal(r["/api/a"].n, 2);
    assert.equal(r["/api/a"].err, 1);
});

test("deviceLabel resume o aparelho sem vazar o user agent", () => {
    assert.equal(deviceLabel("Mozilla/5.0 (Windows NT 10.0) Chrome/120 Safari/537"), "Chrome · Windows · desktop");
    assert.equal(deviceLabel("Mozilla/5.0 (iPhone; CPU iPhone OS 17) Mobile Safari/604"), "Safari · iOS · celular");
    assert.equal(connLabel({ effectiveType: "4g", rtt: 100 }), "4g · rtt 100 ms");
    assert.equal(connLabel(null), "");
});
