import { ref, onValue, get } from "firebase/database";
import { db } from "../firebase";

const DEFAULT_TTL_MS = 120 * 1000;
const ROUTE_CONFIG = {
    "/api/eod-walls-audit": { path: "public_5199/eod_walls_audit", ttlMs: 5 * 60 * 1000 },
    "/api/options-strategy-radar/win-context": { path: "public_5199/options/win_context", ttlMs: 2 * 60 * 1000 },
    "/api/options-strategy-radar/screener": { path: "public_5199/options/screener", ttlMs: 2 * 60 * 1000 },
    "/api/options-strategy-radar/journal": { path: "public_5199/options/journal", ttlMs: 60 * 1000 },
    "/api/options-strategy-radar/quotes": { path: "public_5199/options/quotes", ttlMs: 60 * 1000 },
    "/api/options-strategy-radar/equity-curves": { path: "public_5199/options/equity_curves", ttlMs: 15 * 60 * 1000 },
};

const _rtdbCache = new Map();
const _rtdbInflight = new Map();

export function isFirebaseMirrorEnabled() {
    return Boolean(db) && import.meta.env.VITE_FIREBASE_MIRROR === "1";
}

export async function decodeFirebaseEnvelope(raw) {
    if (raw === null || raw === undefined) return null;
    if (raw && typeof raw === "object" && raw.enc === "gzip+b64" && typeof raw.data === "string") {
        const bin = atob(raw.data);
        const bytes = new Uint8Array(bin.length);
        for (let i = 0; i < bin.length; i += 1) {
            bytes[i] = bin.charCodeAt(i);
        }
        const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream("gzip"));
        const text = await new Response(stream).text();
        return JSON.parse(text);
    }
    return raw;
}

function makeJsonResponse(body, status = 200) {
    const serialized = JSON.stringify(body);
    return {
        ok: status >= 200 && status < 300,
        status,
        headers: new Headers({ "Content-Type": "application/json" }),
        async json() {
            return body;
        },
        async text() {
            return serialized;
        },
        clone() {
            return makeJsonResponse(body, status);
        },
    };
}

function normalizeApiPath(rawUrl) {
    const origin = typeof window !== "undefined" ? window.location.origin : "http://localhost";
    const parsed = new URL(String(rawUrl || "/"), origin);
    let pathname = parsed.pathname || "/";
    if (pathname.startsWith("/magicwall/")) {
        pathname = pathname.slice("/magicwall".length) || "/";
    }
    return { pathname, searchParams: parsed.searchParams };
}

async function readRtdbCached(rtdbPath, ttlMs = DEFAULT_TTL_MS) {
    const cached = _rtdbCache.get(rtdbPath);
    const isHidden = typeof document !== "undefined" && Boolean(document.hidden);
    if (cached && (isHidden || (Date.now() - cached.ts) < ttlMs)) {
        return cached.data;
    }
    if (_rtdbInflight.has(rtdbPath)) {
        return _rtdbInflight.get(rtdbPath);
    }
    const promise = (async () => {
        try {
            const snap = await get(ref(db, rtdbPath));
            const raw = snap.val();
            const decoded = await decodeFirebaseEnvelope(raw);
            if (decoded !== null && decoded !== undefined) {
                _rtdbCache.set(rtdbPath, { ts: Date.now(), data: decoded });
            }
            return decoded;
        } finally {
            _rtdbInflight.delete(rtdbPath);
        }
    })();
    _rtdbInflight.set(rtdbPath, promise);
    return promise;
}

/**
 * Assina public_5199/compass em tempo real e pausa automaticamente o listener
 * quando a aba fica oculta para economizar banda do plano Spark Free.
 */
