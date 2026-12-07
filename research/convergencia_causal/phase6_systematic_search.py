# -*- coding: utf-8 -*-
"""
Fase 6 — Busca Sistemática de Convergências Causais (M5 Fechado, 224 Sessões).

Regras estritas:
- Sinal na barra M5 fechada t -> entrada no open da barra t+1.
- 1 posição aberta por ativo (WIN e WDO independentes).
- Tie-break pessimista intra-barra (SL antes de TP).
- Custo round-trip deduzido: WIN R$ 2,00 | WDO R$ 5,00.
- Portão de Robustez:
    * Ano completo (224d): Ret/DD >= 5.0
    * H1 (112d) PF Líq >= 1.25 E H2 (112d) PF Líq >= 1.25
    * >= 3/4 trimestres positivos E >= 9/12 meses positivos
    * N mínimo: >= 180 (WIN+WDO), >= 120 (Só WIN), >= 80 (Só WDO)
    * WIN+WDO exige PF_WIN >= 1.20 E PF_WDO >= 1.20
"""
import os
import sys
import time
import pickle
import statistics
from collections import defaultdict
from typing import Dict, List, Tuple, Optional

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
CURR = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if CURR not in sys.path:
    sys.path.insert(0, CURR)

from phase1_discovery_h1 import (
    COST_BRL,
    MULT_BRL,
    PKL_PATH,
    round_tick,
    to_min,
    pair_wall_stats,
    vwap_dist_ok,
    poc_dist_ok,
    summarize_trades,
)
from phase5_walls_absorption_m5_m1 import (
    enrich_m5_rolling,
    wall_pierce_dir,
)

# ---------------------------------------------------------------------------
# Definições de Triggers (6), Filtros Ortogonais (14) e Saídas (7)
# ---------------------------------------------------------------------------
TRIGGERS = [
    "G_W1",            # Wall tier >= 1.0 (LEVE+MEDIA+FORTE)
    "G_W2",            # Wall tier >= 2.0 (MEDIA+FORTE)
    "G_W05",           # Qualquer Wall (tier >= 0.5)
    "G_DIV",           # Divergencia causal M5
    "G_UNION",         # G_W1 OU G_DIV
    "G_W1_ABS_OR_DIV", # (G_W1 & ABS_DP) OU G_DIV
]

FILTERS = [
    "PAR2_30",     # 0: Par testou Wall oposta tier>=2.0 em <= 30m (6 bars)
    "PAR2_15",     # 1: Par testou Wall oposta tier>=2.0 em <= 15m (3 bars)
    "PAR1_30",     # 2: Par testou Wall oposta tier>=1.0 em <= 30m (6 bars)
    "PAR_WAVE",    # 3: Onda smart_swing_wave do par virando favoravel (<= 30m)
    "ABS_DELTA",   # 4: Delta da barra contra direcao do trade (absorcao)
    "ABS_PASS",    # 5: inst_pass_delta a favor >= 1.5x mediana 20 barras
    "ABS_DP",      # 6: ABS_DELTA OU ABS_PASS
    "VWAP05",      # 7: Distancia da VWAP >= 0.5 ATR a favor
    "VWAP08",      # 8: Distancia da VWAP >= 0.8 ATR a favor
    "VWPOC05",     # 9: VWAP >= 0.5 ATR E POC >= 0.5 ATR
    "DEALER_CTR",  # 10: dealer_score_bar contra direcao (exaustao/absorcao)
    "NO_OPEN",     # 11: Horario >= 09:30
    "CORE_HRS",    # 12: Horario 10:00 .. 16:00
    "GEX_MAG",     # 13: gex_magnet_wall alinhado com direcao do trade
]
F_IDX = {name: i for i, name in enumerate(FILTERS)}

# Grupos mutualmente exclusivos para varredura limpa (0 a 3 filtros ativos)
F_GRP_PAIR = [None, "PAR2_30", "PAR2_15", "PAR1_30", "PAR_WAVE"]
F_GRP_ABS = [None, "ABS_DP", "ABS_DELTA", "ABS_PASS", "DEALER_CTR"]
F_GRP_CTX = [None, "VWAP05", "VWAP08", "VWPOC05", "GEX_MAG"]
F_GRP_TIME = [None, "NO_OPEN", "CORE_HRS"]

EXITS = [
    ("E1_SL1.0_TP1.2", 1.0, "fixed", 1.2, 0.0, 0),
    ("E2_SL1.0_TP1.5", 1.0, "fixed", 1.5, 0.0, 0),
    ("E3_SL1.0_TP2.0", 1.0, "fixed", 2.0, 0.0, 0),
    ("E4_SL1.2_TP1.5", 1.2, "fixed", 1.5, 0.0, 0),
    ("E5_P50_1.0_2.0", 1.0, "partial", 1.0, 2.0, 0),
    ("E6_P50_1.2_2.2", 1.0, "partial", 1.2, 2.2, 0),
    ("E7_SL1.0_TP1.5_T90", 1.0, "fixed", 1.5, 0.0, 18),
]

