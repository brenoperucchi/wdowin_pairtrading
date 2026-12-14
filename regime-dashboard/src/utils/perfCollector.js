// Medidor de velocidade que roda no navegador de quem usa o painel (alimenta Admin > Velocidade).
// Só números: tempo das chamadas à API, intervalo entre atualizações do dado na tela e tarefas longas do JavaScript.
// Nada de corpo de resposta, preço ou URL com parâmetros. Envia um resumo a cada minuto e nunca atrapalha a tela:
// qualquer falha aqui é engolida.

export const DATA_TICK_EVENT = "mw-data-tick"; // o App dispara quando um dado novo chega e é pintado
const SEND_PATH = "/api/v1/perf/sample";
const FLUSH_MS = 60_000;

export function percentile(sortedAsc, p) {
    if (!sortedAsc.length) return 0;
    const idx = Math.min(sortedAsc.length - 1, Math.max(0, Math.ceil((p / 100) * sortedAsc.length) - 1));
    return sortedAsc[idx];
}

/** n, p50, p95, max (ms) e, se vier `sizes`, o tamanho médio em KB. `values` pode estar fora de ordem. */
export function stat(values, { sizes = [], errors = 0 } = {}) {
    const v = values.filter((x) => Number.isFinite(x) && x >= 0).sort((a, b) => a - b);
    const kb = sizes.length ? sizes.reduce((s, x) => s + x, 0) / sizes.length / 1024 : 0;
    return {
        n: v.length,
        p50: Math.round(percentile(v, 50)),
        p95: Math.round(percentile(v, 95)),
        max: Math.round(v.length ? v[v.length - 1] : 0),
        kb: Math.round(kb * 10) / 10,
        err: errors,
    };
}

/** "/api/compass/etapa1?x=1" -> "/api/compass/etapa1" (ids numéricos viram {id}). Null se não for chamada da API. */
export function endpointOf(url, origin = "") {
    let path = String(url || "");
    if (origin && path.startsWith(origin)) path = path.slice(origin.length);
    else if (/^https?:\/\//.test(path)) {
        try { path = new URL(path).pathname; } catch { return null; }
    }
    path = path.split("?")[0].split("#")[0];
    if (!/^\/(api|auth)\//.test(path) || path === SEND_PATH) return null;
    return path.replace(/\/\d+/g, "/{id}");
}

/** Agrupa as entradas do Resource Timing [{name, duration, responseStatus, decodedBodySize}] por endpoint. */
export function summarizeResources(entries, origin = "") {
    const by = {};
    for (const e of entries) {
        const name = endpointOf(e.name, origin);
        if (!name) continue;
        const g = (by[name] ||= { d: [], s: [], err: 0 });
        g.d.push(e.duration);
        if (e.decodedBodySize) g.s.push(e.decodedBodySize);
        if (e.responseStatus >= 400) g.err += 1;
    }
    const out = {};
    for (const [name, g] of Object.entries(by)) out[name] = stat(g.d, { sizes: g.s, errors: g.err });
    return out;
}

/** Aparelho em poucas palavras ("Chrome · Windows · desktop"), sem enviar o user agent inteiro. */
export function deviceLabel(ua = "") {
    const browser = /Edg\//.test(ua) ? "Edge" : /OPR\/|Opera/.test(ua) ? "Opera" : /Firefox\//.test(ua) ? "Firefox"
        : /Chrome\/|CriOS/.test(ua) ? "Chrome" : /Safari\//.test(ua) ? "Safari" : "Outro";
    const os = /Android/.test(ua) ? "Android" : /iPhone|iPad|iOS/.test(ua) ? "iOS" : /Windows/.test(ua) ? "Windows"
        : /Mac OS X|Macintosh/.test(ua) ? "macOS" : /Linux/.test(ua) ? "Linux" : "?";
    const kind = /Mobi|Android|iPhone/.test(ua) ? "celular" : "desktop";
    return `${browser} · ${os} · ${kind}`;
}

export function connLabel(c) {
    if (!c) return "";
    const parts = [c.effectiveType, Number.isFinite(c.rtt) ? `rtt ${c.rtt} ms` : "", c.saveData ? "economia de dados" : ""];
    return parts.filter(Boolean).join(" · ").slice(0, 30);
}

/** Instala o coletor. `send(sample)` devolve uma Promise. Retorna uma função que desliga tudo. */
export function startPerfCollector({ send, now = () => performance.now(), pageOf = () => window.location.pathname } = {}) {
    if (typeof window === "undefined" || typeof PerformanceObserver === "undefined" || typeof send !== "function") return () => {};
    const origin = window.location.origin;
    let resources = [];
    let longtasks = [];
    let gaps = [];
    let lastTick = null;
    let visibleMs = 0;
    let visSince = document.visibilityState === "visible" ? now() : null;
    let winStart = now();
    const observers = [];

    const observe = (type, cb) => {
        try {
            const o = new PerformanceObserver((l) => cb(l.getEntries()));
            o.observe({ type, buffered: false });
            observers.push(o);
        } catch { /* navegador sem suporte a este tipo */ }
    };
    observe("resource", (es) => { resources.push(...es.filter((e) => e.initiatorType === "fetch" || e.initiatorType === "xmlhttprequest")); });
    observe("longtask", (es) => { longtasks.push(...es.map((e) => e.duration)); });

    // Intervalo entre dados novos só vale com a aba visível nos dois extremos (aba oculta o Chrome segura os timers).
    const onTick = () => {
        const t = now();
        if (document.visibilityState === "visible" && lastTick != null) gaps.push(t - lastTick);
        lastTick = t;
    };
    const onVis = () => {
        const t = now();
        if (document.visibilityState === "visible") { visSince = t; } else {
            if (visSince != null) visibleMs += t - visSince;
            visSince = null; lastTick = null;
        }
    };
    window.addEventListener(DATA_TICK_EVENT, onTick);
    document.addEventListener("visibilitychange", onVis);

    const flush = () => {
        const t = now();
        if (visSince != null) { visibleMs += t - visSince; visSince = t; }
        const sample = {
            page: pageOf(),
            device: deviceLabel(navigator.userAgent),
            conn: connLabel(navigator.connection),
            window_sec: Math.max(1, Math.round((t - winStart) / 1000)),
            visible_sec: Math.round(visibleMs / 1000),
            endpoints: summarizeResources(resources, origin),
            update: stat(gaps),
            longtasks: stat(longtasks),
        };
        const hasData = sample.update.n > 0 || Object.keys(sample.endpoints).length > 0;
        resources = []; longtasks = []; gaps = []; visibleMs = 0; winStart = t;
        if (!hasData || sample.visible_sec < 5) return; // aba escondida o minuto todo: nada útil a medir
        Promise.resolve(send(sample)).catch(() => {});
    };
    const timer = setInterval(flush, FLUSH_MS);

    return () => {
        clearInterval(timer);
        observers.forEach((o) => o.disconnect());
        window.removeEventListener(DATA_TICK_EVENT, onTick);
        document.removeEventListener("visibilitychange", onVis);
    };
}
