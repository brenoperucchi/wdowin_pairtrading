# -*- coding: utf-8 -*-
"""
Fase 7 — SL/TP Estruturais em Walls & MidWalls + Regime de Gamma (POS vs NEG).

Completamente isolado em research/convergencia_causal/ (nenhuma alteração em produção).
Avalia:
  - Bloco A: Diagnóstico de Regime de Gamma (POS vs NEG, Above/Below Flip, Alinhamento do Par) no Campeão Fase 6.
  - Bloco B: Motor de SL e TP Estruturais ancorados em Walls/MidWalls (3 sinais x 6 SL x 9 TP).
  - Bloco C: Gestão Adaptativa por Regime de Gamma (POS vs NEG) + filtros de regime.
  - Bloco D: Teste de Platô + Paridade Barra-a-Barra em JSON Bruto (sinal, gex_regime_bar, above_flip, sl_px, tp_px).
"""
import os
import sys
import json
import time
import pickle
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
CURR = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if CURR not in sys.path:
    sys.path.insert(0, CURR)

import core.setups_live as setups_live
setups_live.trades_for = lambda *a, **kw: []

from core.gex_live_dealer_engine import GexLiveDealerEngine
from phase0_audit_and_build import make_prefix_payload, build_asset_record
from phase1_discovery_h1 import (
    PKL_PATH,
    COST_BRL,
    MULT_BRL,
    TICK,
    round_tick,
    to_min,
    pair_wall_stats,
    vwap_dist_ok,
)
from phase5_walls_absorption_m5_m1 import wall_pierce_dir
from phase6_systematic_search import (
    MIN_ENTRY_MIN,
    MAX_ENTRY_MIN,
    enrich_extra_causal,
    fast_metrics,
)

RAW_DIR = os.path.join(ROOT, "data", "processed", "gex_historical_sessions_v1")
TEST_DATES = ["2026-02-12", "2026-05-12", "2026-08-14", "2026-10-27"]

SL_MODES = [
    "SL_ATR10",
    "SL_WALL_ANY_B20",
    "SL_WALL_ANY_B35",
    "SL_WALL1_B20",
    "SL_WALL1_B35",
    "SL_BAR_WALL_B15",
]

TP_MODES = [
    "TP_1.5R",
    "TP_1.2R",
    "TP_NEXT_ANY_F15",
    "TP_NEXT_ANY_F25",
    "TP_NEXT_WALL1_F20",
    "TP_CAP_ANY_1.5R",
    "TP_CAP_ANY_2.0R",
    "TP_PARTIAL_MID_W1",
    "TP_VWAP_OR_WALL",
]

SIG_MODES = ["SIG_CHAMP", "SIG_NO_VWAP", "SIG_W1_ONLY"]


def extract_wall_levels(walls: List[dict], sym: str) -> Tuple[List[float], List[float]]:
    """Extrai listas ordenadas de níveis únicos (lvls_all tier>=0.5, lvls_w1 tier>=1.0)."""
    tick = TICK[sym]
    raw_all = sorted(float(w["price"]) for w in walls if float(w.get("price") or 0.0) > 0.0)
    raw_w1 = sorted(
        float(w["price"])
        for w in walls
        if float(w.get("price") or 0.0) > 0.0 and float(w.get("_tier") or 0.0) >= 1.0
    )

    def dedup(arr: List[float]) -> List[float]:
        out = []
        for p in arr:
            if not out or abs(p - out[-1]) >= tick:
                out.append(p)
        return out

    return dedup(raw_all), dedup(raw_w1)