MIN_ENTRY_MIN = to_min("09:05")
MAX_ENTRY_MIN = to_min("16:45")


def enrich_extra_causal(sessions: List[dict]) -> None:
    """Adiciona medianas rolantes estritamente causais extras ao dataset."""
    enrich_m5_rolling(sessions)
    for sess in sessions:
        for sym in ("WIN", "WDO"):
            bars = sess[sym]["bars"]
            hist = []
            for b in bars:
                b["_m20_effective_force_bar"] = statistics.median(hist) if hist else 0.0
                hist.append(abs(float(b.get("effective_force_bar", 0.0) or 0.0)))
                if len(hist) > 20:
                    hist.pop(0)


def simulate_exit_custom(
    sym: str,
    bars: List[dict],
    bi: int,
    d: int,
    sl_mult: float,
    tp_mode: str,
    tp1_r: float,
    tp2_r: float = 0.0,
    max_bars: int = 0,
) -> Optional[Tuple[int, float, float, float, float, float, str]]:
    """
    Simula saída realista a partir da barra bi+1 (open) para sinal fechado em bi.
    Retorna (exit_k, entry, exit_px, gross, net, r_net, reason) ou None.
    """
    n_bars = len(bars)
    if bi + 1 >= n_bars:
        return None
    b = bars[bi]
    atr = float(b.get("atr14") or 0.0)
    if atr <= 0.0:
        return None

    entry = float(bars[bi + 1]["open"])
    sl_dist = max(round_tick(sl_mult * atr, sym), round_tick(0.0, sym) or 1e-6)
    if sym == "WIN":
        sl_dist = max(round_tick(sl_mult * atr, sym), 5.0)
    else:
        sl_dist = max(round_tick(sl_mult * atr, sym), 0.5)

    sl_px = round_tick(entry - d * sl_dist, sym)
    mult = MULT_BRL[sym]
    cost = COST_BRL[sym]
    risk_brl = sl_dist * mult
    if risk_brl <= 0:
        return None

    limit_k = (bi + 1 + max_bars) if max_bars > 0 else (n_bars - 1)
    if limit_k >= n_bars:
        limit_k = n_bars - 1

    if tp_mode == "fixed":
        tp_px = round_tick(entry + d * tp1_r * sl_dist, sym)
        for k in range(bi + 1, n_bars):
            bk = bars[k]
            lo = float(bk["low"])
            hi = float(bk["high"])
            op = float(bk["open"])
            # Tie-break pessimista: SL primeiro
            if (d == 1 and lo <= sl_px) or (d == -1 and hi >= sl_px):
                fill = op if (k > bi + 1 and ((d == 1 and op < sl_px) or (d == -1 and op > sl_px))) else sl_px
                pts = (fill - entry) * d
                gross = pts * mult
                net = gross - cost
                return (k, entry, fill, gross, net, net / risk_brl, "SL")
            if (d == 1 and hi >= tp_px) or (d == -1 and lo <= tp_px):
                fill = op if (k > bi + 1 and ((d == 1 and op > tp_px) or (d == -1 and op < tp_px))) else tp_px
                pts = (fill - entry) * d
                gross = pts * mult
                net = gross - cost
                return (k, entry, fill, gross, net, net / risk_brl, "TP")
            if k >= limit_k:
                cl = float(bk["close"])
                pts = (cl - entry) * d
                gross = pts * mult
                net = gross - cost
                reason = "TIME" if max_bars > 0 and k < n_bars - 1 else "EOD"
                return (k, entry, cl, gross, net, net / risk_brl, reason)
        return None

    # Modo parcial: 50% em tp1_r -> move SL para BE (entry), 50% restante em tp2_r
    tp1_px = round_tick(entry + d * tp1_r * sl_dist, sym)
    tp2_px = round_tick(entry + d * tp2_r * sl_dist, sym)
    sl_cur = sl_px
    took_p1 = False
    realized_pts = 0.0
    rem = 1.0

    for k in range(bi + 1, n_bars):
        bk = bars[k]
        lo = float(bk["low"])
        hi = float(bk["high"])
        op = float(bk["open"])

        if (d == 1 and lo <= sl_cur) or (d == -1 and hi >= sl_cur):
            fill = op if (k > bi + 1 and ((d == 1 and op < sl_cur) or (d == -1 and op > sl_cur))) else sl_cur
            realized_pts += rem * (fill - entry) * d
            gross = realized_pts * mult
            net = gross - cost
            reason = "BE" if took_p1 else "SL"
            return (k, entry, fill, gross, net, net / risk_brl, reason)

        if not took_p1:
            if (d == 1 and hi >= tp1_px) or (d == -1 and lo <= tp1_px):
                fill1 = op if (k > bi + 1 and ((d == 1 and op > tp1_px) or (d == -1 and op < tp1_px))) else tp1_px
                realized_pts += 0.5 * (fill1 - entry) * d
                rem = 0.5
                took_p1 = True
                sl_cur = entry
                # Conservador: aguarda k+1 para avaliar BE/TP2
                if k >= limit_k:
                    cl = float(bk["close"])
                    realized_pts += rem * (cl - entry) * d
                    gross = realized_pts * mult
                    net = gross - cost
                    return (k, entry, cl, gross, net, net / risk_brl, "EOD")
                continue
        else:
            if (d == 1 and hi >= tp2_px) or (d == -1 and lo <= tp2_px):
                fill2 = op if (k > bi + 1 and ((d == 1 and op > tp2_px) or (d == -1 and op < tp2_px))) else tp2_px
                realized_pts += 0.5 * (fill2 - entry) * d
                gross = realized_pts * mult
                net = gross - cost
                return (k, entry, fill2, gross, net, net / risk_brl, "TP2")

        if k >= limit_k:
            cl = float(bk["close"])
            realized_pts += rem * (cl - entry) * d
            gross = realized_pts * mult
            net = gross - cost
            reason = "TIME" if max_bars > 0 and k < n_bars - 1 else "EOD"
            return (k, entry, cl, gross, net, net / risk_brl, reason)

    return None