export function subscribeFirebaseCompass(onData, onError) {
    if (!db) {
        if (onError) onError(new Error("Firebase RTDB indisponível."));
        return () => {};
    }
    const compassRef = ref(db, "public_5199/compass");
    let unsub = null;
    let disposed = false;
    let decodeSeq = 0;

    const detach = () => {
        if (unsub) {
            try {
                unsub();
            } catch {
                // ignore unsubscribe errors
            }
            unsub = null;
        }
    };

    const attach = () => {
        if (disposed || unsub) return;
        if (typeof document !== "undefined" && document.hidden) return;
        unsub = onValue(
            compassRef,
            async (snapshot) => {
                if (disposed) return;
                const raw = snapshot.val();
                if (!raw) {
                    if (onError) onError(new Error("Aguardando publicação inicial do painel 5199 no Firebase."));
                    return;
                }
                const seq = ++decodeSeq;
                try {
                    const decoded = await decodeFirebaseEnvelope(raw);
                    if (disposed || seq !== decodeSeq || !decoded) return;
                    if (onData) {
                        onData(decoded, {
                            delaySec: Number(raw?.delay_sec) || 30,
                            updatedAt: String(raw?.updated_at || decoded?.updated_at || ""),
                            ts: raw?.ts ?? null,
                        });
                    }
                } catch (err) {
                    if (!disposed && onError) onError(err);
                }
            },
            (err) => {
                if (!disposed && onError) onError(err);
            }
        );
    };

    const onVisibility = () => {
        if (disposed) return;
        if (typeof document !== "undefined" && document.hidden) {
            detach();
        } else {
            attach();
        }
    };

    attach();
    if (typeof document !== "undefined") {
        document.addEventListener("visibilitychange", onVisibility);
    }

    return () => {
        disposed = true;
        detach();
        if (typeof document !== "undefined") {
            document.removeEventListener("visibilitychange", onVisibility);
        }
    };
}

export async function firebaseMirrorFetch(url, options = {}) {
    if (!db) {
        return makeJsonResponse({ ok: false, error: "Firebase RTDB não configurado." }, 503);
    }
    const method = String(options?.method || "GET").toUpperCase();
    const { pathname, searchParams } = normalizeApiPath(url);

    if (pathname === "/api/compass/divergencias_motor" && method === "POST") {
        return makeJsonResponse({ ok: false, divergences: [] }, 200);
    }
    // O registro das operações vem no snapshot (caminho_a.ops_ledger); dia sem registro fica sem operações, sem 403
    // (issue #4 do Miqueias).
    if (pathname === "/api/compass/operacoes" && method === "POST") {
        return makeJsonResponse({ ok: false, error: "Espelho Firebase: operações só pelo snapshot publicado." }, 200);
    }
    if (method !== "GET" && method !== "HEAD") {
        return makeJsonResponse({ ok: false, error: "Espelho Firebase somente-leitura." }, 403);
    }

    try {
        if (pathname === "/api/compass/etapa1") {
            const dateStr = (searchParams.get("date_str") || "").trim().slice(0, 10);
            const rtdbPath = dateStr ? `public_5199/compass_hist/${dateStr}` : "public_5199/compass";
            const ttlMs = dateStr ? 15 * 60 * 1000 : 20 * 1000;
            const data = await readRtdbCached(rtdbPath, ttlMs);
            if (!data) {
                return makeJsonResponse(
                    {
                        ok: false,
                        error: dateStr
                            ? `Pregão ${dateStr} não está disponível no espelho Firebase.`
                            : "Aguardando snapshot do painel 5199 no Firebase.",
                    },
                    404
                );
            }
            return makeJsonResponse(data, 200);
        }

        if (pathname === "/api/options-strategy-radar/analyze") {
            const sym = (searchParams.get("symbol") || "PETR4").trim().toUpperCase();
            const reqExpiry = (searchParams.get("expiry") || "").trim();
            if (!sym) {
                return makeJsonResponse({ ok: false, error: "Símbolo inválido." }, 400);
            }
            const data = await readRtdbCached(`public_5199/options/analyze/${sym}`, 2 * 60 * 1000);
            if (!data) {
                return makeJsonResponse(
                    { ok: false, symbol: sym, error: `Ativo ${sym} fora do Top 10 espelhado no Firebase.` },
                    404
                );
            }
            if (reqExpiry && data.expiry && reqExpiry !== data.expiry) {
                return makeJsonResponse(
                    {
                        ok: false,
                        symbol: sym,
                        error: `Espelho Firebase contém apenas o vencimento padrão (${data.expiry}).`,
                    },
                    200
                );
            }
            return makeJsonResponse(data, 200);
        }

        const route = ROUTE_CONFIG[pathname];
        if (route) {
            const data = await readRtdbCached(route.path, route.ttlMs);
            if (!data) {
                return makeJsonResponse(
                    { ok: false, error: `Dados de ${pathname} ainda não publicados no Firebase.` },
                    404
                );
            }
            return makeJsonResponse(data, 200);
        }

        return makeJsonResponse({ ok: false, error: "Rota indisponível no espelho Firebase." }, 404);
    } catch (err) {
        return makeJsonResponse(
            { ok: false, error: err?.message || "Erro ao consultar espelho Firebase." },
            502
        );
    }
}