def compute_sl_tp_levels(
    sym: str,
    b: dict,
    entry: float,
    d: int,
    lvls_all: List[float],
    lvls_w1: List[float],
    w_dir_10: int,
    w_px_10: float,
    w_dir_05: int,
    w_px_05: float,
    sl_cfg: str,
    tp_cfg: str,
    sl_buf_override: Optional[float] = None,
    tp_param_override: Optional[float] = None,
) -> Optional[dict]:
    """
    Calcula (sl_px, sl_dist, tp_mode, tp1_px, tp2_px) estruturais ancorados em Walls/MidWalls.
    Retorna None se o filtro estrutural de espaço bloquear a entrada.
    """
    atr = float(b.get("atr14") or 0.0)
    if atr <= 0.0:
        return None
    tick = TICK[sym]

    # --- 1. Cálculo de SL ---
    def pick_behind_level(lvls: List[float], buf_atr: float, pref_w_dir: int, pref_w_px: float) -> float:
        anchor = None
        if pref_w_dir == d and pref_w_px > 0.0 and ((entry - pref_w_px) * d >= -0.25 * atr):
            anchor = pref_w_px
        else:
            if d == 1:
                cands = [p for p in lvls if p <= entry]
                if cands:
                    anchor = cands[-1]
            else:
                cands = [p for p in lvls if p >= entry]
                if cands:
                    anchor = cands[0]
        if anchor is None:
            dist = 1.0 * atr
        else:
            raw_sl = anchor - d * buf_atr * atr
            dist = (entry - raw_sl) * d
        dist = max(0.6 * atr, min(1.8 * atr, dist))
        return max(round_tick(dist, sym), tick)

    if sl_cfg == "SL_ATR10":
        sl_dist = max(round_tick(1.0 * atr, sym), tick)
    elif sl_cfg == "SL_WALL_ANY_B20":
        buf = sl_buf_override if sl_buf_override is not None else 0.20
        sl_dist = pick_behind_level(lvls_all, buf, w_dir_05, w_px_05)
    elif sl_cfg == "SL_WALL_ANY_B35":
        buf = sl_buf_override if sl_buf_override is not None else 0.35
        sl_dist = pick_behind_level(lvls_all, buf, w_dir_05, w_px_05)
    elif sl_cfg == "SL_WALL1_B20":
        buf = sl_buf_override if sl_buf_override is not None else 0.20
        sl_dist = pick_behind_level(lvls_w1, buf, w_dir_10, w_px_10)
    elif sl_cfg == "SL_WALL1_B35":
        buf = sl_buf_override if sl_buf_override is not None else 0.35
        sl_dist = pick_behind_level(lvls_w1, buf, w_dir_10, w_px_10)
    elif sl_cfg == "SL_BAR_WALL_B15":
        buf = sl_buf_override if sl_buf_override is not None else 0.15
        bar_ext = float(b["low"]) if d == 1 else float(b["high"])
        if w_dir_05 == d and w_px_05 > 0.0:
            anchor = min(bar_ext, w_px_05) if d == 1 else max(bar_ext, w_px_05)
        else:
            anchor = bar_ext
        raw_sl = anchor - d * buf * atr
        dist = max(0.6 * atr, min(1.8 * atr, (entry - raw_sl) * d))
        sl_dist = max(round_tick(dist, sym), tick)
    else:
        sl_dist = max(round_tick(1.0 * atr, sym), tick)

    sl_px = round_tick(entry - d * sl_dist, sym)

    # --- 2. Cálculo de TP ---
    def ahead_levels(lvls: List[float]) -> List[float]:
        if d == 1:
            return [p for p in lvls if p > entry]
        return [p for p in reversed(lvls) if p < entry]

    def pick_next_level_tp(lvls: List[float], fbuf: float, min_r: float, cap_r: float) -> float:
        for p in ahead_levels(lvls):
            cand = round_tick(p - d * fbuf * atr, sym)
            dist = (cand - entry) * d
            if dist >= min_r * sl_dist and dist <= 3.0 * sl_dist:
                return cand
        return round_tick(entry + d * cap_r * sl_dist, sym)

    if tp_cfg == "TP_1.5R":
        r_t = tp_param_override if tp_param_override is not None else 1.5
        return {"sl_px": sl_px, "sl_dist": sl_dist, "tp_mode": "fixed", "tp1_px": round_tick(entry + d * r_t * sl_dist, sym), "tp2_px": 0.0}

    if tp_cfg == "TP_1.2R":
        r_t = tp_param_override if tp_param_override is not None else 1.2
        return {"sl_px": sl_px, "sl_dist": sl_dist, "tp_mode": "fixed", "tp1_px": round_tick(entry + d * r_t * sl_dist, sym), "tp2_px": 0.0}

    if tp_cfg == "TP_NEXT_ANY_F15":
        min_r = tp_param_override if tp_param_override is not None else 0.8
        tp1_px = pick_next_level_tp(lvls_all, 0.15, min_r=min_r, cap_r=2.5)
        return {"sl_px": sl_px, "sl_dist": sl_dist, "tp_mode": "fixed", "tp1_px": tp1_px, "tp2_px": 0.0}

    if tp_cfg == "TP_NEXT_ANY_F25":
        min_r = tp_param_override if tp_param_override is not None else 0.8
        tp1_px = pick_next_level_tp(lvls_all, 0.25, min_r=min_r, cap_r=2.5)
        return {"sl_px": sl_px, "sl_dist": sl_dist, "tp_mode": "fixed", "tp1_px": tp1_px, "tp2_px": 0.0}

    if tp_cfg == "TP_NEXT_WALL1_F20":
        min_r = tp_param_override if tp_param_override is not None else 0.8
        tp1_px = pick_next_level_tp(lvls_w1, 0.20, min_r=min_r, cap_r=3.0)
        return {"sl_px": sl_px, "sl_dist": sl_dist, "tp_mode": "fixed", "tp1_px": tp1_px, "tp2_px": 0.0}

    if tp_cfg in ("TP_CAP_ANY_1.5R", "TP_CAP_ANY_2.0R"):
        base_r = 1.5 if tp_cfg == "TP_CAP_ANY_1.5R" else 2.0
        if tp_param_override is not None:
            base_r = tp_param_override
        aheads = ahead_levels(lvls_all)
        target_dist = base_r * sl_dist
        if aheads:
            nearest_wall_dist = (aheads[0] - entry) * d - 0.15 * atr
            if nearest_wall_dist < 0.65 * sl_dist:
                return None
            target_dist = min(target_dist, nearest_wall_dist)
        tp1_px = round_tick(entry + d * max(target_dist, tick), sym)
        return {"sl_px": sl_px, "sl_dist": sl_dist, "tp_mode": "fixed", "tp1_px": tp1_px, "tp2_px": 0.0}

    if tp_cfg == "TP_PARTIAL_MID_W1":
        min_r = tp_param_override if tp_param_override is not None else 0.7
        aheads_all = ahead_levels(lvls_all)
        tp1_px = None
        for p in aheads_all:
            cand = round_tick(p - d * 0.15 * atr, sym)
            dist = (cand - entry) * d
            if dist >= min_r * sl_dist and dist <= 2.5 * sl_dist:
                tp1_px = cand
                break
        if tp1_px is None:
            tp1_px = round_tick(entry + d * 1.2 * sl_dist, sym)
        tp1_dist = (tp1_px - entry) * d

        tp2_px = None
        for p in ahead_levels(lvls_w1):
            cand = round_tick(p - d * 0.15 * atr, sym)
            dist = (cand - entry) * d
            if dist >= tp1_dist + max(0.3 * sl_dist, tick) and dist <= 3.0 * sl_dist:
                tp2_px = cand
                break
        if tp2_px is None:
            tp2_px = round_tick(entry + d * max(2.2 * sl_dist, tp1_dist + 0.5 * sl_dist), sym)
        return {"sl_px": sl_px, "sl_dist": sl_dist, "tp_mode": "partial", "tp1_px": tp1_px, "tp2_px": tp2_px}

    if tp_cfg == "TP_VWAP_OR_WALL":
        min_r = tp_param_override if tp_param_override is not None else 0.7
        obs_dists = []
        vwap_px = float(b.get("vwap_inc") or 0.0)
        if vwap_px > 0.0 and (vwap_px - entry) * d > 0.0:
            obs_dists.append((vwap_px - entry) * d - 0.10 * atr)
        aheads = ahead_levels(lvls_all)
        if aheads:
            obs_dists.append((aheads[0] - entry) * d - 0.15 * atr)
        if obs_dists:
            first_obs = min(obs_dists)
            if first_obs < min_r * sl_dist:
                return None
            tp_dist = min(first_obs, 2.5 * sl_dist)
        else:
            tp_dist = 2.0 * sl_dist
        tp1_px = round_tick(entry + d * max(tp_dist, tick), sym)
        return {"sl_px": sl_px, "sl_dist": sl_dist, "tp_mode": "fixed", "tp1_px": tp1_px, "tp2_px": 0.0}

    return None