def compute_filter_mask(
    sym: str,
    b: dict,
    d: int,
    pair_rec: dict,
    pair_lookback: int = 6,
    abs_mult: float = 1.5,
) -> int:
    """Calcula bitmask dos 14 filtros ortogonais para (sym, barra b, direcao d)."""
    mask = 0
    t_str = b["time"]
    t_min = to_min(t_str)

    opp30, _, opp_wave, _ = pair_wall_stats(t_str, d, pair_rec, lookback_bars=pair_lookback)
    opp15, _, _, _ = pair_wall_stats(t_str, d, pair_rec, lookback_bars=max(1, pair_lookback // 2))

    if opp30 >= 2.0:
        mask |= 1 << 0  # PAR2_30
    if opp15 >= 2.0:
        mask |= 1 << 1  # PAR2_15
    if opp30 >= 1.0:
        mask |= 1 << 2  # PAR1_30
    if opp_wave:
        mask |= 1 << 3  # PAR_WAVE

    delta_bar = float(b.get("delta_bar", 0.0) or 0.0)
    inst_pass = float(b.get("inst_pass_delta", 0.0) or 0.0)
    m20_pass = float(b.get("_m20_inst_pass_delta", 0.0) or 0.0)

    abs_delta = (d * delta_bar) < 0.0
    abs_pass = (m20_pass > 0.0) and ((d * inst_pass) >= abs_mult * m20_pass)
    if abs_delta:
        mask |= 1 << 4  # ABS_DELTA
    if abs_pass:
        mask |= 1 << 5  # ABS_PASS
    if abs_delta or abs_pass:
        mask |= 1 << 6  # ABS_DP

    vw05 = vwap_dist_ok(b, d, min_atr=0.5)
    vw08 = vwap_dist_ok(b, d, min_atr=0.8)
    if vw05:
        mask |= 1 << 7  # VWAP05
    if vw08:
        mask |= 1 << 8  # VWAP08
    if vw05 and poc_dist_ok(b, d, min_atr=0.5):
        mask |= 1 << 9  # VWPOC05

    dealer_sc = float(b.get("dealer_score_bar", 0.0) or 0.0)
    if (d * dealer_sc) < 0.0:
        mask |= 1 << 10  # DEALER_CTR

    if t_min >= to_min("09:30"):
        mask |= 1 << 11  # NO_OPEN
    if to_min("10:00") <= t_min <= to_min("16:00"):
        mask |= 1 << 12  # CORE_HRS

    gex_mag = float(b.get("gex_magnet_wall", 0.0) or 0.0)
    cl = float(b["close"])
    if gex_mag > 0.0 and ((d == 1 and gex_mag > cl) or (d == -1 and gex_mag < cl)):
        mask |= 1 << 13  # GEX_MAG

    return mask


def build_candidates(sessions: List[dict]):
    """
    Pré-computa todos os eventos candidatos (si, sym, bi, d) onde ao menos 1
    dos 6 triggers base é verdadeiro, junto com suas máscaras e saídas E1..E7.
    Agrupa por (sym, si) -> lista ordenada por bi para simulação ultrarrápida.
    """
    t0 = time.time()
    grouped = {"WIN": [[] for _ in range(len(sessions))], "WDO": [[] for _ in range(len(sessions))]}
    total_cand = 0

    for si, sess in enumerate(sessions):
        for sym in ("WIN", "WDO"):
            pair_sym = "WDO" if sym == "WIN" else "WIN"
            rec = sess[sym]
            pair_rec = sess[pair_sym]
            bars = rec["bars"]
            walls = rec["walls"]

            for bi in range(len(bars) - 1):
                b = bars[bi]
                t_min = to_min(b["time"])
                if t_min < MIN_ENTRY_MIN or t_min > MAX_ENTRY_MIN:
                    continue

                w_dir_05, _, w_tier = wall_pierce_dir(sym, b, walls, min_tier=0.5)
                divs = b.get("divs", [])
                div_dirs = {dv["div_dir"] for dv in divs if dv.get("div_dir") in (1, -1)}

                # Verifica possíveis direções (+1, -1)
                for d in (1, -1):
                    g_w05 = (w_dir_05 == d)
                    g_w1 = g_w05 and (w_tier >= 1.0)
                    g_w2 = g_w05 and (w_tier >= 2.0)
                    g_div = (d in div_dirs)
                    if not (g_w05 or g_div):
                        continue

                    f_mask = compute_filter_mask(sym, b, d, pair_rec, pair_lookback=6, abs_mult=1.5)
                    abs_dp = bool(f_mask & (1 << 6))

                    t_mask = 0
                    if g_w1:
                        t_mask |= 1 << 0
                    if g_w2:
                        t_mask |= 1 << 1
                    if g_w05:
                        t_mask |= 1 << 2
                    if g_div:
                        t_mask |= 1 << 3
                    if g_w1 or g_div:
                        t_mask |= 1 << 4
                    if (g_w1 and abs_dp) or g_div:
                        t_mask |= 1 << 5

                    if t_mask == 0:
                        continue

                    ex_outcomes = []
                    valid_any = False
                    for _, sl_m, tp_mode, tp1, tp2, max_b in EXITS:
                        res = simulate_exit_custom(sym, bars, bi, d, sl_m, tp_mode, tp1, tp2, max_b)
                        ex_outcomes.append(res)
                        if res is not None:
                            valid_any = True
                    if not valid_any:
                        continue

                    grouped[sym][si].append((bi, d, t_mask, f_mask, ex_outcomes))
                    total_cand += 1

    print(f"[PRECOMPUTE] {total_cand} eventos candidatos em {time.time() - t0:.2f}s")
    return grouped


def run_asset_stream(
    sym_events: List[list],
    t_bit: int,
    f_req_mask: int,
    exit_idx: int,
) -> List[Tuple[int, int, float, float, float]]:
    """
    Simula sequencialmente 1 ativo respeitando 1 posição aberta por vez.
    Retorna lista de tuplas (di, bi, net, gross, r_net).
    """
    out = []
    for di, day_ev in enumerate(sym_events):
        if not day_ev:
            continue
        busy_until = -1
        # Pode haver +1 e -1 na mesma barra bi: se ambos passam no mesmo bi, marca ambíguo
        i = 0
        n_ev = len(day_ev)
        while i < n_ev:
            bi, d, t_mask, f_mask, ex_list = day_ev[i]
            if bi <= busy_until:
                i += 1
                continue
            # Checa se próximo evento tem o mesmo bi
            if i + 1 < n_ev and day_ev[i + 1][0] == bi:
                bi2, d2, t_mask2, f_mask2, ex_list2 = day_ev[i + 1]
                ok1 = bool(t_mask & t_bit) and ((f_mask & f_req_mask) == f_req_mask) and (ex_list[exit_idx] is not None)
                ok2 = bool(t_mask2 & t_bit) and ((f_mask2 & f_req_mask) == f_req_mask) and (ex_list2[exit_idx] is not None)
                i += 2
                if ok1 and ok2:
                    continue  # ambiguidade na mesma barra -> pula
                if ok1:
                    res = ex_list[exit_idx]
                    busy_until = res[0]
                    out.append((di, bi, res[4], res[3], res[5]))
                elif ok2:
                    res = ex_list2[exit_idx]
                    busy_until = res[0]
                    out.append((di, bi2, res[4], res[3], res[5]))
            else:
                i += 1
                if (t_mask & t_bit) and ((f_mask & f_req_mask) == f_req_mask):
                    res = ex_list[exit_idx]
                    if res is not None:
                        busy_until = res[0]
                        out.append((di, bi, res[4], res[3], res[5]))
    return out


def fast_metrics(
    trades: List[Tuple[int, int, float, float, float]],
    day_months: List[str],
    all_months: List[str],
    split_idx: int,
) -> dict:
    """Calcula métricas anuais, H1/H2, trimestrais e mensais com velocidade máxima."""
    n = len(trades)
    if n == 0:
        return {"n": 0, "net": 0.0, "pf": 0.0, "ret_dd": 0.0, "h1_pf": 0.0, "h2_pf": 0.0, "q_pos": 0, "m_pos": 0, "dd": 0.0, "wr": 0.0}

    gw = gl = net = 0.0
    h1_gw = h1_gl = h1_net = 0.0
    h2_gw = h2_gl = h2_net = 0.0
    wins = 0
    eq = peak = max_dd = 0.0
    m_net = defaultdict(float)

    for di, _, t_net, _, _ in trades:
        net += t_net
        if t_net > 0:
            gw += t_net
            wins += 1
        elif t_net < 0:
            gl -= t_net

        if di < split_idx:
            h1_net += t_net
            if t_net > 0:
                h1_gw += t_net
            elif t_net < 0:
                h1_gl -= t_net
        else:
            h2_net += t_net
            if t_net > 0:
                h2_gw += t_net
            elif t_net < 0:
                h2_gl -= t_net

        eq += t_net
        if eq > peak:
            peak = eq
        dd_cur = eq - peak
        if dd_cur < max_dd:
            max_dd = dd_cur

        m_net[day_months[di]] += t_net

    pf = (gw / gl) if gl > 0 else (99.0 if gw > 0 else 0.0)
    h1_pf = (h1_gw / h1_gl) if h1_gl > 0 else (99.0 if h1_gw > 0 else 0.0)
    h2_pf = (h2_gw / h2_gl) if h2_gl > 0 else (99.0 if h2_gw > 0 else 0.0)
    dd_abs = abs(max_dd)
    ret_dd = (net / dd_abs) if dd_abs > 0 else (99.0 if net > 0 else 0.0)

    q_sums = [0.0, 0.0, 0.0, 0.0]
    m_pos = 0
    for m in all_months:
        val = m_net.get(m, 0.0)
        if val > 0:
            m_pos += 1
        mo_num = int(m.split("-")[1])
        qi = (mo_num - 1) // 3
        q_sums[qi] += val
    q_pos = sum(1 for qv in q_sums if qv > 0)

    return {
        "n": n,
        "wr": 100.0 * wins / n,
        "net": net,
        "pf": pf,
        "dd": max_dd,
        "ret_dd": ret_dd,
        "h1_net": h1_net,
        "h1_pf": h1_pf,
        "h2_net": h2_net,
        "h2_pf": h2_pf,
        "q_pos": q_pos,
        "q_sums": q_sums,
        "m_pos": m_pos,
    }


def merge_dual_trades(
    t_win: List[Tuple[int, int, float, float, float]],
    t_wdo: List[Tuple[int, int, float, float, float]],
) -> List[Tuple[int, int, float, float, float]]:
    merged = t_win + t_wdo
    merged.sort(key=lambda x: (x[0], x[1]))
    return merged


def run_grid_search(sessions: List[dict], dates: List[str], split_idx: int):
    grouped = build_candidates(sessions)
    day_months = [d[:7] for d in dates]
    all_months = sorted(set(day_months))

    # Monta lista de combinações de filtros (0..3 filtros)
    filter_combos = []
    for f1 in F_GRP_PAIR:
        for f2 in F_GRP_ABS:
            for f3 in F_GRP_CTX:
                for f4 in F_GRP_TIME:
                    active = [f for f in (f1, f2, f3, f4) if f is not None]
                    if len(active) > 3:
                        continue
                    f_mask = 0
                    for fn in active:
                        f_mask |= 1 << F_IDX[fn]
                    label = "+".join(active) if active else "RAW"
                    filter_combos.append((label, f_mask, active))

    total_cfgs = len(TRIGGERS) * len(filter_combos) * len(EXITS)
    print(f"[SWEEP] Testando {len(TRIGGERS)} triggers x {len(filter_combos)} filtros x {len(EXITS)} saidas = {total_cfgs} configs...")
    t0 = time.time()

    winners = {"WIN+WDO": [], "SO_WIN": [], "SO_WDO": []}
    near_miss = {"WIN+WDO": [], "SO_WIN": [], "SO_WDO": []}

    for ti, t_name in enumerate(TRIGGERS):
        t_bit = 1 << ti
        for f_label, f_mask, active_filters in filter_combos:
            for ei, ex in enumerate(EXITS):
                ex_name = ex[0]
                t_win = run_asset_stream(grouped["WIN"], t_bit, f_mask, ei)
                t_wdo = run_asset_stream(grouped["WDO"], t_bit, f_mask, ei)

                m_win = fast_metrics(t_win, day_months, all_months, split_idx)
                m_wdo = fast_metrics(t_wdo, day_months, all_months, split_idx)

                # Só WIN
                if m_win["n"] >= 120:
                    entry = (t_name, f_label, ex_name, f_mask, ei, ti, m_win, None, None)
                    if (
                        m_win["ret_dd"] >= 5.0
                        and m_win["h1_pf"] >= 1.25
                        and m_win["h2_pf"] >= 1.25
                        and m_win["q_pos"] >= 3
                        and m_win["m_pos"] >= 9
                    ):
                        winners["SO_WIN"].append(entry)
                    elif m_win["ret_dd"] >= 3.5 and m_win["h1_pf"] >= 1.15 and m_win["h2_pf"] >= 1.15:
                        near_miss["SO_WIN"].append(entry)

                # Só WDO
                if m_wdo["n"] >= 80:
                    entry = (t_name, f_label, ex_name, f_mask, ei, ti, m_wdo, None, None)
                    if (
                        m_wdo["ret_dd"] >= 5.0
                        and m_wdo["h1_pf"] >= 1.25
                        and m_wdo["h2_pf"] >= 1.25
                        and m_wdo["q_pos"] >= 3
                        and m_wdo["m_pos"] >= 9
                    ):
                        winners["SO_WDO"].append(entry)
                    elif m_wdo["ret_dd"] >= 3.5 and m_wdo["h1_pf"] >= 1.15 and m_wdo["h2_pf"] >= 1.15:
                        near_miss["SO_WDO"].append(entry)

                # WIN + WDO
                n_dual = m_win["n"] + m_wdo["n"]
                if n_dual >= 180 and m_win["pf"] >= 1.20 and m_wdo["pf"] >= 1.20:
                    t_dual = merge_dual_trades(t_win, t_wdo)
                    m_dual = fast_metrics(t_dual, day_months, all_months, split_idx)
                    entry = (t_name, f_label, ex_name, f_mask, ei, ti, m_dual, m_win["pf"], m_wdo["pf"])
                    if (
                        m_dual["ret_dd"] >= 5.0
                        and m_dual["h1_pf"] >= 1.25
                        and m_dual["h2_pf"] >= 1.25
                        and m_dual["q_pos"] >= 3
                        and m_dual["m_pos"] >= 9
                    ):
                        winners["WIN+WDO"].append(entry)
                    elif m_dual["ret_dd"] >= 3.5 and m_dual["h1_pf"] >= 1.15 and m_dual["h2_pf"] >= 1.15:
                        near_miss["WIN+WDO"].append(entry)

    print(f"[SWEEP] Concluido em {time.time() - t0:.2f}s")
    for scope in ("WIN+WDO", "SO_WIN", "SO_WDO"):
        winners[scope].sort(key=lambda x: (x[6]["ret_dd"], x[6]["pf"], x[6]["net"]), reverse=True)
        near_miss[scope].sort(key=lambda x: (x[6]["ret_dd"], x[6]["pf"], x[6]["net"]), reverse=True)
    return winners, near_miss


def materialize_trades(
    sessions: List[dict],
    dates: List[str],
    t_name: str,
    active_filters: List[str],
    sl_mult: float,
    tp_mode: str,
    tp1_r: float,
    tp2_r: float,
    max_bars: int,
    scope: str,
    pair_lookback: int = 6,
    abs_mult: float = 1.5,
) -> List[dict]:
    """Executa uma configuração específica diretamente nas sessões e retorna lista completa de trades."""
    syms = ("WIN", "WDO") if scope == "WIN+WDO" else (("WIN",) if scope == "SO_WIN" else ("WDO",))
    f_req = 0
    for fn in active_filters:
        f_req |= 1 << F_IDX[fn]

    all_trades = []
    for di, sess in enumerate(sessions):
        date_str = dates[di]
        for sym in syms:
            pair_sym = "WDO" if sym == "WIN" else "WIN"
            rec = sess[sym]
            pair_rec = sess[pair_sym]
            bars = rec["bars"]
            walls = rec["walls"]
            busy_until = -1

            for bi in range(len(bars) - 1):
                if bi <= busy_until:
                    continue
                b = bars[bi]
                t_min = to_min(b["time"])
                if t_min < MIN_ENTRY_MIN or t_min > MAX_ENTRY_MIN:
                    continue

                w_dir_05, w_px, w_tier = wall_pierce_dir(sym, b, walls, min_tier=0.5)
                divs = b.get("divs", [])
                div_dirs = {dv["div_dir"] for dv in divs if dv.get("div_dir") in (1, -1)}

                valid_dirs = []
                for d in (1, -1):
                    g_w05 = (w_dir_05 == d)
                    g_w1 = g_w05 and (w_tier >= 1.0)
                    g_w2 = g_w05 and (w_tier >= 2.0)
                    g_div = (d in div_dirs)

                    f_mask = compute_filter_mask(sym, b, d, pair_rec, pair_lookback=pair_lookback, abs_mult=abs_mult)
                    abs_dp = bool(f_mask & (1 << 6))

                    if t_name == "G_W1":
                        trig = g_w1
                    elif t_name == "G_W2":
                        trig = g_w2
                    elif t_name == "G_W05":
                        trig = g_w05
                    elif t_name == "G_DIV":
                        trig = g_div
                    elif t_name == "G_UNION":
                        trig = g_w1 or g_div
                    elif t_name == "G_W1_ABS_OR_DIV":
                        trig = (g_w1 and abs_dp) or g_div
                    else:
                        trig = False

                    if trig and ((f_mask & f_req) == f_req):
                        res = simulate_exit_custom(sym, bars, bi, d, sl_mult, tp_mode, tp1_r, tp2_r, max_bars)
                        if res is not None:
                            valid_dirs.append((d, res))

                if len(valid_dirs) == 1:
                    d, res = valid_dirs[0]
                    exit_k, entry, exit_px, gross, net, r_net, reason = res
                    busy_until = exit_k
                    all_trades.append({
                        "di": di,
                        "date": date_str,
                        "sym": sym,
                        "time": b["time"],
                        "exit_time": bars[exit_k]["time"],
                        "dir": d,
                        "entry": entry,
                        "exit_px": exit_px,
                        "reason": reason,
                        "gross": gross,
                        "net": net,
                        "r_net": r_net,
                    })

    all_trades.sort(key=lambda x: (x["di"], x["time"], x["sym"]))
    return all_trades


def print_top_table(title: str, items: list, limit: int = 10) -> None:
    print(f"\n=== {title} (total={len(items)}) ===")
    if not items:
        print("  (nenhum candidato)")
        return
    hdr = (
        f"{'#':>2} {'Trigger':<15} {'Filtros':<30} {'Saida':<18} "
        f"{'N':>4} {'WR%':>5} {'PF_L':>5} {'Liq(R$)':>9} {'DD(R$)':>8} "
        f"{'Ret/DD':>6} {'H1_PF':>5} {'H2_PF':>5} {'Q+':>3} {'M+':>4} {'W/D PF':>11}"
    )
    print(hdr)
    print("-" * len(hdr))
    for idx, (t_name, f_lbl, ex_name, _, _, _, m, pf_w, pf_d) in enumerate(items[:limit], 1):
        wd_str = f"{pf_w:.2f}/{pf_d:.2f}" if pf_w is not None else "-"
        print(
            f"{idx:>2} {t_name:<15} {f_lbl:<30} {ex_name:<18} "
            f"{m['n']:>4} {m['wr']:>5.1f} {m['pf']:>5.2f} {m['net']:>+9.0f} {m['dd']:>8.0f} "
            f"{m['ret_dd']:>6.2f} {m['h1_pf']:>5.2f} {m['h2_pf']:>5.2f} {m['q_pos']:>2}/4 {m['m_pos']:>2}/12 {wd_str:>11}"
        )


def analyze_finalist(
    label: str,
    scope: str,
    cand: tuple,
    sessions: List[dict],
    dates: List[str],
    split_idx: int,
) -> None:
    t_name, f_lbl, ex_name, _, ei, _, _, _, _ = cand
    active_filters = [] if f_lbl == "RAW" else f_lbl.split("+")
    _, sl_m, tp_mode, tp1, tp2, max_b = EXITS[ei]

    trades = materialize_trades(
        sessions, dates, t_name, active_filters, sl_m, tp_mode, tp1, tp2, max_b, scope
    )
    day_months = [d[:7] for d in dates]
    all_months = sorted(set(day_months))

    print(f"\n==========================================================================")
    print(f"FINALISTA {label}: {t_name} | {f_lbl} | {ex_name} ({scope})")
    print(f"==========================================================================")
    st_all = summarize_trades(trades, len(dates))
    st_h1 = summarize_trades([t for t in trades if t["di"] < split_idx], split_idx)
    st_h2 = summarize_trades([t for t in trades if t["di"] >= split_idx], len(dates) - split_idx)
    print(f"ANO (224d): {st_all}")
    print(f"H1  (112d): {st_h1}")
    print(f"H2  (112d): {st_h2}")

    # Trimestres & Meses
    by_m = defaultdict(list)
    for t in trades:
        by_m[t["date"][:7]].append(t)

    print("\n--- Breakdown Mensal (12 meses) ---")
    print(f"{'Mes':<8} {'N':>4} {'WR%':>6} {'PF_L':>6} {'Liq(R$)':>9}")
    for m in all_months:
        ts = by_m[m]
        n = len(ts)
        wins = sum(1 for x in ts if x["net"] > 0)
        gw = sum(x["net"] for x in ts if x["net"] > 0)
        gl = abs(sum(x["net"] for x in ts if x["net"] < 0))
        net = sum(x["net"] for x in ts)
        pf = (gw / gl) if gl > 0 else (99.0 if gw > 0 else 0.0)
        wr = (100.0 * wins / n) if n else 0.0
        print(f"{m:<8} {n:>4} {wr:>6.1f} {pf:>6.2f} {net:>+9.0f}")

    # Trimestres
    print("\n--- Breakdown Trimestral ---")
    for qi, qm in enumerate((("01", "02", "03"), ("04", "05", "06"), ("07", "08", "09"), ("10", "11", "12")), 1):
        ts = [t for t in trades if t["date"][5:7] in qm]
        gw = sum(x["net"] for x in ts if x["net"] > 0)
        gl = abs(sum(x["net"] for x in ts if x["net"] < 0))
        net = sum(x["net"] for x in ts)
        pf = (gw / gl) if gl > 0 else (99.0 if gw > 0 else 0.0)
        print(f"Q{qi} ({','.join(qm)}): n={len(ts):>3} | PF_L={pf:.2f} | Liq=R$ {net:+.0f}")

    # Platô de vizinhança
    print("\n--- Teste de Plato / Sensibilidade (SL x TP x Lookback/Abs) ---")
    sl_grid = [round(max(0.6, sl_m - 0.2), 1), sl_m, round(sl_m + 0.2, 1)]
    if tp_mode == "fixed":
        tp_grid = [round(max(1.0, tp1 - 0.3), 1), tp1, round(tp1 + 0.3, 1)]
    else:
        tp_grid = [tp1]  # escalado abaixo
    lb_grid = [4, 6, 8]  # 20m, 30m, 40m
    pass_cnt = 0
    tot_cnt = 0
    for s_val in sl_grid:
        tp_iter = tp_grid if tp_mode == "fixed" else [round(tp1 - 0.2, 1), tp1, round(tp1 + 0.2, 1)]
        for tp_val in tp_iter:
            tp2_val = tp2 + (tp_val - tp1) if tp_mode == "partial" else 0.0
            for lb in lb_grid:
                tot_cnt += 1
                ts_n = materialize_trades(
                    sessions, dates, t_name, active_filters, s_val, tp_mode, tp_val, tp2_val, max_b, scope, pair_lookback=lb
                )
                tuples_n = [(x["di"], 0, x["net"], x["gross"], x["r_net"]) for x in ts_n]
                mn = fast_metrics(tuples_n, day_months, all_months, split_idx)
                ok = mn["h1_pf"] >= 1.15 and mn["h2_pf"] >= 1.15 and mn["ret_dd"] >= 3.5
                if ok:
                    pass_cnt += 1
                print(
                    f"  SL={s_val:.1f} TP={tp_val:.1f}{('/'+str(round(tp2_val,1))) if tp_mode=='partial' else ''} LB={lb*5}m -> "
                    f"N={mn['n']:>3} PF={mn['pf']:.2f} Ret/DD={mn['ret_dd']:.2f} H1={mn['h1_pf']:.2f} H2={mn['h2_pf']:.2f} [{'OK' if ok else 'FRACO'}]"
                )
    print(f"Plato: {pass_cnt}/{tot_cnt} vizinhos solidos (H1>=1.15, H2>=1.15, Ret/DD>=3.5)")

    # Últimos 30 pregões
    print("\n--- Ultimos 30 pregoes ---")
    last30 = dates[-30:]
    by_d = defaultdict(list)
    for t in trades:
        if t["date"] >= last30[0]:
            by_d[t["date"]].append(t)
    print(f"{'Data':<12} {'N':>3} {'WIN_N':>5} {'WDO_N':>5} {'Liq(R$)':>9}")
    for d in last30:
        ts = by_d[d]
        wn = sum(1 for x in ts if x["sym"] == "WIN")
        dn = sum(1 for x in ts if x["sym"] == "WDO")
        net_d = sum(x["net"] for x in ts)
        print(f"{d:<12} {len(ts):>3} {wn:>5} {dn:>5} {net_d:>+9.0f}")


def main() -> None:
    print(f"[LOAD] {PKL_PATH}")
    with open(PKL_PATH, "rb") as f:
        data = pickle.load(f)
    sessions = data["sessions"]
    dates = data["dates"]
    split_idx = data["split_idx"]
    print(f"[DATA] {len(sessions)} sessoes ({dates[0]} .. {dates[-1]}), split_idx={split_idx}")

    enrich_extra_causal(sessions)
    winners, near_miss = run_grid_search(sessions, dates, split_idx)

    print_top_table("VENCEDORES WIN+WDO (Portao Completo)", winners["WIN+WDO"], 15)
    print_top_table("VENCEDORES SO WIN (Portao Completo)", winners["SO_WIN"], 15)
    print_top_table("VENCEDORES SO WDO (Portao Completo)", winners["SO_WDO"], 10)

    if not winners["WIN+WDO"]:
        print_top_table("QUASE-LÁ WIN+WDO (Ret/DD>=3.5, H1&H2>=1.15)", near_miss["WIN+WDO"], 10)
    if not winners["SO_WIN"]:
        print_top_table("QUASE-LÁ SO WIN (Ret/DD>=3.5, H1&H2>=1.15)", near_miss["SO_WIN"], 10)

    if winners["WIN+WDO"]:
        analyze_finalist("#1 WIN+WDO", "WIN+WDO", winners["WIN+WDO"][0], sessions, dates, split_idx)
    if winners["SO_WIN"]:
        analyze_finalist("#1 SO WIN", "SO_WIN", winners["SO_WIN"][0], sessions, dates, split_idx)


if __name__ == "__main__":
    main()
