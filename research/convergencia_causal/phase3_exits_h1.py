# -*- coding: utf-8 -*-
"""
Fase 3 — Arquitetura de Stop, Alvo e Gestão de Posição (ESTRITAMENTE no H1).

Usa exclusivamente `dataset_224d.pkl` truncado em `sessions[:split_idx]` (112 pregões: 2026-01-02 .. 2026-06-18).
Nunca acessa dados do 2o semestre (OOS).
"""
from __future__ import annotations

import os
import pickle
import sys
from collections import defaultdict
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if THIS_DIR not in sys.path:
    sys.path.insert(0, THIS_DIR)

from phase1_discovery_h1 import (  # noqa: E402
    COST_BRL,
    MULT_BRL,
    PKL_PATH,
    TICK,
    pair_wall_stats,
    poc_dist_ok,
    round_tick,
    summarize_trades,
    to_min,
    vwap_dist_ok,
    wall_reject_dir,
)
from phase2_confluences_h1 import (  # noqa: E402
    enrich_h1_rolling_medians,
    in_op_window,
)


def make_m3_win():
    def m3(sym, t, r, pr):
        if sym != "WIN" or t < 1:
            return 0
        b = r["bars"][t]
        if to_min(b["time"]) < 10 * 60:
            return 0
        pb = r["bars"][t - 1]
        d = 0
        if b["close"] > pb["day_high_inc"] and b["close"] > b["open"]:
            d = 1
        elif b["close"] < pb["day_low_inc"] and b["close"] < b["open"]:
            d = -1
        if d == 0:
            return 0
        if d * float(b.get("inst_aggr_delta") or 0.0) <= 1.5 * b["_med20_inst_aggr_delta"]:
            return 0
        oi = pr["t_map"].get(b["time"])
        if oi is None or oi < 1:
            return 0
        ob = pr["bars"][oi]
        pob = pr["bars"][oi - 1]
        p_break = (ob["close"] < pob["day_low_inc"]) if d == 1 else (ob["close"] > pob["day_high_inc"])
        o_ia = float(ob.get("inst_aggr_delta") or 0.0)
        return d if (p_break or (o_ia * (-d) > ob["_med20_inst_aggr_delta"])) else 0
    return m3


def make_finalist_signals():
    m3_win = make_m3_win()

    def wdo_c2h(sym, t, r, pr):
        if sym != "WDO":
            return 0
        b = r["bars"][t]
        for dv in (b.get("divs") or []):
            d = int(dv["div_dir"])
            if not vwap_dist_ok(b, d, 0.4):
                continue
            opp_t, _, _, _ = pair_wall_stats(b["time"], d, pr, 6)
            if opp_t < 2.0:
                continue
            if not in_op_window("WDO", b["time"]):
                continue
            return d
        return 0

    def win_rej(sym, t, r, pr, par_opp=False, gamma_neg=False):
        if sym != "WIN":
            return 0
        b = r["bars"][t]
        d = wall_reject_dir(b, 2.0)
        if d == 0 or not (10 * 60 <= to_min(b["time"]) <= 16 * 60):
            return 0
        if not (vwap_dist_ok(b, d, 0.5) or poc_dist_ok(b, d, 0.5)):
            return 0
        if par_opp:
            opp_t, _, _, _ = pair_wall_stats(b["time"], d, pr, 6)
            if opp_t < 2.0:
                return 0
        if gamma_neg and b.get("above_flip") is not False:
            return 0
        return d

    def p5(sym, t, r, pr):
        return wdo_c2h(sym, t, r, pr) if sym == "WDO" else win_rej(sym, t, r, pr, par_opp=True)

    def p7(sym, t, r, pr):
        return wdo_c2h(sym, t, r, pr) if sym == "WDO" else win_rej(sym, t, r, pr, gamma_neg=True)

    def p3(sym, t, r, pr):
        return wdo_c2h(sym, t, r, pr) if sym == "WDO" else win_rej(sym, t, r, pr)

    def p8(sym, t, r, pr):
        if sym == "WDO":
            return wdo_c2h(sym, t, r, pr)
        d = win_rej(sym, t, r, pr)
        if d != 0:
            return d
        return m3_win(sym, t, r, pr)

    return [
        ("P5 (Assim Seletivo)", p5),
        ("P7 (Assim <Flip)",    p7),
        ("P3 (Assim Base ~2/d)",p3),
        ("P8 (P3 + M3 ~3.1/d)", p8),
    ]


