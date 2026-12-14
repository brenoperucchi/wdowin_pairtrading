/*
 * Mede onde está a lentidão do gráfico do Magic Walls: rede/API, parse do JSON ou JavaScript do front.
 *
 * Uso (na sua sessão logada, com a aba do app aberta):
 *   1. F12 > Console > cole este arquivo inteiro e Enter.
 *   2. Faça a ação lenta (troque o dia, o ativo ou o gráfico) e espere a tela assentar.
 *   3. No console: mwReport()   (mwReset() zera para uma nova medição)
 *
 * Só lê: não envia nada para fora, não guarda credencial e não altera a página.
 */
(() => {
  if (window.__mwMedidor) { console.log("medidor já instalado: use mwReset() / mwReport()"); return; }
  const S = { fetches: [], parses: [], longtasks: [], clicks: [], res: [], t0: performance.now() };
  window.__mwMedidor = S;

  const origFetch = window.fetch.bind(window);
  window.fetch = async (input, init) => {
    const url = String(typeof input === "string" ? input : input.url).replace(/[?#].*$/, "");
    const start = performance.now();
    const res = await origFetch(input, init);
    const ttfb = performance.now() - start; // até os cabeçalhos: rede + API
    let bytes = Number(res.headers.get("content-length")) || null;
    const rec = { url, status: res.status, start, ttfb, bytes, bodyMs: null, etag304: res.status === 304 };
    S.fetches.push(rec);
    res.clone().arrayBuffer().then((b) => { rec.bytes = b.byteLength; rec.bodyMs = performance.now() - start - ttfb; }).catch(() => {});
    return res;
  };

  const origJson = Response.prototype.json;
  Response.prototype.json = async function () {
    const t = performance.now();
    const out = await origJson.call(this);
    S.parses.push({ url: String(this.url).replace(/[?#].*$/, ""), ms: performance.now() - t, at: t });
    return out;
  };

  try {
    new PerformanceObserver((l) => l.getEntries().forEach((e) => S.longtasks.push({ at: e.startTime, ms: e.duration })))
      .observe({ type: "longtask", buffered: true });
  } catch (e) { console.warn("longtask indisponível neste navegador"); }

  // Registro de rede do navegador: pega tambem as chamadas feitas com um fetch guardado antes deste script.
  try {
    new PerformanceObserver((l) => l.getEntries().forEach((e) => {
      if (e.initiatorType !== "fetch" && e.initiatorType !== "xmlhttprequest") return;
      S.res.push({ url: e.name.replace(/[?#].*$/, ""), start: e.startTime, dur: e.duration,
        ttfb: e.requestStart > 0 && e.responseStart > 0 ? e.responseStart - e.requestStart : null,
        bytes: e.decodedBodySize || null, wire: e.transferSize });
    })).observe({ type: "resource", buffered: false });
  } catch (e) { console.warn("resource timing indisponivel"); }

  document.addEventListener("click", (e) => {
    const el = e.target.closest("button,a,[role=tab],select,option,input") || e.target;
    S.clicks.push({ at: performance.now(), what: (el.innerText || el.getAttribute("aria-label") || el.tagName || "").trim().slice(0, 40) });
  }, true);

  const sum = (a, f) => a.reduce((s, x) => s + f(x), 0);
  const kb = (n) => (n == null ? "?" : (n / 1024).toFixed(0) + " KB");

  window.mwReset = () => { S.fetches.length = S.parses.length = S.longtasks.length = S.clicks.length = S.res.length = 0; console.log("zerado"); };

  window.mwReport = () => {
    const por = {};
    S.fetches.forEach((f) => {
      const k = f.url.replace(location.origin, "");
      const o = (por[k] = por[k] || { n: 0, ttfb: [], bytes: 0, s304: 0 });
      o.n++; o.ttfb.push(f.ttfb); o.bytes = Math.max(o.bytes, f.bytes || 0); o.s304 += f.etag304 ? 1 : 0;
    });
    const tabela = Object.entries(por).map(([k, o]) => ({
      endpoint: k, chamadas: o.n, "304": o.s304,
      "ttfb médio ms": Math.round(sum(o.ttfb, (x) => x) / o.n), "ttfb máx ms": Math.round(Math.max(...o.ttfb)),
      tamanho: kb(o.bytes),
    })).sort((a, b) => b["ttfb máx ms"] - a["ttfb máx ms"]);
    console.log("REDE / API (ttfb = até chegar o cabeçalho: rede + servidor)");
    console.table(tabela);

    const pr = {};
    S.res.forEach((r) => {
      const k = r.url.replace(location.origin, "");
      const o = (pr[k] = pr[k] || { n: 0, dur: [], bytes: 0 });
      o.n++; o.dur.push(r.dur); o.bytes = Math.max(o.bytes, r.bytes || 0);
    });
    console.log("REDE (registro do navegador: tempo total de cada chamada, inclui o download)");
    console.table(Object.entries(pr).map(([k, o]) => ({
      endpoint: k, chamadas: o.n, "total médio ms": Math.round(sum(o.dur, (x) => x) / o.n),
      "total máx ms": Math.round(Math.max(...o.dur)), tamanho: kb(o.bytes),
    })).sort((a, b) => b["total máx ms"] - a["total máx ms"]));

    const pj = {};
    S.parses.forEach((p) => { const k = p.url.replace(location.origin, ""); (pj[k] = pj[k] || []).push(p.ms); });
    console.log("PARSE DO JSON no navegador");
    console.table(Object.entries(pj).map(([k, v]) => ({ endpoint: k, vezes: v.length, "médio ms": Math.round(sum(v, (x) => x) / v.length), "máx ms": Math.round(Math.max(...v)) })));

    const lt = S.longtasks;
    console.log("JAVASCRIPT (tarefas > 50 ms travam a tela)");
    console.table([{ "tarefas longas": lt.length, "tempo total ms": Math.round(sum(lt, (x) => x.ms)), "maior ms": Math.round(Math.max(0, ...lt.map((x) => x.ms))) }]);

    S.clicks.forEach((c) => {
      const depois = lt.filter((x) => x.at >= c.at && x.at < c.at + 8000);
      const f = S.res.filter((x) => x.start >= c.at && x.start < c.at + 8000);
      const fimRede = f.length ? Math.max(...f.map((x) => x.start + x.dur)) - c.at : 0;
      const fimJs = depois.length ? Math.max(...depois.map((x) => x.at + x.ms)) - c.at : 0;
      console.log(`clique "${c.what}": rede terminou em ${Math.round(fimRede)} ms; JS terminou de travar em ${Math.round(fimJs)} ms; ` +
        `JS travado ${Math.round(sum(depois, (x) => x.ms))} ms em ${depois.length} tarefas`);
    });

    const polls = (S.res.length ? S.res : S.fetches).filter((f) => /\/api\/(v2\/regime|performance|di-regime|compass\/etapa1)$/.test(f.url));
    console.log(`polling: ${polls.length} chamadas dos 4 endpoints do painel em ${Math.round((performance.now() - S.t0) / 1000)} s`);
    console.log("LEITURA: se o ttfb dos endpoints é pequeno (<300 ms) e o JS fica travado por segundos, a lentidão está no front (stack/refresh), não no feed.");
  };

  // Teste automatico: clica nos botoes de dia e de ativo (so troca a selecao da tela) e espera cada um assentar.
  window.mwAuto = async (esperaMs = 6000) => {
    window.mwReset();
    for (const rotulo of ["11/12", "WDO", "10/12", "WIN", "Hoje"]) {
      const el = [...document.querySelectorAll("button,[role=tab]")].find((b) => (b.innerText || "").trim().startsWith(rotulo));
      if (!el) { console.log("botao nao encontrado:", rotulo); continue; }
      console.log("clicando em", rotulo);
      el.click();
      await new Promise((r) => setTimeout(r, esperaMs));
    }
    window.mwReport();
  };

  console.log("medidor instalado. Rode mwAuto() (clica sozinho) ou faça a ação e rode mwReport().");
  void 0;
  /* original:
  console.log("medidor instalado. Faça a ação lenta e rode mwReport().");
  */
})();
