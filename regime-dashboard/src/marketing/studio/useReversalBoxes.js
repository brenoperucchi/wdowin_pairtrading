// Zonas de reversão do card: busca a auditoria do fim do dia (mesma do painel) e monta as caixas do ativo.
import { useEffect, useMemo, useState } from "react";
import { API_BASE } from "../../apiBase";
import { authFetch } from "../../utils/saasAuth";
import { buildReversalBoxes, visiblePriceRange } from "../../utils/reversalZones";

let cache = null; // { at, data }
const TTL_MS = 5 * 60 * 1000;

async function loadAudit() {
    if (cache && Date.now() - cache.at < TTL_MS) return cache.data;
    const res = await authFetch(`${API_BASE}/api/eod-walls-audit`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    if (!data || !data.ok) throw new Error("auditoria indisponível");
    cache = { at: Date.now(), data };
    return data;
}

/** { boxes, auditOk }. Sem a auditoria (servidor fora do ar) usa a largura padrão do painel e avisa por `auditOk: false`. */
export function useReversalBoxes({ asset, bars, walls, sessionDate, enabled = true }) {
    const [audit, setAudit] = useState({ state: "loading", data: null });
    useEffect(() => {
        if (!enabled) return undefined;
        let cancelled = false;
        loadAudit()
            .then((data) => { if (!cancelled) setAudit({ state: "ok", data }); })
            .catch(() => { if (!cancelled) setAudit({ state: "erro", data: null }); });
        return () => { cancelled = true; };
    }, [enabled]);

    const assetAudit = audit.data?.assets?.[asset]?.ok ? audit.data.assets[asset] : null;
    const boxes = useMemo(() => {
        if (!enabled || !Array.isArray(bars) || bars.length === 0 || audit.state === "loading") return [];
        const { minP, maxP } = visiblePriceRange(bars, asset === "WDO");
        const refPx = Number(bars[bars.length - 1]?.close || 0);
        return buildReversalBoxes({ walls, refPx, audit: assetAudit, symKey: asset, dateKey: sessionDate, minP, maxP });
    }, [enabled, bars, walls, asset, sessionDate, assetAudit, audit.state]);
    return { boxes, auditOk: !!assetAudit, loading: audit.state === "loading" };
}