def compute_stop_dist(sym: str, b: dict, d: int, sl_mode: str) -> float:
    atr = float(b["atr14"])
    tick = TICK[sym]
    min_sl = max(tick * 2, round_tick(0.5 * atr, sym))
    max_sl = round_tick(1.4 * atr, sym)

    if sl_mode == "S1_08":
        return max(tick * 2, round_tick(0.8 * atr, sym))
    if sl_mode == "S2_10":
        return max(tick * 2, round_tick(1.0 * atr, sym))
    if sl_mode == "S3_12":
        return max(tick * 2, round_tick(1.2 * atr, sym))

    entry_est = float(b["close"])  # fallback reference; actual fill is open[t+1] passed below?
    if sl_mode == "S4_WALL":
        wpx = float(b.get("sup_px") or 0.0) if d == 1 else float(b.get("res_px") or 0.0)
        if wpx <= 0:
            return max(tick * 2, round_tick(1.0 * atr, sym))
        buf = 35.0 if sym == "WIN" else 1.5
        cand = ((entry_est - wpx) if d == 1 else (wpx - entry_est)) + buf
        cand = max(min_sl, min(max_sl, round_tick(cand, sym)))
        return max(tick * 2, cand)

    if sl_mode == "S5_CANDLE":
        epx = float(b["low"]) if d == 1 else float(b["high"])
        buf = 20.0 if sym == "WIN" else 1.0
        cand = ((entry_est - epx) if d == 1 else (epx - entry_est)) + buf
        cand = max(min_sl, min(max_sl, round_tick(cand, sym)))
        return max(tick * 2, cand)

    return max(tick * 2, round_tick(1.0 * atr, sym))