def simulate_exit_wall_structural(
    sym: str,
    bars: List[dict],
    bi: int,
    d: int,
    lvls_all: List[float],
    lvls_w1: List[float],
    w_dir_10: int,
    w_px_10: float,
    w_dir_05: int,
    w_px_05: float,
    sl_cfg: str,
    tp_cfg: str,
    sl_buf_override: Optional[float] = None,
    tp_param_override: Optional[float] = None,
) -> Optional[Tuple[int, float, float, float, float, float, str, float, float]]:
    """Executa simulação realista barra-a-barra para SL/TP estruturais em Walls & MidWalls."""
    n_bars = len(bars)
    if bi + 1 >= n_bars:
        return None
    b = bars[bi]
    entry = float(bars[bi + 1]["open"])
    lvl_spec = compute_sl_tp_levels(
        sym, b, entry, d, lvls_all, lvls_w1,
        w_dir_10, w_px_10, w_dir_05, w_px_05,
        sl_cfg, tp_cfg, sl_buf_override, tp_param_override,
    )
    if lvl_spec is None:
        return None

    sl_px = lvl_spec["sl_px"]
    sl_dist = lvl_spec["sl_dist"]
    tp_mode = lvl_spec["tp_mode"]
    tp1_px = lvl_spec["tp1_px"]
    tp2_px = lvl_spec["tp2_px"]

    mult = MULT_BRL[sym]
    cost = COST_BRL[sym]
    risk_brl = sl_dist * mult
    if risk_brl <= 0.0:
        return None

    if tp_mode == "fixed":
        for k in range(bi + 1, n_bars):
            bk = bars[k]
            lo = float(bk["low"])
            hi = float(bk["high"])
            op = float(bk["open"])
            if (d == 1 and lo <= sl_px) or (d == -1 and hi >= sl_px):
                fill = op if (k > bi + 1 and ((d == 1 and op < sl_px) or (d == -1 and op > sl_px))) else sl_px
                gross = (fill - entry) * d * mult
                net = gross - cost
                return (k, entry, fill, gross, net, net / risk_brl, "SL", sl_px, tp1_px)
            if (d == 1 and hi >= tp1_px) or (d == -1 and lo <= tp1_px):
                fill = op if (k > bi + 1 and ((d == 1 and op > tp1_px) or (d == -1 and op < tp1_px))) else tp1_px
                gross = (fill - entry) * d * mult
                net = gross - cost
                return (k, entry, fill, gross, net, net / risk_brl, "TP", sl_px, tp1_px)
        cl = float(bars[-1]["close"])
        gross = (cl - entry) * d * mult
        net = gross - cost
        return (n_bars - 1, entry, cl, gross, net, net / risk_brl, "EOD", sl_px, tp1_px)

    # Modo parcial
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
            return (k, entry, fill, gross, net, net / risk_brl, reason, sl_px, tp2_px)

        if not took_p1:
            if (d == 1 and hi >= tp1_px) or (d == -1 and lo <= tp1_px):
                fill1 = op if (k > bi + 1 and ((d == 1 and op > tp1_px) or (d == -1 and op < tp1_px))) else tp1_px
                realized_pts += 0.5 * (fill1 - entry) * d
                rem = 0.5
                took_p1 = True
                sl_cur = entry
                continue
        else:
            if (d == 1 and hi >= tp2_px) or (d == -1 and lo <= tp2_px):
                fill2 = op if (k > bi + 1 and ((d == 1 and op > tp2_px) or (d == -1 and op < tp2_px))) else tp2_px
                realized_pts += 0.5 * (fill2 - entry) * d
                gross = realized_pts * mult
                net = gross - cost
                return (k, entry, fill2, gross, net, net / risk_brl, "TP2", sl_px, tp2_px)

    cl = float(bars[-1]["close"])
    realized_pts += rem * (cl - entry) * d
    gross = realized_pts * mult
    net = gross - cost
    return (n_bars - 1, entry, cl, gross, net, net / risk_brl, "EOD", sl_px, tp2_px)


def eval_bar_signal_mode(
    sym: str,
    b: dict,
    walls: List[dict],
    pair_rec: dict,
    sig_mode: str,
    pair_lookback: int = 6,
) -> Tuple[int, int, float, int, float]:
    """
    Avalia sinal causal na barra fechada b conforme sig_mode:
      - SIG_CHAMP:   G_UNION + PAR2_30 + ABS_DELTA + VWAP08
      - SIG_NO_VWAP: G_UNION + PAR2_30 + ABS_DELTA
      - SIG_W1_ONLY: G_W1    + PAR2_30 + ABS_DELTA + VWAP08
    Retorna (d_final, w_dir_10, w_px_10, w_dir_05, w_px_05).
    """
    t_min = to_min(b["time"])
    if t_min < MIN_ENTRY_MIN or t_min > MAX_ENTRY_MIN:
        return (0, 0, 0.0, 0, 0.0)

    w_dir_05, w_px_05, w_tier = wall_pierce_dir(sym, b, walls, min_tier=0.5)
    w_dir_10 = w_dir_05 if (w_dir_05 != 0 and w_tier >= 1.0) else 0
    w_px_10 = w_px_05 if w_dir_10 != 0 else 0.0
    div_dirs = {dv["div_dir"] for dv in b.get("divs", []) if dv.get("div_dir") in (1, -1)}

    valid = []
    for d in (1, -1):
        if sig_mode == "SIG_W1_ONLY":
            trig = (w_dir_10 == d)
        else:
            trig = (w_dir_10 == d) or (d in div_dirs)
        if not trig:
            continue

        opp30, _, _, _ = pair_wall_stats(b["time"], d, pair_rec, lookback_bars=pair_lookback)
        if opp30 < 2.0:
            continue
        if (d * float(b.get("delta_bar", 0.0) or 0.0)) >= 0.0:
            continue
        if sig_mode != "SIG_NO_VWAP":
            if not vwap_dist_ok(b, d, min_atr=0.8):
                continue
        valid.append(d)

    d_final = valid[0] if len(valid) == 1 else 0
    return (d_final, w_dir_10, w_px_10, w_dir_05, w_px_05)


_SIGNAL_CACHE = {}


def build_signal_cache(sessions: List[dict], sig_mode: str, pair_lookback: int = 6) -> dict:
    """Pré-computa níveis de Wall/MidWall e eventos candidatos por (sym, di) uma única vez."""
    key = (id(sessions), sig_mode, pair_lookback)
    if key in _SIGNAL_CACHE:
        return _SIGNAL_CACHE[key]

    cache = {"WIN": [], "WDO": []}
    for di, sess in enumerate(sessions):
        for sym in ("WIN", "WDO"):
            pair_sym = "WDO" if sym == "WIN" else "WIN"
            rec = sess[sym]
            pair_rec = sess[pair_sym]
            bars = rec["bars"]
            walls = rec["walls"]
            lvls_all, lvls_w1 = extract_wall_levels(walls, sym)
            cands = []
            for bi in range(len(bars) - 1):
                b = bars[bi]
                d, w_dir_10, w_px_10, w_dir_05, w_px_05 = eval_bar_signal_mode(
                    sym, b, walls, pair_rec, sig_mode, pair_lookback=pair_lookback
                )
                if d == 0:
                    continue
                gex_reg = str(b.get("gex_regime_bar", "UNK"))
                above_flip = bool(b.get("above_flip", False))
                norm_g = float(b.get("gex_norm_gamma", 0.0) or 0.0)
                p_idx = pair_rec["t_map"].get(b["time"])
                pair_reg = str(pair_rec["bars"][p_idx].get("gex_regime_bar", "UNK")) if p_idx is not None else "UNK"
                cands.append((bi, d, w_dir_10, w_px_10, w_dir_05, w_px_05, gex_reg, above_flip, norm_g, pair_reg))
            cache[sym].append((lvls_all, lvls_w1, cands))

    _SIGNAL_CACHE[key] = cache
    return cache


