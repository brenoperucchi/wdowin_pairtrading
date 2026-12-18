// Entradas do card do Instagram para um (ativo, data), sem depender do painel.
//   bars   = série M5 oficial da sessão (sem o dia anterior)
//   walls  = all_walls do payload
//   ledger = operações do motor único (registro gravado no snapshot ou POST /api/compass/operacoes), ver opsLedger.js
// Diferenças deliberadas em relação ao painel: nada aqui depende de toggles, zoom ou janela visível, então o card
// nunca sai vazio por causa da interface nem com barras de uma data e rótulo de outra.
import { filterSignalsForHost } from "../../utils/signalFilters.js";
import { loadLedger } from "../../utils/opsLedger.js";

export const MIN_BARS = 5;

const isoDay = (v) => String(v || "").slice(0, 10);

/** Extrai do payload de um ativo (etapa1[ativo]) o que o card precisa. */
export function extractCardBase(payload, asset) {
    const ca = (payload && payload.caminho_a) || {};
    const series = Array.isArray(ca.m5_dealer_vs_flow_series) ? ca.m5_dealer_vs_flow_series : [];
    const bars = series.filter((pt) => pt && !pt.is_prev_day && pt.time);
    const walls = Array.isArray(payload?.all_walls) ? payload.all_walls : [];
    const signalsLog = filterSignalsForHost(ca.signals_log || [], true);
    const sessionDate = isoDay(payload?.session_date || ca.ref_date);
    const precomputed = Array.isArray(ca.engine_divs_v32) ? ca.engine_divs_v32 : null;
    return { asset: asset === "WDO" ? "WDO" : "WIN", bars, walls, signalsLog, sessionDate, precomputed };
}

/**
 * Carrega as entradas completas do card.
 * @param {object} args
 * @param {object} args.etapa1   resposta de /api/compass/etapa1?date_str=...
 * @param {"WIN"|"WDO"} args.asset
 * @param {(body: object) => Promise<object>} args.fetchOps  faz o POST de /api/compass/operacoes e devolve o JSON
 */
export async function loadCardInputs({ etapa1, asset, fetchOps }) {
    const base = extractCardBase(etapa1?.[asset], asset);
    if (base.bars.length < MIN_BARS) {
        return { ...base, ledger: null, status: "sem_barras" };
    }
    const date = base.sessionDate || etapa1?.selected_date;
    const r = await loadLedger({ assetPayload: etapa1?.[asset], asset: base.asset, date, bars: base.bars, walls: base.walls, fetchOps });
    return { ...base, sessionDate: date, ledger: r.ledger, status: r.status };
}