def simulate_exit(
    h1_sessions: List[dict],
    sig_fn: Callable,
    sl_mode: str,
    tp_mode: str,
) -> dict:
    trades = []
    n_days = len(h1_sessions)
    for di, sess in enumerate(h1_sessions):
        for sym in ("WIN", "WDO"):
            rec = sess[sym]
            prec = sess["WDO" if sym == "WIN" else "WIN"]
            bars = rec["bars"]
            n_b = len(bars)
            tick = TICK[sym]
            busy_until = -1
            for t in range(3, n_b - 2):
                if t <= busy_until:
                    continue
                d = sig_fn(sym, t, rec, prec)
                if d not in (1, -1):
                    continue
                b = bars[t]
                entry = round_tick(bars[t + 1]["open"], sym)
                atr = float(b["atr14"])

                # Compute sl_d
                if sl_mode in ("S1_08", "S2_10", "S3_12"):
                    sl_d = compute_stop_dist(sym, b, d, sl_mode)
                elif sl_mode == "S4_WALL":
                    wpx = float(b.get("sup_px") or 0.0) if d == 1 else float(b.get("res_px") or 0.0)
                    if wpx > 0:
                        buf = 35.0 if sym == "WIN" else 1.5
                        raw_d = ((entry - wpx) if d == 1 else (wpx - entry)) + buf
                        sl_d = max(round_tick(0.5 * atr, sym), min(round_tick(1.4 * atr, sym), round_tick(raw_d, sym)))
                        sl_d = max(tick * 2, sl_d)
                    else:
                        sl_d = max(tick * 2, round_tick(1.0 * atr, sym))
                elif sl_mode == "S5_CANDLE":
                    epx = float(b["low"]) if d == 1 else float(b["high"])
                    buf = 20.0 if sym == "WIN" else 1.0
                    raw_d = ((entry - epx) if d == 1 else (epx - entry)) + buf
                    sl_d = max(round_tick(0.5 * atr, sym), min(round_tick(1.4 * atr, sym), round_tick(raw_d, sym)))
                    sl_d = max(tick * 2, sl_d)
                else:
                    sl_d = max(tick * 2, round_tick(1.0 * atr, sym))

                # Default target distance
                def r_dist(mult: float) -> float:
                    return max(tick * 2, round_tick(mult * sl_d, sym))

                tp_d = r_dist(1.5)
                part_d = 0.0
                use_partial = False
                use_be = False
                be_trig = 0.0
                max_bars = 9999

                if tp_mode == "T1_12R":
                    tp_d = r_dist(1.2)
                elif tp_mode == "T2_15R":
                    tp_d = r_dist(1.5)
                elif tp_mode == "T3_20R":
                    tp_d = r_dist(2.0)
                elif tp_mode == "T4_VWAP":
                    vd = round_tick((float(b["vwap_inc"]) - entry) * d, sym)
                    tp_d = vd if vd >= r_dist(0.7) else r_dist(1.5)
                elif tp_mode == "T5_VWAP_POC":
                    cands_d = []
                    for ref in (float(b["vwap_inc"]), float(b["poc_inc"])):
                        dd_ = round_tick((ref - entry) * d, sym)
                        if dd_ >= r_dist(0.8):
                            cands_d.append(dd_)
                    tp_d = min(cands_d) if cands_d else r_dist(1.5)
                elif tp_mode == "T6_WALL":
                    dist_w = float(b["next_res_dist_atr"] if d == 1 else b["next_sup_dist_atr"]) * atr
                    dw_tick = round_tick(dist_w, sym)
                    tp_d = dw_tick if r_dist(0.8) <= dw_tick <= r_dist(2.5) else r_dist(1.5)
                elif tp_mode == "T7_P50_10_20":
                    use_partial = True; use_be = True
                    part_d = r_dist(1.0); tp_d = r_dist(2.0)
                elif tp_mode == "T8_P50_12_22":
                    use_partial = True; use_be = True
                    part_d = r_dist(1.2); tp_d = r_dist(2.2)
                elif tp_mode == "T9_15R_T60":
                    tp_d = r_dist(1.5); max_bars = 12
                elif tp_mode == "T10_15R_T90":
                    tp_d = r_dist(1.5); max_bars = 18
                elif tp_mode == "T11_20R_BE10":
                    use_be = True; be_trig = r_dist(1.0); tp_d = r_dist(2.0)
                elif tp_mode == "T12_20R_BE12_T90":
                    use_be = True; be_trig = r_dist(1.2); tp_d = r_dist(2.0); max_bars = 18

                # Run causal simulation from bar t+1
                pnl_pts = (bars[-1]["close"] - entry) * d
                exit_k = n_b - 1
                hit1 = False
                be_active = False

                for k in range(t + 1, n_b):
                    bh, bl, bc = bars[k]["high"], bars[k]["low"], bars[k]["close"]
                    fav = (bh - entry) if d == 1 else (entry - bl)
                    adv = (entry - bl) if d == 1 else (bh - entry)

                    if use_partial:
                        if not hit1:
                            if adv >= sl_d:
                                pnl_pts = -sl_d; exit_k = k; break
                            if fav >= tp_d:
                                pnl_pts = 0.5 * part_d + 0.5 * tp_d; exit_k = k; break
                            if fav >= part_d:
                                hit1 = True
                                be_active = True
                        else:
                            if adv >= 0.0:
                                pnl_pts = 0.5 * part_d; exit_k = k; break
                            if fav >= tp_d:
                                pnl_pts = 0.5 * part_d + 0.5 * tp_d; exit_k = k; break
                    else:
                        if not be_active:
                            if adv >= sl_d:
                                pnl_pts = -sl_d; exit_k = k; break
                            if fav >= tp_d:
                                pnl_pts = tp_d; exit_k = k; break
                            if use_be and fav >= be_trig:
                                be_active = True
                            elif (k - t) >= max_bars:
                                pnl_pts = (bc - entry) * d; exit_k = k; break
                        else:
                            if adv >= 0.0:
                                pnl_pts = 0.0; exit_k = k; break
                            if fav >= tp_d:
                                pnl_pts = tp_d; exit_k = k; break
                            if (k - t) >= max_bars:
                                pnl_pts = (bc - entry) * d; exit_k = k; break

                if exit_k == n_b - 1 and use_partial and hit1:
                    # Still open at EOD with 50% closed at part_d
                    if pnl_pts != 0.5 * part_d + 0.5 * tp_d and pnl_pts != 0.5 * part_d:
                        pnl_pts = 0.5 * part_d + 0.5 * ((bars[-1]["close"] - entry) * d)

                busy_until = exit_k
                gross = pnl_pts * MULT_BRL[sym]
                net = gross - COST_BRL[sym]
                trades.append({
                    "di": di, "date": sess["date"], "sym": sym, "time": b["time"],
                    "gross": gross, "net": net, "r_net": net / max(1e-6, sl_d * MULT_BRL[sym]),
                })

    res = summarize_trades(trades, n_days)
    # Monthly positive & max losing streak
    h1_months = sorted(set(s["date"][:7] for s in h1_sessions))
    by_m = defaultdict(float)
    for tr in trades:
        by_m[tr["date"][:7]] += tr["net"]
    res["pos_m"] = sum(1 for ym in h1_months if by_m[ym] > 0)
    res["tot_m"] = len(h1_months)
    cur = mxs = 0
    for tr in sorted(trades, key=lambda x: (x["di"], x["time"])):
        if tr["net"] < -0.01:
            cur += 1; mxs = max(mxs, cur)
        elif tr["net"] > 0.01:
            cur = 0
    res["seq_l"] = mxs
    res["ret_dd"] = (res["net"] / abs(res["dd"])) if res["dd"] < 0 else 99.9
    return res