def run_strategy(
    sessions: List[dict],
    dates: List[str],
    sig_mode: str,
    sl_cfg_pos: str,
    tp_cfg_pos: str,
    sl_cfg_neg: Optional[str] = None,
    tp_cfg_neg: Optional[str] = None,
    regime_filter: str = "ALL",
    scope: str = "WIN+WDO",
    pair_lookback: int = 6,
    sl_buf_override: Optional[float] = None,
    tp_param_override: Optional[float] = None,
) -> List[dict]:
    """Executa uma estratégia com SL/TP estruturais e adaptação/filtro opcional de Gamma."""
    if sl_cfg_neg is None:
        sl_cfg_neg = sl_cfg_pos
    if tp_cfg_neg is None:
        tp_cfg_neg = tp_cfg_pos

    cache = build_signal_cache(sessions, sig_mode, pair_lookback=pair_lookback)
    syms = ("WIN", "WDO") if scope == "WIN+WDO" else (("WIN",) if scope == "SO_WIN" else ("WDO",))
    trades = []

    for di, sess in enumerate(sessions):
        dt = dates[di]
        for sym in syms:
            bars = sess[sym]["bars"]
            lvls_all, lvls_w1, cands = cache[sym][di]
            if not cands:
                continue
            busy_until = -1

            for bi, d, w_dir_10, w_px_10, w_dir_05, w_px_05, gex_reg, above_flip, norm_g, pair_reg in cands:
                if bi <= busy_until:
                    continue

                if regime_filter == "ONLY_POS" and gex_reg != "POS":
                    continue
                if regime_filter == "ONLY_NEG" and gex_reg != "NEG":
                    continue
                if regime_filter == "ABOVE_FLIP" and not above_flip:
                    continue
                if regime_filter == "BELOW_FLIP" and above_flip:
                    continue

                if gex_reg == "POS":
                    sl_cfg, tp_cfg = sl_cfg_pos, tp_cfg_pos
                else:
                    sl_cfg, tp_cfg = sl_cfg_neg, tp_cfg_neg

                res = simulate_exit_wall_structural(
                    sym, bars, bi, d, lvls_all, lvls_w1,
                    w_dir_10, w_px_10, w_dir_05, w_px_05,
                    sl_cfg, tp_cfg,
                    sl_buf_override=sl_buf_override,
                    tp_param_override=tp_param_override,
                )
                if res is None:
                    continue

                b = bars[bi]
                exit_k, entry, exit_px, gross, net, r_net, reason, sl_px, tp_px = res
                busy_until = exit_k
                trades.append({
                    "di": di,
                    "bi": bi,
                    "date": dt,
                    "sym": sym,
                    "time": b["time"],
                    "exit_time": bars[exit_k]["time"],
                    "dir": d,
                    "entry": entry,
                    "sl_px": sl_px,
                    "tp_px": tp_px,
                    "exit_px": exit_px,
                    "reason": reason,
                    "gross": gross,
                    "net": net,
                    "r_net": r_net,
                    "gex_reg": gex_reg,
                    "above_flip": above_flip,
                    "norm_g": norm_g,
                    "pair_reg": pair_reg,
                })

    trades.sort(key=lambda x: (x["di"], x["time"], x["sym"]))
    return trades


def score_trade_list(
    trades: List[dict],
    dates: List[str],
    split_idx: int,
    include_wd: bool = True,
) -> dict:
    day_months = [d[:7] for d in dates]
    all_months = sorted(set(day_months))
    tuples_all = [(t["di"], 0, t["net"], t["gross"], t["r_net"]) for t in trades]
    m_all = fast_metrics(tuples_all, day_months, all_months, split_idx)
    if include_wd:
        tw = [(t["di"], 0, t["net"], t["gross"], t["r_net"]) for t in trades if t["sym"] == "WIN"]
        td = [(t["di"], 0, t["net"], t["gross"], t["r_net"]) for t in trades if t["sym"] == "WDO"]
        mw = fast_metrics(tw, day_months, all_months, split_idx)
        md = fast_metrics(td, day_months, all_months, split_idx)
        m_all["pf_w"] = mw["pf"]
        m_all["pf_d"] = md["pf"]
        m_all["nw"] = mw["n"]
        m_all["nd"] = md["n"]
        m_all["net_w"] = mw["net"]
        m_all["net_d"] = md["net"]
    return m_all


def passes_gate(m: dict, scope: str) -> bool:
    min_n = 180 if scope == "WIN+WDO" else 120
    if m["n"] < min_n:
        return False
    if m["ret_dd"] < 5.0:
        return False
    if m["h1_pf"] < 1.25 or m["h2_pf"] < 1.25:
        return False
    if m["q_pos"] < 3 or m["m_pos"] < 9:
        return False
    if scope == "WIN+WDO":
        if m.get("pf_w", 0.0) < 1.20 or m.get("pf_d", 0.0) < 1.20:
            return False
    return True


