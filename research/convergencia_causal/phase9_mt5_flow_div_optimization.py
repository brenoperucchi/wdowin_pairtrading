# -*- coding: utf-8 -*-
"""
Fase 9 — Otimização Causal dos Percentuais do Fluxo MT5 e Parâmetros da Divergência M5.

Explora de forma estritamente causal (224 pregões, barra M5 fechada, entrada open(t+1),
custos WIN R$ 2,00 / WDO R$ 5,00):
  - Etapa 9A: Percentuais dos componentes 100% MT5 (w_wyk, w_porte, w_delta, w_estip)
  - Etapa 9B: Curva da onda (wick_k, EMA_fast/slow, peso w_det) nos 2 melhores mixes
  - Etapa 9C: Parâmetros da Divergência M5 (r_atr, k_v31, open_module, f1, max_gap)
  - Etapa 9D: Comparativo M0 vs M2 vs Campeão Fase 9 + Platô 27 vizinhos + Paridade 4 Trimestres
"""
import os
import sys
import json
import time
import pickle
from collections import defaultdict
from typing import Dict, List, Optional, Set, Tuple

import numpy as np

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
CURR = os.path.dirname(os.path.abspath(__file__))
ESP = os.path.join(ROOT, "research", "div_master", "especialistas")
for p in (ROOT, CURR, ESP):
    if p not in sys.path:
        sys.path.insert(0, p)

import core.setups_live as setups_live
setups_live.trades_for = lambda *a, **kw: []

