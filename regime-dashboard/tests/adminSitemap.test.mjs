// /admin/sitemap (22/12/2026): índice de todas as telas, inclusive Raio-X e Stat-Arb, que saíram da barra do topo.
import test from "node:test";
import assert from "node:assert/strict";
import { ADMIN_SECTIONS, pageKeyFromPathname } from "../src/admin/adminPages.js";
import { sitemapGroups } from "../src/admin/sitemap.js";
import { ROUTE_PATHS } from "../src/routes.js";

test("a rota existe e o sitemap é item do sidebar do admin", () => {
    assert.equal(ROUTE_PATHS.adminSitemap, "/admin/sitemap");
    assert.ok(ADMIN_SECTIONS.some((p) => p.key === "sitemap"));
    assert.equal(pageKeyFromPathname("/admin/sitemap"), "sitemap");
});

test("o sitemap leva ao Raio-X e ao Stat-Arb pela aba da URL", () => {
    const charts = sitemapGroups().find((g) => g.id === "charts").items;
    const hrefs = Object.fromEntries(charts.map((i) => [i.label, i.href]));
    assert.equal(hrefs["Raio-X"], "/?tab=xray");
    assert.equal(hrefs["Stat-Arb"], "/?tab=stat-arb");
    assert.ok(charts.find((i) => i.label === "Raio-X").offNav);
});

test("o sitemap lista as telas do admin, menos ele mesmo", () => {
    const admin = sitemapGroups().find((g) => g.id === "admin").items;
    assert.ok(admin.some((i) => i.href === "/admin/users"));
    assert.ok(!admin.some((i) => i.href === "/admin/sitemap"));
});