def block_a_gamma_diagnosis(sessions: List[dict], dates: List[str], split_idx: int) -> None:
    print("\n===============================================================================")
    print("BLOCO A - DIAGNOSTICO DE REGIME DE GAMMA NO CAMPEAO FASE 6")
    print("===============================================================================")

    for title, scope, tp_cfg in (
        ("WIN+WDO (SL 1.0 ATR / TP 1.5R)", "WIN+WDO", "TP_1.5R"),
        ("SO WIN  (SL 1.0 ATR / TP 1.2R)", "SO_WIN", "TP_1.2R"),
    ):
        trades = run_strategy(sessions, dates, "SIG_CHAMP", "SL_ATR10", tp_cfg, scope=scope)
        print(f"\n--- {title} ---")
        hdr = f"{'Recorte':<18} {'N':>4} {'WR%':>5} {'PF_L':>5} {'Liq(R$)':>9} {'DD(R$)':>8} {'Ret/DD':>6} {'H1_PF':>5} {'H2_PF':>5} {'Q+':>4} {'M+':>5} {'W/D PF':>11}"
        print(hdr)
        print("-" * len(hdr))

        slices = [
            ("ALL", trades),
            ("GEX=POS", [t for t in trades if t["gex_reg"] == "POS"]),
            ("GEX=NEG", [t for t in trades if t["gex_reg"] == "NEG"]),
            ("ABOVE_FLIP", [t for t in trades if t["above_flip"]]),
            ("BELOW_FLIP", [t for t in trades if not t["above_flip"]]),
            ("NORM_GAMMA>0", [t for t in trades if t["norm_g"] > 0.0]),
            ("NORM_GAMMA<=0", [t for t in trades if t["norm_g"] <= 0.0]),
            ("PAIR_POS", [t for t in trades if t["pair_reg"] == "POS"]),
            ("PAIR_NEG", [t for t in trades if t["pair_reg"] == "NEG"]),
            ("BOTH_POS", [t for t in trades if t["gex_reg"] == "POS" and t["pair_reg"] == "POS"]),
            ("BOTH_NEG", [t for t in trades if t["gex_reg"] == "NEG" and t["pair_reg"] == "NEG"]),
            ("MIXED_REGIME", [t for t in trades if t["gex_reg"] != t["pair_reg"]]),
        ]
        for lbl, sub in slices:
            m = score_trade_list(sub, dates, split_idx, include_wd=(scope == "WIN+WDO"))
            wd = f"{m['pf_w']:.2f}/{m['pf_d']:.2f}" if scope == "WIN+WDO" else "-"
            print(
                f"{lbl:<18} {m['n']:>4} {m['wr']:>5.1f} {m['pf']:>5.2f} {m['net']:>+9.0f} "
                f"{m['dd']:>8.0f} {m['ret_dd']:>6.2f} {m['h1_pf']:>5.2f} {m['h2_pf']:>5.2f} "
                f"{m['q_pos']:>2}/4 {m['m_pos']:>2}/12 {wd:>11}"
            )


def block_b_wall_structural_sweep(sessions: List[dict], dates: List[str], split_idx: int):
    print("\n===============================================================================")
    print("BLOCO B - SL E TP ESTRUTURAIS ANCORADOS EM WALLS / MIDWALLS (162 CONFIGS)")
    print("===============================================================================")
    t0 = time.time()
    results = {"WIN+WDO": [], "SO_WIN": []}
    all_rows = {"WIN+WDO": [], "SO_WIN": []}

    for sig in SIG_MODES:
        for sl_c in SL_MODES:
            for tp_c in TP_MODES:
                t_dual = run_strategy(sessions, dates, sig, sl_c, tp_c, scope="WIN+WDO")
                t_win = [t for t in t_dual if t["sym"] == "WIN"]

                m_dual = score_trade_list(t_dual, dates, split_idx, include_wd=True)
                m_win = score_trade_list(t_win, dates, split_idx, include_wd=False)

                row_d = (sig, sl_c, tp_c, m_dual)
                row_w = (sig, sl_c, tp_c, m_win)
                all_rows["WIN+WDO"].append(row_d)
                all_rows["SO_WIN"].append(row_w)

                if passes_gate(m_dual, "WIN+WDO"):
                    results["WIN+WDO"].append(row_d)
                if passes_gate(m_win, "SO_WIN"):
                    results["SO_WIN"].append(row_w)

    print(f"[BLOCO B] 162 configs avaliadas em {time.time() - t0:.2f}s")
    for sc in ("WIN+WDO", "SO_WIN"):
        results[sc].sort(key=lambda x: (x[3]["ret_dd"], x[3]["pf"], x[3]["net"]), reverse=True)
        all_rows[sc].sort(key=lambda x: (x[3]["ret_dd"], x[3]["pf"], x[3]["net"]), reverse=True)

        print(f"\n=== TOP 15 APROVADOS ({sc} - total={len(results[sc])}) ===")
        hdr = f"{'#':>2} {'Sinal':<12} {'SL':<16} {'TP':<18} {'N':>4} {'WR%':>5} {'PF_L':>5} {'Liq(R$)':>8} {'DD(R$)':>7} {'Ret/DD':>6} {'H1_PF':>5} {'H2_PF':>5} {'Q+':>4} {'M+':>5} {'W/D PF':>11}"
        print(hdr)
        print("-" * len(hdr))
        show = results[sc][:15] if results[sc] else all_rows[sc][:10]
        for idx, (sig, sl_c, tp_c, m) in enumerate(show, 1):
            wd = f"{m['pf_w']:.2f}/{m['pf_d']:.2f}" if sc == "WIN+WDO" else "-"
            tag = "" if results[sc] else " [NAO PASSOU]"
            print(
                f"{idx:>2} {sig:<12} {sl_c:<16} {tp_c:<18} {m['n']:>4} {m['wr']:>5.1f} {m['pf']:>5.2f} "
                f"{m['net']:>+8.0f} {m['dd']:>7.0f} {m['ret_dd']:>6.2f} {m['h1_pf']:>5.2f} {m['h2_pf']:>5.2f} "
                f"{m['q_pos']:>2}/4 {m['m_pos']:>2}/12 {wd:>11}{tag}"
            )
    return results, all_rows