import modulo as _M
from core.gex_live_dealer_engine import GexLiveDealerEngine
from phase0_audit_and_build import make_prefix_payload, build_asset_record
from phase1_discovery_h1 import (
    PKL_PATH,
    TICK,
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
from phase7_wall_sl_tp_and_gamma import (
    extract_wall_levels,
    simulate_exit_wall_structural,
    score_trade_list,
    passes_gate,
)
from phase8_mt5_pure_validation import discover_mt5_dates

RAW_DIR = os.path.join(ROOT, "data", "processed", "gex_historical_sessions_v1")
TEST_DATES = ["2026-02-12", "2026-05-12", "2026-08-14", "2026-10-27"]


def build_custom_mt5_wave(
    bars: List[dict],
    sym: str,
    w_wyk: float,
    w_porte: float,
    w_delta: float,
    w_estip: float,
    wick_k: float = 1.4,
    w_det: float = 0.55,
    ema_f_len: int = 3,
    ema_s_len: int = 10,
) -> List[float]:
    """Reconstrói a onda causal de fluxo 100% MT5 parametrizável."""
    is_win = sym == "WIN"
    tick = TICK[sym]
    def_lot = 3.1 if is_win else 4.0
    alpha_f = 2.0 / (ema_f_len + 1.0)
    alpha_s = 2.0 / (ema_s_len + 1.0)

    forces: List[float] = []
    waves: List[float] = []
    cum_eff = 0.0
    ema_fast = 0.0
    ema_slow = 0.0

    for i, b in enumerate(bars):
        o = float(b.get("open") or 0.0)
        h = float(b.get("high") or o)
        l = float(b.get("low") or o)
        c = float(b.get("close") or o)
        rng = max(h - l, tick)

        bv = float(b.get("buy_vol") or 0.0)
        sv = float(b.get("sell_vol") or 0.0)
        tv = max(1.0, bv + sv)
        delta = bv - sv

        lw = max(0.0, min(o, c) - l)
        uw = max(0.0, h - max(o, c))
        abs_buy = sv * ((c - l) / rng) * (0.80 + wick_k * (lw / rng))
        abs_sell = bv * ((h - c) / rng) * (0.80 + wick_k * (uw / rng))
        phi_wyk = round(abs_buy - abs_sell, 0)

        bl = float(b.get("avg_buy_lot") or def_lot)
        sl_lot = float(b.get("avg_sell_lot") or def_lot)
        phi_porte = round(tv * ((bl - sl_lot) / max(0.5, bl + sl_lot)) * 2.2, 0)

        pas_b = float(np.clip(0.28 + 0.42 * (lw / rng) + (0.12 if c >= o else -0.05), 0.10, 0.78))
        pas_s = float(np.clip(0.28 + 0.42 * (uw / rng) + (0.12 if c <= o else -0.05), 0.10, 0.78))
        est_ip = round((sv * pas_b - bv * pas_s) * 0.24, 0)

        bar_force = round(w_wyk * phi_wyk + w_porte * phi_porte + w_delta * delta + w_estip * est_ip, 0)
        forces.append(bar_force)
        f1 = forces[i - 1] if i >= 1 else bar_force
        f2 = forces[i - 2] if i >= 2 else f1
        imp3 = round(0.45 * bar_force + 0.35 * f1 + 0.20 * f2, 0)

        cum_eff += bar_force
        if i == 0:
            ema_fast = cum_eff
            ema_slow = cum_eff
        else:
            ema_fast = alpha_f * cum_eff + (1.0 - alpha_f) * ema_fast
            ema_slow = alpha_s * cum_eff + (1.0 - alpha_s) * ema_slow

        detrended = ema_fast - ema_slow
        wave = round(w_det * detrended + (1.0 - w_det) * imp3, 0)
        waves.append(wave)

    return waves


def compute_divs_custom(
    bars: List[dict],
    levels: List[float],
    atr_m: List[float],
    sym: str,
    waves: List[float],
    r_atr: float = 1.2,
    k_v31: float = 0.15,
    open_module: bool = False,
    f1: str = "flow",
    max_gap: int = 48,
) -> Dict[int, Set[int]]:
    """Executa engine_v32 com parâmetros customizados restaurando _M.COMMON em try/finally."""
    P = _M.PARAMS[sym]
    bars_m = [
        {
            "time": str(b["time"])[:5],
            "open": float(b.get("open") or 0.0),
            "high": float(b.get("high") or 0.0),
            "low": float(b.get("low") or 0.0),
            "close": float(b.get("close") or 0.0),
            "wave": waves[i],
        }
        for i, b in enumerate(bars)
    ]

    saved = dict(_M.COMMON)
    try:
        _M.COMMON["r_atr"] = r_atr
        _M.COMMON["k_v31"] = k_v31
        _M.COMMON["max_gap"] = max_gap
        opt = dict(_M.V32_PROD, open_module=open_module, f1=f1)
        cands = _M.engine_v32(bars_m, levels, P, "common", atr=atr_m, opt=opt)
    finally:
        _M.COMMON.clear()
        _M.COMMON.update(saved)

    out: Dict[int, Set[int]] = {}
    for c in cands:
        ci = int(c["conf"])
        dr = int(c["dir"])
        if dr in (1, -1):
            out.setdefault(ci, set()).add(dr)
    return out


def prepare_base_cache(sessions: List[dict], dates: List[str]):
    """Pré-computa todos os filtros fixos, levels, atr_m e saídas pré-calculadas (1.5R, 1.2R, Wall TP)."""
    t0 = time.time()
    base = {"WIN": [], "WDO": []}
    for di, sess in enumerate(sessions):
        dt = dates[di]
        for sym in ("WIN", "WDO"):
            pair_sym = "WDO" if sym == "WIN" else "WIN"
            rec = sess[sym]
            pair_rec = sess[pair_sym]
            bars = rec["bars"]
            walls = rec["walls"]
            levels = sorted(w["price"] for w in walls if w["type"] in _M.LEVEL_TYPES)
            bars_t = [
                {
                    "time": str(b["time"])[:5],
                    "open": float(b.get("open") or 0.0),
                    "high": float(b.get("high") or 0.0),
                    "low": float(b.get("low") or 0.0),
                    "close": float(b.get("close") or 0.0),
                }
                for b in bars
            ]
            atr_m = _M.atr_series(bars_t, _M.PARAMS[sym]["tick"])
            lvls_all, lvls_w1 = extract_wall_levels(walls, sym)

            eligible_slots = []
            for bi in range(len(bars) - 1):
                b = bars[bi]
                t_min = to_min(b["time"])
                if t_min < MIN_ENTRY_MIN or t_min > MAX_ENTRY_MIN:
                    continue
                w_dir_05, w_px_05, w_tier = wall_pierce_dir(sym, b, walls, min_tier=0.5)
                w_dir_10 = w_dir_05 if (w_dir_05 != 0 and w_tier >= 1.0) else 0
                w_px_10 = w_px_05 if w_dir_10 != 0 else 0.0

                filt_dirs = {}
                for d in (1, -1):
                    opp30, _, _, _ = pair_wall_stats(b["time"], d, pair_rec, lookback_bars=6)
                    if opp30 < 2.0:
                        continue
                    if (d * float(b.get("delta_bar", 0.0) or 0.0)) >= 0.0:
                        continue
                    if not vwap_dist_ok(b, d, min_atr=0.8):
                        continue
                    r15 = simulate_exit_wall_structural(
                        sym, bars, bi, d, lvls_all, lvls_w1, w_dir_10, w_px_10, w_dir_05, w_px_05, "SL_ATR10", "TP_1.5R"
                    )
                    r12 = simulate_exit_wall_structural(
                        sym, bars, bi, d, lvls_all, lvls_w1, w_dir_10, w_px_10, w_dir_05, w_px_05, "SL_ATR10", "TP_1.2R"
                    )
                    rwall = simulate_exit_wall_structural(
                        sym, bars, bi, d, lvls_all, lvls_w1, w_dir_10, w_px_10, w_dir_05, w_px_05, "SL_ATR10", "TP_NEXT_ANY_F15"
                    )
                    filt_dirs[d] = (r15, r12, rwall)

                if filt_dirs:
                    eligible_slots.append((
                        bi, w_dir_10, filt_dirs,
                        str(b.get("gex_regime_bar", "UNK")),
                        bool(b.get("above_flip", False)),
                        b["time"],
                    ))

            base[sym].append({
                "di": di,
                "date": dt,
                "bars": bars,
                "levels": levels,
                "atr_m": atr_m,
                "eligible": eligible_slots,
            })
    print(f"[BASE_CACHE] Pré-computado em {time.time() - t0:.2f}s")
    return base


def eval_flow_div_config(
    base: dict,
    dates: List[str],
    split_idx: int,
    flow_cfg: Tuple[float, float, float, float, float, float, int, int],
    div_cfg: Tuple[float, float, bool, str, int],
    use_m0_orig: bool = False,
) -> dict:
    """Avalia 1 configuração completa nos 3 cenários (1.5R dual, 1.2R WIN, TP Wall dual)."""
    w_wyk, w_porte, w_delta, w_estip, wick_k, w_det, ef, es = flow_cfg
    r_atr, k_v31, open_mod, f1, max_gap = div_cfg

    t_dual_15, t_win_12, t_dual_wall = [], [], []
    day_months = [d[:7] for d in dates]
    all_months = sorted(set(day_months))

    for sym in ("WIN", "WDO"):
        for item in base[sym]:
            di = item["di"]
            dt = item["date"]
            bars = item["bars"]
            elig = item["eligible"]
            if not elig:
                continue

            if use_m0_orig:
                div_map = {}
                for bi_x in range(len(bars)):
                    ds = {int(dv["div_dir"]) for dv in bars[bi_x].get("divs", []) if dv.get("div_dir") in (1, -1)}
                    if ds:
                        div_map[bi_x] = ds
            else:
                waves = build_custom_mt5_wave(bars, sym, w_wyk, w_porte, w_delta, w_estip, wick_k, w_det, ef, es)
                div_map = compute_divs_custom(
                    bars, item["levels"], item["atr_m"], sym, waves,
                    r_atr=r_atr, k_v31=k_v31, open_module=open_mod, f1=f1, max_gap=max_gap,
                )

            busy_15 = -1
            busy_12 = -1
            busy_wall = -1

            for bi, w_dir_10, filt_dirs, gex_reg, abv, tm in elig:
                d_set = div_map.get(bi, set())
                valid = []
                for d in filt_dirs:
                    if (w_dir_10 == d) or (d in d_set):
                        valid.append(d)
                if len(valid) != 1:
                    continue
                d = valid[0]
                r15, r12, rwall = filt_dirs[d]

                if bi > busy_15 and r15 is not None:
                    busy_15 = r15[0]
                    t_dual_15.append({
                        "di": di, "date": dt, "sym": sym, "time": tm, "exit_time": bars[r15[0]]["time"],
                        "dir": d, "entry": r15[1], "exit_px": r15[2], "reason": r15[6],
                        "gross": r15[3], "net": r15[4], "r_net": r15[5], "gex_reg": gex_reg,
                    })
                if sym == "WIN" and bi > busy_12 and r12 is not None:
                    busy_12 = r12[0]
                    t_win_12.append({
                        "di": di, "date": dt, "sym": sym, "time": tm, "exit_time": bars[r12[0]]["time"],
                        "dir": d, "entry": r12[1], "exit_px": r12[2], "reason": r12[6],
                        "gross": r12[3], "net": r12[4], "r_net": r12[5], "gex_reg": gex_reg,
                    })
                if bi > busy_wall and rwall is not None:
                    busy_wall = rwall[0]
                    t_dual_wall.append({
                        "di": di, "date": dt, "sym": sym, "time": tm, "exit_time": bars[rwall[0]]["time"],
                        "dir": d, "entry": rwall[1], "exit_px": rwall[2], "reason": rwall[6],
                        "gross": rwall[3], "net": rwall[4], "r_net": rwall[5], "gex_reg": gex_reg,
                    })

    t_dual_15.sort(key=lambda x: (x["di"], x["time"], x["sym"]))
    t_win_12.sort(key=lambda x: (x["di"], x["time"], x["sym"]))
    t_dual_wall.sort(key=lambda x: (x["di"], x["time"], x["sym"]))

    m15 = score_trade_list(t_dual_15, dates, split_idx, include_wd=True)
    m12 = score_trade_list(t_win_12, dates, split_idx, include_wd=False)
    mw = score_trade_list(t_dual_wall, dates, split_idx, include_wd=True)

    return {
        "m15": m15, "pass15": passes_gate(m15, "WIN+WDO"), "trades15": t_dual_15,
        "m12": m12, "pass12": passes_gate(m12, "SO_WIN"), "trades12": t_win_12,
        "mwall": mw, "passw": passes_gate(mw, "WIN+WDO"), "trades_wall": t_dual_wall,
    }


def print_row(label: str, res: dict, show_wall: bool = True) -> None:
    m15 = res["m15"]
    mw = res["mwall"]
    g15 = "PASS" if res["pass15"] else "FAIL"
    gw = "PASS" if res["passw"] else "FAIL"
    line = (
        f"{label:<32} | "
        f"{m15['n']:>3} {m15['wr']:>4.1f}% {m15['pf']:>4.2f} {m15['net']:>+6.0f} {m15['dd']:>5.0f} {m15['ret_dd']:>5.2f} "
        f"{m15['h1_pf']:>4.2f}/{m15['h2_pf']:<4.2f} {m15['q_pos']}/4 {m15['m_pos']:>2}/12 {m15['pf_w']:>4.2f}/{m15['pf_d']:<4.2f} {g15:<4}"
    )
    if show_wall:
        line += f" | W:{mw['n']:>3} {mw['pf']:>4.2f} {mw['net']:>+5.0f} {mw['ret_dd']:>5.2f} {gw:<4}"
    print(line)


def hdr_line(show_wall: bool = True) -> str:
    h = f"{'Config':<32} | {'N':>3} {'WR%':>5} {'PF':>4} {'Liq':>6} {'DD':>5} {'R/DD':>5} {'H1/H2':>9} {'Q+':>3} {'M+':>5} {'W/D':>9} {'Gate':<4}"
    if show_wall:
        h += f" | {'W:N':>5} {'W:PF':>4} {'W:Liq':>5} {'WR/DD':>5} {'WGt':<4}"
    return h


def balanced_score(res: dict) -> Tuple[int, int, float, float]:
    m = res["m15"]
    bal = int(res["pass15"] and m["h1_pf"] >= 1.40 and m["h2_pf"] >= 1.40)
    return (int(res["pass15"]), bal, m["ret_dd"], m["pf"])


def run_step_9a(base: dict, dates: List[str], split_idx: int):
    print("\n=========================================================================================================")
    print("ETAPA 9A - PERCENTUAIS DOS COMPONENTES DO FLUXO 100% MT5 (w_wyk, w_porte, w_delta, w_estip)")
    print("=========================================================================================================")
    mixes = [
        ("WYK100 (M2)", 1.00, 0.00, 0.00, 0.00),
        ("W80_P20", 0.80, 0.20, 0.00, 0.00),
        ("W65_P35 (M1)", 0.65, 0.35, 0.00, 0.00),
        ("W50_P50", 0.50, 0.50, 0.00, 0.00),
        ("PORTE100", 0.00, 1.00, 0.00, 0.00),
        ("W80_D20", 0.80, 0.00, 0.20, 0.00),
        ("W60_D40", 0.60, 0.00, 0.40, 0.00),
        ("W50_D50", 0.50, 0.00, 0.50, 0.00),
        ("DELTA100", 0.00, 0.00, 1.00, 0.00),
        ("W70_P15_D15", 0.70, 0.15, 0.15, 0.00),
        ("W60_P20_D20", 0.60, 0.20, 0.20, 0.00),
        ("W50_P25_D25", 0.50, 0.25, 0.25, 0.00),
        ("W80_E20", 0.80, 0.00, 0.00, 0.20),
        ("W60_P20_E20", 0.60, 0.20, 0.00, 0.20),
        ("W60_D20_E20", 0.60, 0.00, 0.20, 0.20),
        ("W50_P20_D15_E15", 0.50, 0.20, 0.15, 0.15),
        ("W80_Dneg20", 0.80, 0.00, -0.20, 0.00),
        ("W70_P15_Dneg15", 0.70, 0.15, -0.15, 0.00),
    ]
    default_div = (1.2, 0.15, False, "flow", 48)
    print(hdr_line())
    print("-" * len(hdr_line()))
    rows = []
    for name, wy, po, dl, es in mixes:
        fcfg = (wy, po, dl, es, 1.4, 0.55, 3, 10)
        res = eval_flow_div_config(base, dates, split_idx, fcfg, default_div)
        print_row(name, res)
        rows.append((name, (wy, po, dl, es), res))

    rows.sort(key=lambda x: balanced_score(x[2]), reverse=True)
    return rows


def run_step_9b(base: dict, dates: List[str], split_idx: int, top2_mixes: list):
    print("\n=========================================================================================================")
    print("ETAPA 9B - CURVA DA ONDA (wick_k, EMA_fast/slow, w_det) NOS 2 MELHORES MIXES")
    print("=========================================================================================================")
    default_div = (1.2, 0.15, False, "flow", 48)
    print(hdr_line())
    print("-" * len(hdr_line()))
    all_rows = []

    for m_name, (wy, po, dl, es), _ in top2_mixes:
        sub_rows = []
        for wk in (0.0, 0.8, 1.4, 2.2):
            for ef, e_s in ((2, 8), (3, 10), (4, 16)):
                fcfg = (wy, po, dl, es, wk, 0.55, ef, e_s)
                res = eval_flow_div_config(base, dates, split_idx, fcfg, default_div)
                lbl = f"{m_name[:8]} wk={wk} E{ef}/{e_s} wd=0.55"
                sub_rows.append((lbl, fcfg, res))
                all_rows.append((lbl, fcfg, res))

        sub_rows.sort(key=lambda x: balanced_score(x[2]), reverse=True)
        best_wk, best_ef, best_es = sub_rows[0][1][4], sub_rows[0][1][6], sub_rows[0][1][7]
        for w_det in (0.35, 0.75, 1.00):
            fcfg = (wy, po, dl, es, best_wk, w_det, best_ef, best_es)
            res = eval_flow_div_config(base, dates, split_idx, fcfg, default_div)
            lbl = f"{m_name[:8]} wk={best_wk} E{best_ef}/{best_es} wd={w_det}"
            all_rows.append((lbl, fcfg, res))

    all_rows.sort(key=lambda x: balanced_score(x[2]), reverse=True)
    for lbl, _, res in all_rows[:14]:
        print_row(lbl, res)
    return all_rows[0]


def run_step_9c(base: dict, dates: List[str], split_idx: int, best_flow_lbl: str, best_flow_cfg: tuple):
    print(f"\n=========================================================================================================")
    print(f"ETAPA 9C - OTIMIZACAO DA DIVERGENCIA M5 SOBRE O MELHOR FLUXO ({best_flow_lbl})")
    print("=========================================================================================================")
    print(hdr_line())
    print("-" * len(hdr_line()))

    g1_rows = []
    for r_atr in (0.9, 1.0, 1.2, 1.4, 1.6):
        for kv in (0.05, 0.15, 0.30, 0.50):
            dcfg = (r_atr, kv, False, "flow", 48)
            res = eval_flow_div_config(base, dates, split_idx, best_flow_cfg, dcfg)
            lbl = f"r={r_atr:.1f} k={kv:.2f} flow om=0 g48"
            g1_rows.append((lbl, dcfg, res))

    g1_rows.sort(key=lambda x: balanced_score(x[2]), reverse=True)
    for lbl, _, res in g1_rows[:10]:
        print_row(lbl, res)

    best_r, best_k = g1_rows[0][1][0], g1_rows[0][1][1]
    rk_pairs = [(best_r, best_k)]
    if (best_r, best_k) != (1.2, 0.15):
        rk_pairs.append((1.2, 0.15))

    print("\n--- Grade 2: open_module x f1 x max_gap ---")
    g2_rows = list(g1_rows)
    for ra, kv in rk_pairs:
        for om in (False, True):
            for f1_m in ("flow", "flow_k1", "recent"):
                for mg in (24, 48):
                    if not om and f1_m == "flow" and mg == 48:
                        continue
                    dcfg = (ra, kv, om, f1_m, mg)
                    res = eval_flow_div_config(base, dates, split_idx, best_flow_cfg, dcfg)
                    lbl = f"r={ra:.1f} k={kv:.2f} {f1_m[:4]} om={int(om)} g{mg}"
                    g2_rows.append((lbl, dcfg, res))

    g2_rows.sort(key=lambda x: balanced_score(x[2]), reverse=True)
    for lbl, _, res in g2_rows[:12]:
        print_row(lbl, res)
    return g2_rows[0]


def run_step_9d_verification(
    sessions: List[dict],
    base: dict,
    dates: List[str],
    split_idx: int,
    wl: set,
    mt5_dates: Set[str],
    best_flow_cfg: tuple,
    best_div_cfg: tuple,
) -> None:
    print("\n=========================================================================================================")
    print("ETAPA 9D - COMPARATIVO FINAL + DETALHAMENTO + PLATO + PARIDADE BARRA-A-BARRA")
    print("=========================================================================================================")

    m0_res = eval_flow_div_config(base, dates, split_idx, (1.0, 0.0, 0.0, 0.0, 1.4, 0.55, 3, 10), (1.2, 0.15, False, "flow", 48), use_m0_orig=True)
    m2_res = eval_flow_div_config(base, dates, split_idx, (1.0, 0.0, 0.0, 0.0, 1.4, 0.55, 3, 10), (1.2, 0.15, False, "flow", 48), use_m0_orig=False)
    p9_res = eval_flow_div_config(base, dates, split_idx, best_flow_cfg, best_div_cfg, use_m0_orig=False)

    print(hdr_line())
    print("-" * len(hdr_line()))
    print_row("M0_ORIG_PROFIT_MIX (Fase 6)", m0_res)
    print_row("M2_MT5_WYK_ONLY (Fase 8)", m2_res)
    print_row("BEST_PHASE9 (MT5 Otimizado)", p9_res)

    print("\n--- Cenario 2 (SO WIN | SL 1.0 ATR / TP 1.2R) ---")
    for lbl, r in (("M0", m0_res), ("M2", m2_res), ("PHASE9", p9_res)):
        m12 = r["m12"]
        print(
            f"  {lbl:<8}: N={m12['n']} WR={m12['wr']:.1f}% PF={m12['pf']:.2f} Liq=R$ {m12['net']:+.0f} "
            f"DD=R$ {m12['dd']:.0f} Ret/DD={m12['ret_dd']:.2f} H1={m12['h1_pf']:.2f} H2={m12['h2_pf']:.2f} "
            f"Q={m12['q_pos']}/4 M={m12['m_pos']}/12 [{'PASS' if r['pass12'] else 'FAIL'}]"
        )

    # Detalhamento BEST_PHASE9
    trades = p9_res["trades15"]
    w_wyk, w_porte, w_delta, w_estip, wick_k, w_det, ef, es = best_flow_cfg
    r_atr, k_v31, open_mod, f1, max_gap = best_div_cfg
    print(f"\nParametros PHASE9: flow=(wyk={w_wyk}, porte={w_porte}, delta={w_delta}, estip={w_estip}, wick_k={wick_k}, w_det={w_det}, E={ef}/{es})")
    print(f"                   div=(r_atr={r_atr}, k_v31={k_v31}, f1={f1}, open_module={open_mod}, max_gap={max_gap})")

    for lbl, sub in (
        (f"DIAS MT5_TICKS ({len(mt5_dates)}d)", [t for t in trades if t["date"] in mt5_dates]),
        (f"DIAS PROFIT ({len(dates)-len(mt5_dates)}d)", [t for t in trades if t["date"] not in mt5_dates]),
        ("GAMMA POS", [t for t in trades if t["gex_reg"] == "POS"]),
        ("GAMMA NEG", [t for t in trades if t["gex_reg"] == "NEG"]),
    ):
        n = len(sub)
        w = sum(1 for x in sub if x["net"] > 0)
        gw = sum(x["net"] for x in sub if x["net"] > 0)
        gl = abs(sum(x["net"] for x in sub if x["net"] < 0))
        pf = (gw / gl) if gl > 0 else (99.0 if gw > 0 else 0.0)
        print(f"  {lbl:<24}: N={n:>3} | WR={100*w/max(1,n):>5.1f}% | PF_L={pf:>5.2f} | Liq=R$ {sum(x['net'] for x in sub):>+7.0f}")

    # Mensal & Trimestral
    all_months = sorted({d[:7] for d in dates})
    by_m = defaultdict(list)
    for t in trades:
        by_m[t["date"][:7]].append(t)
    print(f"\n{'Mes':<8} {'N':>4} {'WR%':>6} {'PF_L':>6} {'Liq(R$)':>9}")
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

    for qi, qm in enumerate((("01", "02", "03"), ("04", "05", "06"), ("07", "08", "09"), ("10", "11", "12")), 1):
        ts = [t for t in trades if t["date"][5:7] in qm]
        gw = sum(x["net"] for x in ts if x["net"] > 0)
        gl = abs(sum(x["net"] for x in ts if x["net"] < 0))
        pf = (gw / gl) if gl > 0 else (99.0 if gw > 0 else 0.0)
        print(f"Q{qi} ({','.join(qm)}): n={len(ts):>3} | PF_L={pf:.2f} | Liq=R$ {sum(x['net'] for x in ts):+.0f}")

    # Platô 27 vizinhos (SL 0.8/1.0/1.2 x TP 1.2/1.5/1.8 x LB 20/30/40m)
    print("\n--- Teste de Plato BEST_PHASE9 (27 vizinhos) ---")
    div_cache_p9 = {"WIN": [], "WDO": []}
    for di, sess in enumerate(sessions):
        for sym in ("WIN", "WDO"):
            bars = sess[sym]["bars"]
            it = base[sym][di]
            waves = build_custom_mt5_wave(bars, sym, w_wyk, w_porte, w_delta, w_estip, wick_k, w_det, ef, es)
            dmap = compute_divs_custom(bars, it["levels"], it["atr_m"], sym, waves, r_atr=r_atr, k_v31=k_v31, open_module=open_mod, f1=f1, max_gap=max_gap)
            div_cache_p9[sym].append(dmap)

    day_months = [d[:7] for d in dates]
    all_m = sorted(set(day_months))
    ok_cnt = 0
    tot = 0
    for sl_m in (0.8, 1.0, 1.2):
        for tp_r in (1.2, 1.5, 1.8):
            for lb in (4, 6, 8):
                tot += 1
                ts_n = []
                for di, sess in enumerate(sessions):
                    for sym in ("WIN", "WDO"):
                        pair_sym = "WDO" if sym == "WIN" else "WIN"
                        bars = sess[sym]["bars"]
                        walls = sess[sym]["walls"]
                        pair_rec = sess[pair_sym]
                        dmap = div_cache_p9[sym][di]
                        busy = -1
                        for bi in range(len(bars) - 1):
                            if bi <= busy:
                                continue
                            b = bars[bi]
                            t_min = to_min(b["time"])
                            if t_min < MIN_ENTRY_MIN or t_min > MAX_ENTRY_MIN:
                                continue
                            wd10, _, _ = wall_pierce_dir(sym, b, walls, min_tier=1.0)
                            dset = dmap.get(bi, set())
                            valid = []
                            for d in (1, -1):
                                if not ((wd10 == d) or (d in dset)):
                                    continue
                                opp30, _, _, _ = pair_wall_stats(b["time"], d, pair_rec, lookback_bars=lb)
                                if opp30 < 2.0 or (d * float(b.get("delta_bar", 0.0) or 0.0)) >= 0.0 or not vwap_dist_ok(b, d, min_atr=0.8):
                                    continue
                                valid.append(d)
                            if len(valid) != 1:
                                continue
                            d = valid[0]
                            atr = float(b.get("atr14") or 0.0)
                            if atr <= 0:
                                continue
                            entry = float(bars[bi + 1]["open"])
                            tick = TICK[sym]
                            sl_d = max(round(round((sl_m * atr) / tick) * tick, 1 if sym == "WDO" else 0), tick)
                            tp_d = max(round(round((tp_r * sl_d) / tick) * tick, 1 if sym == "WDO" else 0), tick)
                            sl_px = entry - d * sl_d
                            tp_px = entry + d * tp_d
                            mult = 0.20 if sym == "WIN" else 10.0
                            cost = 2.0 if sym == "WIN" else 5.0
                            exit_k = len(bars) - 1
                            pnl_pts = (float(bars[-1]["close"]) - entry) * d
                            for k in range(bi + 1, len(bars)):
                                bk = bars[k]
                                lo, hi, op = float(bk["low"]), float(bk["high"]), float(bk["open"])
                                if (d == 1 and lo <= sl_px) or (d == -1 and hi >= sl_px):
                                    fill = op if (k > bi + 1 and ((d == 1 and op < sl_px) or (d == -1 and op > sl_px))) else sl_px
                                    pnl_pts = (fill - entry) * d
                                    exit_k = k
                                    break
                                if (d == 1 and hi >= tp_px) or (d == -1 and lo <= tp_px):
                                    fill = op if (k > bi + 1 and ((d == 1 and op > tp_px) or (d == -1 and op < tp_px))) else tp_px
                                    pnl_pts = (fill - entry) * d
                                    exit_k = k
                                    break
                            busy = exit_k
                            net = pnl_pts * mult - cost
                            ts_n.append((di, 0, net, net + cost, net / (sl_d * mult)))
                mn = fast_metrics(ts_n, day_months, all_m, split_idx)
                ok = mn["h1_pf"] >= 1.15 and mn["h2_pf"] >= 1.15 and mn["ret_dd"] >= 3.5
                if ok:
                    ok_cnt += 1
                print(
                    f"  SL={sl_m:.1f} TP={tp_r:.1f}R LB={lb*5}m -> N={mn['n']:>3} PF={mn['pf']:.2f} "
                    f"Ret/DD={mn['ret_dd']:.2f} H1={mn['h1_pf']:.2f} H2={mn['h2_pf']:.2f} [{'OK' if ok else 'FRACO'}]"
                )
    print(f"Plato BEST_PHASE9: {ok_cnt}/{tot} vizinhos solidos")

    # Paridade Barra-a-Barra em JSON Bruto (4 Trimestres)
    print("\n=========================================================================================================")
    print("PARIDADE BARRA-A-BARRA (4 TRIMESTRES, JSON BRUTO) - CAMPEAO FASE 9")
    print("=========================================================================================================")
    date_to_idx = {d: i for i, d in enumerate(dates)}
    eng = GexLiveDealerEngine()
    t0 = time.time()
    total_checks = total_mismatches = total_repaints = total_pref_sigs = total_full_sigs = 0

    for dt in TEST_DATES:
        raw_fp = os.path.join(RAW_DIR, f"{dt}.json")
        if not os.path.exists(raw_fp) or dt not in date_to_idx:
            print(f"[SKIP] {dt}")
            continue
        with open(raw_fp, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        di_f = date_to_idx[dt]
        sess_full = sessions[di_f]
        full_divs_w = div_cache_p9["WIN"][di_f]
        full_divs_d = div_cache_p9["WDO"][di_f]
        full_ts_w = {int(b["timestamp"]): i for i, b in enumerate(sess_full["WIN"]["bars"])}
        full_ts_d = {int(b["timestamp"]): i for i, b in enumerate(sess_full["WDO"]["bars"])}

        ser_w = raw["WIN"]["m5_cvd_series"]
        ser_d = raw["WDO"]["m5_cvd_series"]
        ts_to_idx_w = {int(b["time"]): idx for idx, b in enumerate(ser_w)}
        ts_to_idx_d = {int(b["time"]): idx for idx, b in enumerate(ser_d)}
        common_ts = sorted(set(ts_to_idx_w.keys()) & set(ts_to_idx_d.keys()))

        prev_sigs = {"WIN": {}, "WDO": {}}
        day_mism = day_rep = day_sigs = 0

        def eval_bar(sym: str, bars_list: list, bi_idx: int, walls_list: list, pair_r: dict, dmap: dict) -> int:
            b = bars_list[bi_idx]
            tm_val = to_min(b["time"])
            if tm_val < MIN_ENTRY_MIN or tm_val > MAX_ENTRY_MIN:
                return 0
            wd10, _, _ = wall_pierce_dir(sym, b, walls_list, min_tier=1.0)
            dset = dmap.get(bi_idx, set())
            valid = []
            for d in (1, -1):
                if not ((wd10 == d) or (d in dset)):
                    continue
                opp30, _, _, _ = pair_wall_stats(b["time"], d, pair_r, lookback_bars=6)
                if opp30 < 2.0 or (d * float(b.get("delta_bar", 0.0) or 0.0)) >= 0.0 or not vwap_dist_ok(b, d, min_atr=0.8):
                    continue
                valid.append(d)
            return valid[0] if len(valid) == 1 else 0

        def pref_divs(sym: str, rec: dict) -> Dict[int, Set[int]]:
            bars = rec["bars"]
            walls = rec["walls"]
            lvls = sorted(w["price"] for w in walls if w["type"] in _M.LEVEL_TYPES)
            bm = [{"time": str(x["time"])[:5], "open": float(x["open"]), "high": float(x["high"]), "low": float(x["low"]), "close": float(x["close"])} for x in bars]
            atrm = _M.atr_series(bm, _M.PARAMS[sym]["tick"])
            wvs = build_custom_mt5_wave(bars, sym, w_wyk, w_porte, w_delta, w_estip, wick_k, w_det, ef, es)
            return compute_divs_custom(bars, lvls, atrm, sym, wvs, r_atr=r_atr, k_v31=k_v31, open_module=open_mod, f1=f1, max_gap=max_gap)

        for ts in common_ts:
            pw = make_prefix_payload(raw["WIN"], ts, ts_to_idx_w[ts])
            pd_ = make_prefix_payload(raw["WDO"], ts, ts_to_idx_d[ts])
            if pw is None or pd_ is None:
                continue
            aw = eng.analyze_asset(pw)
            ad = eng.analyze_asset(pd_)
            rw = build_asset_record("WIN", {**pw, **aw}, wl)
            rd = build_asset_record("WDO", {**pd_, **ad}, wl)
            if rw is None or rd is None or not rw["bars"] or not rd["bars"]:
                continue
            if ts not in full_ts_w or ts not in full_ts_d:
                continue

            pd_w = pref_divs("WIN", rw)
            pd_d = pref_divs("WDO", rd)

            sw_p = eval_bar("WIN", rw["bars"], len(rw["bars"]) - 1, rw["walls"], rd, pd_w)
            sd_p = eval_bar("WDO", rd["bars"], len(rd["bars"]) - 1, rd["walls"], rw, pd_d)
            sw_f = eval_bar("WIN", sess_full["WIN"]["bars"], full_ts_w[ts], sess_full["WIN"]["walls"], sess_full["WDO"], full_divs_w)
            sd_f = eval_bar("WDO", sess_full["WDO"]["bars"], full_ts_d[ts], sess_full["WDO"]["walls"], sess_full["WIN"], full_divs_d)

            total_checks += 2
            if sw_p != sw_f:
                day_mism += 1
                total_mismatches += 1
                print(f"  [MISMATCH] {dt} WIN {rw['bars'][-1]['time']} pref={sw_p} full={sw_f}")
            if sd_p != sd_f:
                day_mism += 1
                total_mismatches += 1
                print(f"  [MISMATCH] {dt} WDO {rd['bars'][-1]['time']} pref={sd_p} full={sd_f}")

            if sw_p != 0:
                total_pref_sigs += 1
                day_sigs += 1
            if sd_p != 0:
                total_pref_sigs += 1
                day_sigs += 1
            if sw_f != 0:
                total_full_sigs += 1
            if sd_f != 0:
                total_full_sigs += 1

            for sym, rec, pair_r, dmap in (("WIN", rw, rd, pd_w), ("WDO", rd, rw, pd_d)):
                for j in range(len(rec["bars"])):
                    bts = int(rec["bars"][j]["timestamp"])
                    s_now = eval_bar(sym, rec["bars"], j, rec["walls"], pair_r, dmap)
                    if bts in prev_sigs[sym]:
                        if prev_sigs[sym][bts] != s_now:
                            day_rep += 1
                            total_repaints += 1
                            print(f"  [REPAINT] {dt} {sym} {rec['bars'][j]['time']} old={prev_sigs[sym][bts]} new={s_now}")
                    else:
                        prev_sigs[sym][bts] = s_now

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
    mt5_dates = discover_mt5_dates()

    base = prepare_base_cache(sessions, dates)
    rows_9a = run_step_9a(base, dates, split_idx)
    top2_mixes = rows_9a[:2]
    best_flow_lbl, best_flow_cfg, _ = run_step_9b(base, dates, split_idx, top2_mixes)
    best_div_lbl, best_div_cfg, _ = run_step_9c(base, dates, split_idx, best_flow_lbl, best_flow_cfg)
    run_step_9d_verification(sessions, base, dates, split_idx, wl, mt5_dates, best_flow_cfg, best_div_cfg)


if __name__ == "__main__":
    main()