def print_row(lbl: str, r: dict):
    print(
        f"{lbl:<34} | {r['n']:>3} {r['wr']:>5.1f} {r['pf_g']:>5.2f} {r['pf_n']:>5.2f} "
        f"{r['net']:>+7.0f} {r['dd']:>6.0f} {r['ret_dd']:>5.1f}x | {r['pf_w']:>5.2f} {r['pf_d']:>5.2f} "
        f"{r['pos_m']:>1}/{r['tot_m']} {r['seq_l']:>3}"
    )


def main():
    with open(PKL_PATH, "rb") as f:
        data = pickle.load(f)

    split_idx = int(data["split_idx"])
    h1 = data["sessions"][:split_idx]
    enrich_h1_rolling_medians(h1)
    print(f"FASE 3 (SOMENTE H1): {len(h1)} pregoes ({h1[0]['date']} .. {h1[-1]['date']})")

    finalists = make_finalist_signals()

    # Check exact Fase 2 parity first!
    expected = {"P5": (133, 1.90), "P7": (151, 1.74), "P3": (223, 1.54), "P8": (351, 1.39)}
    for fname, fn in finalists:
        code = fname.split()[0]
        r_chk = simulate_exit(h1, fn, "S2_10", "T2_15R")
        exp_n, exp_pf = expected[code]
        assert r_chk["n"] == exp_n and abs(r_chk["pf_n"] - exp_pf) <= 0.02, f"Parity mismatch {code}: {r_chk['n']} {r_chk['pf_n']:.2f}"
    print("PARIDADE COM FASE 2 VERIFICADA (S2 + T2 identico em P5, P7, P3, P8)!\n")

    sl_modes = [
        ("S1. SL 0.8x ATR (TP 1.5R)",   "S1_08"),
        ("S2. SL 1.0x ATR (baseline)",  "S2_10"),
        ("S3. SL 1.2x ATR (TP 1.5R)",   "S3_12"),
        ("S4. SL Estrutural Wall",      "S4_WALL"),
        ("S5. SL Estrutural Candle",    "S5_CANDLE"),
    ]

    print("=== PARTE 1 — GEOMETRIA DE STOP (TP = 1.5x risco, H1) ===")
    best_sl_per_fin = {}
    for fname, fn in finalists:
        print(f"\n-- {fname} --")
        print(f"{'Stop Mode':<34} | {'n':>3} {'WR%':>5} {'PF_B':>5} {'PF_L':>5} {'R$ Liq':>7} {'DD':>6} {'RetDD':>6} | {'PF_W':>5} {'PF_D':>5} {'M+':>3} {'Seq':>3}")
        best_m, best_score = "S2_10", -1e9
        for lbl, sm in sl_modes:
            r = simulate_exit(h1, fn, sm, "T2_15R")
            print_row(lbl, r)
            sc = r["pf_n"] * 1000 + r["net"] * 0.2
            if sm != "S2_10" and sc > best_score:
                best_score = sc; best_m = sm
        best_sl_per_fin[fname] = best_m

    tp_modes = [
        ("T1. Fixo 1.2R",                    "T1_12R"),
        ("T2. Fixo 1.5R (baseline)",         "T2_15R"),
        ("T3. Fixo 2.0R",                    "T3_20R"),
        ("T4. Alvo VWAP (min 0.7R)",         "T4_VWAP"),
        ("T5. Alvo VWAP/POC (min 0.8R)",     "T5_VWAP_POC"),
        ("T6. Alvo prox Wall>=2 (0.8-2.5R)", "T6_WALL"),
        ("T7. Parcial 50% 1.0R+BE+2.0R",     "T7_P50_10_20"),
        ("T8. Parcial 50% 1.2R+BE+2.2R",     "T8_P50_12_22"),
        ("T9. 1.5R + Stop Tempo 60m",        "T9_15R_T60"),
        ("T10. 1.5R + Stop Tempo 90m",       "T10_15R_T90"),
        ("T11. 2.0R + BE apos 1.0R",         "T11_20R_BE10"),
        ("T12. 2.0R + BE 1.2R + Tempo 90m",  "T12_20R_BE12_T90"),
    ]

    print("\n\n=== PARTE 2 — ALVO & GESTAO (SL 1.0x ATR E MELHOR STOP ALTERNATIVO, H1) ===")
    for fname, fn in finalists:
        alt_sl = best_sl_per_fin[fname]
        for slm in ("S2_10", alt_sl):
            print(f"\n-- {fname} | Stop={slm} --")
            print(f"{'Target / Gestao':<34} | {'n':>3} {'WR%':>5} {'PF_B':>5} {'PF_L':>5} {'R$ Liq':>7} {'DD':>6} {'RetDD':>6} | {'PF_W':>5} {'PF_D':>5} {'M+':>3} {'Seq':>3}")
            for lbl, tm in tp_modes:
                r = simulate_exit(h1, fn, slm, tm)
                print_row(lbl, r)


if __name__ == "__main__":
    main()