def block_c_gamma_adaptive(sessions: List[dict], dates: List[str], split_idx: int):
    print("\n===============================================================================")
    print("BLOCO C - MELHORES ESTRUTURAIS POR REGIME (POS vs NEG) E REGRAS ADAPTATIVAS")
    print("===============================================================================")

    for scope in ("WIN+WDO", "SO_WIN"):
        best_pos = []
        best_neg = []
        for sig in ("SIG_CHAMP", "SIG_NO_VWAP"):
            for sl_c in SL_MODES:
                for tp_c in TP_MODES:
                    t_pos = run_strategy(sessions, dates, sig, sl_c, tp_c, regime_filter="ONLY_POS", scope=scope)
                    t_neg = run_strategy(sessions, dates, sig, sl_c, tp_c, regime_filter="ONLY_NEG", scope=scope)
                    mp = score_trade_list(t_pos, dates, split_idx, include_wd=(scope == "WIN+WDO"))
                    mn = score_trade_list(t_neg, dates, split_idx, include_wd=(scope == "WIN+WDO"))
                    if mp["n"] >= 60 and mp["h1_pf"] >= 1.15 and mp["h2_pf"] >= 1.15:
                        best_pos.append((sig, sl_c, tp_c, mp))
                    if mn["n"] >= 60 and mn["h1_pf"] >= 1.15 and mn["h2_pf"] >= 1.15:
                        best_neg.append((sig, sl_c, tp_c, mn))

        best_pos.sort(key=lambda x: (x[3]["ret_dd"], x[3]["pf"]), reverse=True)
        best_neg.sort(key=lambda x: (x[3]["ret_dd"], x[3]["pf"]), reverse=True)
        print(f"\n--- Top 3 em ONLY_POS ({scope}) ---")
        for s, sl, tp, m in best_pos[:3]:
            print(f"  {s} | {sl} | {tp} -> N={m['n']} WR={m['wr']:.1f}% PF={m['pf']:.2f} Liq={m['net']:+.0f} Ret/DD={m['ret_dd']:.2f} H1={m['h1_pf']:.2f} H2={m['h2_pf']:.2f}")
        print(f"--- Top 3 em ONLY_NEG ({scope}) ---")
        for s, sl, tp, m in best_neg[:3]:
            print(f"  {s} | {sl} | {tp} -> N={m['n']} WR={m['wr']:.1f}% PF={m['pf']:.2f} Liq={m['net']:+.0f} Ret/DD={m['ret_dd']:.2f} H1={m['h1_pf']:.2f} H2={m['h2_pf']:.2f}")

    # Testa regras limpas e interpretáveis de adaptação POS vs NEG + comparação direta com Baseline
    adaptive_specs = [
        ("BASE_FASE6_WIN+WDO", "SIG_CHAMP", "SL_ATR10", "TP_1.5R", "SL_ATR10", "TP_1.5R", "ALL", "WIN+WDO"),
        ("ADAPT_CAP_POS_15R_NEG", "SIG_CHAMP", "SL_ATR10", "TP_CAP_ANY_1.5R", "SL_ATR10", "TP_1.5R", "ALL", "WIN+WDO"),
        ("ADAPT_WALL_POS_ATR_NEG", "SIG_CHAMP", "SL_WALL1_B20", "TP_NEXT_ANY_F15", "SL_ATR10", "TP_1.5R", "ALL", "WIN+WDO"),
        ("ADAPT_12R_POS_15R_NEG", "SIG_CHAMP", "SL_ATR10", "TP_1.2R", "SL_ATR10", "TP_1.5R", "ALL", "WIN+WDO"),
        ("ADAPT_15R_POS_20R_NEG", "SIG_CHAMP", "SL_ATR10", "TP_1.5R", "SL_WALL1_B20", "TP_CAP_ANY_2.0R", "ALL", "WIN+WDO"),
        ("ADAPT_NO_VWAP_WALL_MIX", "SIG_NO_VWAP", "SL_WALL_ANY_B20", "TP_CAP_ANY_1.5R", "SL_WALL1_B20", "TP_CAP_ANY_2.0R", "ALL", "WIN+WDO"),
        ("ONLY_POS_CHAMP", "SIG_CHAMP", "SL_ATR10", "TP_1.5R", "SL_ATR10", "TP_1.5R", "ONLY_POS", "WIN+WDO"),
        ("ONLY_NEG_CHAMP", "SIG_CHAMP", "SL_ATR10", "TP_1.5R", "SL_ATR10", "TP_1.5R", "ONLY_NEG", "WIN+WDO"),
        ("BASE_FASE6_SO_WIN", "SIG_CHAMP", "SL_ATR10", "TP_1.2R", "SL_ATR10", "TP_1.2R", "ALL", "SO_WIN"),
        ("ADAPT_12R_POS_15R_WIN", "SIG_CHAMP", "SL_ATR10", "TP_1.2R", "SL_ATR10", "TP_1.5R", "ALL", "SO_WIN"),
        ("ADAPT_WALL_MIX_SO_WIN", "SIG_CHAMP", "SL_WALL1_B20", "TP_1.2R", "SL_WALL_ANY_B20", "TP_CAP_ANY_1.5R", "ALL", "SO_WIN"),
    ]

    print("\n--- Comparativo de Regras Adaptativas POS vs NEG ---")
    hdr = f"{'Regra':<24} {'Escopo':<7} {'N':>4} {'WR%':>5} {'PF_L':>5} {'Liq(R$)':>8} {'DD(R$)':>7} {'Ret/DD':>6} {'H1_PF':>5} {'H2_PF':>5} {'Q+':>4} {'M+':>5} {'W/D PF':>11} {'Gate':<5}"
    print(hdr)
    print("-" * len(hdr))
    best_adapt = None
    for name, sig, slp, tpp, sln, tpn, rfilt, sc in adaptive_specs:
        ts = run_strategy(sessions, dates, sig, slp, tpp, sln, tpn, regime_filter=rfilt, scope=sc)
        m = score_trade_list(ts, dates, split_idx, include_wd=(sc == "WIN+WDO"))
        ok = passes_gate(m, sc)
        wd = f"{m['pf_w']:.2f}/{m['pf_d']:.2f}" if sc == "WIN+WDO" else "-"
        print(
            f"{name:<24} {sc:<7} {m['n']:>4} {m['wr']:>5.1f} {m['pf']:>5.2f} {m['net']:>+8.0f} "
            f"{m['dd']:>7.0f} {m['ret_dd']:>6.2f} {m['h1_pf']:>5.2f} {m['h2_pf']:>5.2f} "
            f"{m['q_pos']:>2}/4 {m['m_pos']:>2}/12 {wd:>11} {'PASS' if ok else 'FAIL':<5}"
        )
        if sc == "WIN+WDO" and ok and name.startswith("ADAPT_"):
            if best_adapt is None or m["ret_dd"] > best_adapt[1]["ret_dd"]:
                best_adapt = ((name, sig, slp, tpp, sln, tpn), m)
    return best_adapt


def analyze_structural_champion(
    label: str,
    sig: str,
    sl_c: str,
    tp_c: str,
    scope: str,
    sessions: List[dict],
    dates: List[str],
    split_idx: int,
) -> None:
    print(f"\n===============================================================================")
    print(f"DETALHAMENTO + PLATO: {label} ({sig} | {sl_c} | {tp_c} | {scope})")
    print("===============================================================================")
    trades = run_strategy(sessions, dates, sig, sl_c, tp_c, scope=scope)
    m = score_trade_list(trades, dates, split_idx, include_wd=(scope == "WIN+WDO"))
    print(f"ANO (224d): N={m['n']} ({m['n']/len(dates):.2f}/d) | WR={m['wr']:.1f}% | PF_L={m['pf']:.2f} | Liq=R$ {m['net']:+.0f} | DD=R$ {m['dd']:.0f} | Ret/DD={m['ret_dd']:.2f} | H1={m['h1_pf']:.2f} | H2={m['h2_pf']:.2f}")

    # Breakdown Mensal & Trimestral
    all_months = sorted({d[:7] for d in dates})
    by_m = defaultdict(list)
    for t in trades:
        by_m[t["date"][:7]].append(t)
    print(f"{'Mes':<8} {'N':>4} {'WR%':>6} {'PF_L':>6} {'Liq(R$)':>9}")
    for mo in all_months:
        ts = by_m[mo]
        n = len(ts)
        wins = sum(1 for x in ts if x["net"] > 0)
        gw = sum(x["net"] for x in ts if x["net"] > 0)
        gl = abs(sum(x["net"] for x in ts if x["net"] < 0))
        net = sum(x["net"] for x in ts)
        pf = (gw / gl) if gl > 0 else (99.0 if gw > 0 else 0.0)
        wr = (100.0 * wins / n) if n else 0.0
        print(f"{mo:<8} {n:>4} {wr:>6.1f} {pf:>6.2f} {net:>+9.0f}")

    # Teste de Platô (buffers x min_r/cap_r x LB do par)
    print("\n--- Teste de Plato (SL_buf x TP_param x LB_par) ---")
    buf_grid = [0.10, 0.20, 0.30] if sl_c != "SL_ATR10" else [0.15, 0.20, 0.25]
    if "CAP_ANY" in tp_c:
        base = 1.5 if "1.5R" in tp_c else 2.0
        tp_grid = [round(base - 0.3, 1), base, round(base + 0.3, 1)]
    elif "NEXT" in tp_c or "VWAP" in tp_c:
        tp_grid = [0.6, 0.8, 1.0]
    elif "PARTIAL" in tp_c:
        tp_grid = [0.5, 0.7, 0.9]
    else:
        base = 1.2 if "1.2R" in tp_c else 1.5
        tp_grid = [round(base - 0.3, 1), base, round(base + 0.3, 1)]
    lb_grid = [4, 6, 8]

    ok_cnt = 0
    tot = 0
    for bf in buf_grid:
        for tpv in tp_grid:
            for lb in lb_grid:
                tot += 1
                ts_n = run_strategy(
                    sessions, dates, sig, sl_c, tp_c, scope=scope,
                    pair_lookback=lb, sl_buf_override=bf, tp_param_override=tpv,
                )
                mn = score_trade_list(ts_n, dates, split_idx, include_wd=(scope == "WIN+WDO"))
                ok = mn["h1_pf"] >= 1.15 and mn["h2_pf"] >= 1.15 and mn["ret_dd"] >= 3.5
                if ok:
                    ok_cnt += 1
                print(
                    f"  buf={bf:.2f} tp_p={tpv:.1f} LB={lb*5}m -> "
                    f"N={mn['n']:>3} PF={mn['pf']:.2f} Ret/DD={mn['ret_dd']:.2f} H1={mn['h1_pf']:.2f} H2={mn['h2_pf']:.2f} [{'OK' if ok else 'FRACO'}]"
                )
    print(f"Plato Estrutural: {ok_cnt}/{tot} vizinhos solidos")


def run_structural_parity_gate(
    sig: str,
    sl_c: str,
    tp_c: str,
    sessions: List[dict],
    dates: List[str],
    wl: set,
) -> None:
    print(f"\n===============================================================================")
    print(f"BLOCO D - PARIDADE BARRA-A-BARRA (4 TRIMESTRES, JSON BRUTO): {sig} | {sl_c} | {tp_c}")
    print("===============================================================================")
    date_to_idx = {d: i for i, d in enumerate(dates)}
    eng = GexLiveDealerEngine()
    t0 = time.time()

    total_checks = 0
    total_mismatches = 0
    total_repaints = 0
    total_pref_sigs = 0
    total_full_sigs = 0

    for dt in TEST_DATES:
        raw_fp = os.path.join(RAW_DIR, f"{dt}.json")
        if not os.path.exists(raw_fp) or dt not in date_to_idx:
            print(f"[SKIP] {dt}")
            continue
        with open(raw_fp, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        sess_full = sessions[date_to_idx[dt]]

        ser_w = raw["WIN"]["m5_cvd_series"]
        ser_d = raw["WDO"]["m5_cvd_series"]
        ts_to_idx_w = {int(b["time"]): idx for idx, b in enumerate(ser_w)}
        ts_to_idx_d = {int(b["time"]): idx for idx, b in enumerate(ser_d)}
        full_ts_w = {int(b["timestamp"]): idx for idx, b in enumerate(sess_full["WIN"]["bars"])}
        full_ts_d = {int(b["timestamp"]): idx for idx, b in enumerate(sess_full["WDO"]["bars"])}
        lvls_all_w_full, lvls_w1_w_full = extract_wall_levels(sess_full["WIN"]["walls"], "WIN")
        lvls_all_d_full, lvls_w1_d_full = extract_wall_levels(sess_full["WDO"]["walls"], "WDO")

        common_ts = sorted(set(ts_to_idx_w.keys()) & set(ts_to_idx_d.keys()))
        prev_state = {"WIN": {}, "WDO": {}}
        day_mism = 0
        day_rep = 0
        day_sigs = 0

        def snap_bar(sym, bars_list, bi_idx, walls_list, lv_all, lv_w1, pair_r):
            b = bars_list[bi_idx]
            d, wd10, wpx10, wd05, wpx05 = eval_bar_signal_mode(sym, b, walls_list, pair_r, sig, pair_lookback=6)
            reg = str(b.get("gex_regime_bar", "UNK"))
            abv = bool(b.get("above_flip", False))
            sl_px, tp_px = 0.0, 0.0
            if d != 0 and bi_idx + 1 < len(bars_list):
                entry = float(bars_list[bi_idx + 1]["open"])
                spec = compute_sl_tp_levels(sym, b, entry, d, lv_all, lv_w1, wd10, wpx10, wd05, wpx05, sl_c, tp_c)
                if spec is None:
                    d = 0
                else:
                    sl_px = spec["sl_px"]
                    tp_px = spec["tp1_px"]
            elif d != 0:
                # Última barra do prefixo ainda não tem open(t+1): ancora níveis estruturais no close(t) para validar cálculo causal de sl/tp
                entry_ref = float(b["close"])
                spec = compute_sl_tp_levels(sym, b, entry_ref, d, lv_all, lv_w1, wd10, wpx10, wd05, wpx05, sl_c, tp_c)
                if spec is None:
                    d = 0
                else:
                    sl_px = spec["sl_px"]
                    tp_px = spec["tp1_px"]
            return (d, reg, abv, sl_px, tp_px)

        for ts in common_ts:
            iw = ts_to_idx_w[ts]
            id_ = ts_to_idx_d[ts]
            pw = make_prefix_payload(raw["WIN"], ts, iw)
            pd_ = make_prefix_payload(raw["WDO"], ts, id_)
            if pw is None or pd_ is None:
                continue
            aw = eng.analyze_asset(pw)
            ad = eng.analyze_asset(pd_)
            rw = build_asset_record("WIN", {**pw, **aw}, wl)
            rd = build_asset_record("WDO", {**pd_, **ad}, wl)
            if rw is None or rd is None or not rw["bars"] or not rd["bars"]:
                continue

            lv_all_wp, lv_w1_wp = extract_wall_levels(rw["walls"], "WIN")
            lv_all_dp, lv_w1_dp = extract_wall_levels(rd["walls"], "WDO")

            # Compara sinal + regime + above_flip na última barra do prefixo contra barra correspondente do dataset completo
            # (Usando close(t) como referência para sl_px/tp_px quando ainda não há barra t+1 no prefixo)
            def snap_eval_sig_only(sym, bars_list, bi_idx, walls_list, pair_r):
                b = bars_list[bi_idx]
                d, wd10, wpx10, wd05, wpx05 = eval_bar_signal_mode(sym, b, walls_list, pair_r, sig, pair_lookback=6)
                reg = str(b.get("gex_regime_bar", "UNK"))
                abv = bool(b.get("above_flip", False))
                sl_px, tp_px = 0.0, 0.0
                if d != 0:
                    lv_a, lv_1 = extract_wall_levels(walls_list, sym)
                    spec = compute_sl_tp_levels(sym, b, float(b["close"]), d, lv_a, lv_1, wd10, wpx10, wd05, wpx05, sl_c, tp_c)
                    if spec is None:
                        d = 0
                    else:
                        sl_px = spec["sl_px"]
                        tp_px = spec["tp1_px"]
                return (d, reg, abv, sl_px, tp_px)

            bi_w_pref = len(rw["bars"]) - 1
            bi_d_pref = len(rd["bars"]) - 1
            if ts not in full_ts_w or ts not in full_ts_d:
                continue

            sw_p = snap_eval_sig_only("WIN", rw["bars"], bi_w_pref, rw["walls"], rd)
            sd_p = snap_eval_sig_only("WDO", rd["bars"], bi_d_pref, rd["walls"], rw)
            sw_f = snap_eval_sig_only("WIN", sess_full["WIN"]["bars"], full_ts_w[ts], sess_full["WIN"]["walls"], sess_full["WDO"])
            sd_f = snap_eval_sig_only("WDO", sess_full["WDO"]["bars"], full_ts_d[ts], sess_full["WDO"]["walls"], sess_full["WIN"])

            total_checks += 2
            if sw_p != sw_f:
                day_mism += 1
                total_mismatches += 1
                print(f"  [MISMATCH] {dt} WIN {rw['bars'][-1]['time']} pref={sw_p} full={sw_f}")
            if sd_p != sd_f:
                day_mism += 1
                total_mismatches += 1
                print(f"  [MISMATCH] {dt} WDO {rd['bars'][-1]['time']} pref={sd_p} full={sd_f}")

            if sw_p[0] != 0:
                total_pref_sigs += 1
                day_sigs += 1
            if sd_p[0] != 0:
                total_pref_sigs += 1
                day_sigs += 1
            if sw_f[0] != 0:
                total_full_sigs += 1
            if sd_f[0] != 0:
                total_full_sigs += 1

            # Checa estabilidade histórica no prefixo (com open(t+1) real quando já disponível!)
            for sym, rec, pair_r, lv_a, lv_1 in (
                ("WIN", rw, rd, lv_all_wp, lv_w1_wp),
                ("WDO", rd, rw, lv_all_dp, lv_w1_dp),
            ):
                for j in range(len(rec["bars"]) - 1):  # j onde open(j+1) já existe no prefixo
                    bts = int(rec["bars"][j]["timestamp"])
                    st_now = snap_bar(sym, rec["bars"], j, rec["walls"], lv_a, lv_1, pair_r)
                    if bts in prev_state[sym]:
                        if prev_state[sym][bts] != st_now:
                            day_rep += 1
                            total_repaints += 1
                            print(f"  [REPAINT] {dt} {sym} {rec['bars'][j]['time']} old={prev_state[sym][bts]} new={st_now}")
                    else:
                        prev_state[sym][bts] = st_now

        print(f"[PARITY {dt}] sinais_pref={day_sigs} | mismatches={day_mism} | repaints={day_rep}")

    print(
        f"\n[PARITY TOTAL] checks={total_checks} | prefix_sigs={total_pref_sigs} | full_sigs={total_full_sigs} | "
        f"mismatches={total_mismatches} | repaints={total_repaints} | tempo={time.time()-t0:.2f}s"
    )


def main() -> None:
    print(f"[LOAD] {PKL_PATH}")
    with open(PKL_PATH, "rb") as f:
        data = pickle.load(f)
    sessions = data["sessions"]
    dates = data["dates"]
    split_idx = data["split_idx"]
    wl = set(data["whitelist"])
    enrich_extra_causal(sessions)

    block_a_gamma_diagnosis(sessions, dates, split_idx)
    res_b, all_b = block_b_wall_structural_sweep(sessions, dates, split_idx)
    block_c_gamma_adaptive(sessions, dates, split_idx)

    # Escolhe o melhor setup ESTRUTURAL de Wall/MidWall (excluindo pares puramente ATR10 + 1.5R/1.2R)
    wall_only_dual = [
        r for r in res_b["WIN+WDO"]
        if not (r[1] == "SL_ATR10" and r[2] in ("TP_1.5R", "TP_1.2R"))
    ]
    if not wall_only_dual:
        wall_only_dual = [
            r for r in all_b["WIN+WDO"]
            if not (r[1] == "SL_ATR10" and r[2] in ("TP_1.5R", "TP_1.2R"))
        ]

    if wall_only_dual:
        top_sig, top_sl, top_tp, _ = wall_only_dual[0]
        analyze_structural_champion("MELHOR ESTRUTURAL WALL/MIDWALL (WIN+WDO)", top_sig, top_sl, top_tp, "WIN+WDO", sessions, dates, split_idx)
        run_structural_parity_gate(top_sig, top_sl, top_tp, sessions, dates, wl)


if __name__ == "__main__":
    main()
