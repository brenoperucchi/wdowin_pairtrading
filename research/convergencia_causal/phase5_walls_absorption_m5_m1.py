# -*- coding: utf-8 -*-
"""
Fase 5 — Walls (LEVE + MÉDIA + FORTE) com Critérios Rígidos de Absorção em M5 (224d) e M1 (~180d).

100% causal (somente barras fechadas, entrada realista em open[t+1], 1 posição por ativo de cada vez,
desempate pessimista pró-stop, custos descontados WIN R$ 2,00 / WDO R$ 5,00), reportando
H1 (Treino) vs. H2 (OOS) vs. Total lado a lado.
"""
from __future__ import annotations

import csv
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
    round_tick,
    summarize_trades,
    to_min,
    vwap_dist_ok,
)

M1_PATHS = {
    "WIN": os.path.join(ROOT, "data", "mt5_rates", "mt5_WIN_N_M1.csv"),
    "WDO": os.path.join(ROOT, "data", "mt5_rates", "mt5_WDO_N_M1.csv"),
}


# ══════════════════════════════════════════════════════════════════════════════
# PARTE A — M5: WALLS (LEVE / MÉDIA / FORTE) + ABSORÇÃO RÍGIDA (224 PREGÕES)
# ══════════════════════════════════════════════════════════════════════════════

def enrich_m5_rolling(sessions: List[dict]) -> None:
    cols = ("total_vol", "inst_pass_delta", "wyckoff_abs_bar", "ret_delta_bar", "delta_bar", "inst_aggr_delta")
    for sess in sessions:
        for sym in ("WIN", "WDO"):
            bars = sess[sym]["bars"]
            n = len(bars)
            for col in cols:
                vals = [abs(float(b.get(col) or 0.0)) for b in bars]
                mk = f"_m20_{col}"
                for t in range(n):
                    w = vals[max(0, t - 20):t + 1]
                    bars[t][mk] = float(np.median(w)) if w else 0.0


def wall_pierce_dir(sym: str, b: dict, walls: List[dict], min_tier: float = 1.0) -> Tuple[int, float, float]:
    """
    Detector de Spring/Upthrust ou Rejeição com pavio longo em Wall (tier >= min_tier, ignora MID 0.5).
    Retorna (dir, wall_px, wall_tier) com dir in (+1, -1, 0).
    """
    tol = 120.0 if sym == "WIN" else 4.5
    o, h, l, c = b["open"], b["high"], b["low"], b["close"]
    rng = max(h - l, 1e-6)
    lw = (min(o, c) - l) / rng
    uw = (h - max(o, c)) / rng

    best_bull = (0.0, 0.0)  # (tier, wp)
    best_bear = (0.0, 0.0)
    for w in walls:
        wt = float(w.get("_tier") or 0.0)
        if wt < min_tier:
            continue
        wp = float(w.get("price") or 0.0)
        if wp <= 0:
            continue
        # Buy spring: wick furou abaixo da wall e fechou acima (ou tocou com pavio >=45% e close > open)
        if (l < wp <= c) or (abs(l - wp) <= tol and c > o and lw >= 0.45):
            if wt > best_bull[0]:
                best_bull = (wt, wp)
        # Sell upthrust: wick furou acima da wall e fechou abaixo (ou tocou com pavio >=45% e close < open)
        if (h > wp >= c) or (abs(h - wp) <= tol and c < o and uw >= 0.45):
            if wt > best_bear[0]:
                best_bear = (wt, wp)

    bull_ok = best_bull[0] > 0
    bear_ok = best_bear[0] > 0
    if bull_ok and not bear_ok:
        return 1, best_bull[1], best_bull[0]
    if bear_ok and not bull_ok:
        return -1, best_bear[1], best_bear[0]
    if bull_ok and bear_ok:
        if best_bull[0] > best_bear[0]:
            return 1, best_bull[1], best_bull[0]
        if best_bear[0] > best_bull[0]:
            return -1, best_bear[1], best_bear[0]
    return 0, 0.0, 0.0


def wall_breakout_dir(b: dict, pb: dict, walls: List[dict], min_tier: float = 1.0) -> int:
    """W10 controle: rompimento limpo de Wall com corpo > 65% do range e vol >= 1.5x med20."""
    o, h, l, c = b["open"], b["high"], b["low"], b["close"]
    rng = max(h - l, 1e-6)
    body = abs(c - o) / rng
    if body < 0.65:
        return 0
    if float(b.get("total_vol") or 0.0) < 1.5 * float(b.get("_m20_total_vol") or 1.0):
        return 0
    pc = pb["close"]
    bull = any(w["_tier"] >= min_tier and pc <= w["price"] < c and c > o for w in walls)
    bear = any(w["_tier"] >= min_tier and pc >= w["price"] > c and c < o for w in walls)
    if bull and not bear:
        return 1
    if bear and not bull:
        return -1
    return 0


def sim_m5(sessions: List[dict], fn: Callable, sl_mult: float = 1.0, tp_mult: float = 1.5) -> dict:
    trades = []
    for di, sess in enumerate(sessions):
        for sym in ("WIN", "WDO"):
            rec = sess[sym]; prec = sess["WDO" if sym == "WIN" else "WIN"]
            bars = rec["bars"]; n_b = len(bars); tick = TICK[sym]
            busy = -1
            for t in range(3, n_b - 2):
                if t <= busy:
                    continue
                d = fn(sym, t, rec, prec)
                if d not in (1, -1):
                    continue
                entry = round_tick(bars[t + 1]["open"], sym)
                atr = float(bars[t]["atr14"])
                sl_d = max(tick * 2, round_tick(sl_mult * atr, sym))
                tp_d = max(tick * 2, round_tick(tp_mult * sl_d, sym))
                pnl_pts = (bars[-1]["close"] - entry) * d
                ek = n_b - 1
                for k in range(t + 1, n_b):
                    fav = (bars[k]["high"] - entry) if d == 1 else (entry - bars[k]["low"])
                    adv = (entry - bars[k]["low"]) if d == 1 else (bars[k]["high"] - entry)
                    if adv >= sl_d:
                        pnl_pts = -sl_d; ek = k; break
                    if fav >= tp_d:
                        pnl_pts = tp_d; ek = k; break
                busy = ek
                gross = pnl_pts * MULT_BRL[sym]
                net = gross - COST_BRL[sym]
                trades.append({"di": di, "date": sess["date"], "sym": sym, "time": bars[t]["time"], "gross": gross, "net": net, "r_net": net / max(1e-6, sl_d * MULT_BRL[sym])})
    return summarize_trades(trades, len(sessions))


# ══════════════════════════════════════════════════════════════════════════════
# PARTE B — M1: WALLS (LEVE / MÉDIA / FORTE) + VOLUME CLÍMAX / ABSORÇÃO
# ══════════════════════════════════════════════════════════════════════════════

def load_m1_csv_by_date(sym: str) -> Dict[str, List[dict]]:
    by_d: Dict[str, List[dict]] = defaultdict(list)
    path = M1_PATHS[sym]
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        reader = csv.DictReader(f)
        for row in reader:
            ts = row["t"]
            d = ts[:10]
            hhmm = ts[11:16]
            by_d[d].append({
                "time": hhmm,
                "min": to_min(hhmm),
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": float(row["close"]),
                "vol": float(row.get("real_volume") or row.get("tick_volume") or 0.0),
            })
    return by_d


def build_m1_sessions(sessions: List[dict]) -> List[dict]:
    win_m1 = load_m1_csv_by_date("WIN")
    wdo_m1 = load_m1_csv_by_date("WDO")
    out = []
    skipped_align = 0

    for sess in sessions:
        d = sess["date"]
        if d not in win_m1 or d not in wdo_m1:
            continue
        wb = win_m1[d]; db = wdo_m1[d]
        if len(wb) < 200 or len(db) < 200:
            continue

        # Sanity check price alignment vs M5 dataset at 12:00
        aligned = True
        for sym, m1b in (("WIN", wb), ("WDO", db)):
            m1_12 = [x["close"] for x in m1b if x["time"] == "12:00"]
            m5_12 = [x["close"] for x in sess[sym]["bars"] if x["time"] == "12:00"]
            if m1_12 and m5_12:
                if abs(m1_12[0] - m5_12[0]) / max(1e-6, m5_12[0]) > 0.005:
                    aligned = False
                    break
        if not aligned:
            skipped_align += 1
            continue

        # Precompute strictly causal M1 atr20, med20_vol, vwap_inc, and closed M5 index map
        rec_out = {"date": d}
        for sym, raw_bars in (("WIN", wb), ("WDO", db)):
            trs = []
            vols = []
            cpv = cv = 0.0
            m5_bars = sess[sym]["bars"]
            m5_mins = [to_min(x["time"]) for x in m5_bars]
            m5_ptr = -1
            enriched = []
            for i, b in enumerate(raw_bars):
                pc = raw_bars[i - 1]["close"] if i > 0 else b["open"]
                trs.append(max(b["high"] - b["low"], abs(b["high"] - pc), abs(b["low"] - pc)))
                vols.append(b["vol"])
                atr20 = float(np.mean(trs[max(0, i - 19):i + 1]))
                if atr20 <= 0:
                    atr20 = 35.0 if sym == "WIN" else 1.5
                med20_v = float(np.median(vols[max(0, i - 20):i + 1]))
                tp = (b["high"] + b["low"] + b["close"]) / 3.0
                v = b["vol"] if b["vol"] > 0 else 1.0
                cpv += tp * v; cv += v
                vwap_inc = cpv / max(1.0, cv)

                # Last STRICTLY CLOSED M5 bar before minute b["min"]:
                # M5 bar stamped HH:MM covers [HH:MM, HH:MM+4], closes at HH:MM+5 -> min_m5 + 4 < b["min"]
                while (m5_ptr + 1) < len(m5_mins) and (m5_mins[m5_ptr + 1] + 4) < b["min"]:
                    m5_ptr += 1

                bc = dict(b)
                bc["atr20"] = atr20
                bc["med20_vol"] = med20_v
                bc["vwap_inc"] = vwap_inc
                bc["last_closed_m5"] = m5_ptr
                enriched.append(bc)

            rec_out[sym] = {
                "bars": enriched,
                "walls": sess[sym]["walls"],
                "m5_bars": m5_bars,
            }
        rec_out["m5_sess"] = sess
        out.append(rec_out)

    print(f"M1 sessoes alinhadas: {len(out)} (ignoradas por divergencia de preco: {skipped_align})")
    return out


def m1_wall_pierce(sym: str, b: dict, walls: List[dict], min_tier: float = 1.0, min_wick: float = 0.45, min_vol_x: float = 1.5) -> Tuple[int, float, float]:
    if b["vol"] < min_vol_x * max(1.0, b["med20_vol"]):
        return 0, 0.0, 0.0
    o, h, l, c = b["open"], b["high"], b["low"], b["close"]
    rng = max(h - l, 1e-6)
    lw = (min(o, c) - l) / rng
    uw = (h - max(o, c)) / rng
    best_b = (0.0, 0.0)
    best_s = (0.0, 0.0)
    for w in walls:
        wt = float(w.get("_tier") or 0.0)
        if wt < min_tier:
            continue
        wp = float(w.get("price") or 0.0)
        if wp <= 0:
            continue
        if l < wp <= c and lw >= min_wick and c >= o:
            if wt > best_b[0]:
                best_b = (wt, wp)
        if h > wp >= c and uw >= min_wick and c <= o:
            if wt > best_s[0]:
                best_s = (wt, wp)
    if best_b[0] > 0 and best_s[0] == 0:
        return 1, best_b[1], best_b[0]
    if best_s[0] > 0 and best_b[0] == 0:
        return -1, best_s[1], best_s[0]
    return 0, 0.0, 0.0


def sim_m1(m1_sessions: List[dict], fn: Callable, sl_mode: str = "ATR2", tp_mult: float = 1.5) -> dict:
    trades = []
    for di, sess in enumerate(m1_sessions):
        for sym in ("WIN", "WDO"):
            rec = sess[sym]; prec_m5 = sess["m5_sess"]["WDO" if sym == "WIN" else "WIN"]
            bars = rec["bars"]; n_b = len(bars); tick = TICK[sym]
            busy = -1
            for i in range(20, n_b - 2):
                if i <= busy:
                    continue
                d, wpx, _wt = fn(sym, i, rec, prec_m5)
                if d not in (1, -1):
                    continue
                entry = round_tick(bars[i + 1]["open"], sym)
                atr = float(bars[i]["atr20"])
                if sl_mode == "WALL_TIGHT" and wpx > 0:
                    buf = 25.0 if sym == "WIN" else 1.0
                    raw_d = ((entry - wpx) if d == 1 else (wpx - entry)) + buf
                    sl_d = max(round_tick(1.2 * atr, sym), min(round_tick(3.5 * atr, sym), round_tick(raw_d, sym)))
                    sl_d = max(tick * 2, sl_d)
                else:
                    sl_d = max(tick * 3, round_tick(2.0 * atr, sym))
                tp_d = max(tick * 3, round_tick(tp_mult * sl_d, sym))
                pnl_pts = (bars[-1]["close"] - entry) * d
                ek = n_b - 1
                for k in range(i + 1, n_b):
                    fav = (bars[k]["high"] - entry) if d == 1 else (entry - bars[k]["low"])
                    adv = (entry - bars[k]["low"]) if d == 1 else (bars[k]["high"] - entry)
                    if adv >= sl_d:
                        pnl_pts = -sl_d; ek = k; break
                    if fav >= tp_d:
                        pnl_pts = tp_d; ek = k; break
                busy = ek
                gross = pnl_pts * MULT_BRL[sym]
                net = gross - COST_BRL[sym]
                trades.append({"di": di, "date": sess["date"], "sym": sym, "time": bars[i]["time"], "gross": gross, "net": net, "r_net": net / max(1e-6, sl_d * MULT_BRL[sym])})
    return summarize_trades(trades, len(m1_sessions))


def fmt_blk(r: dict, n_days: int) -> str:
    return f"{r['n']:>4} ({r['n']/max(1,n_days):4.2f}) {r['wr']:>4.0f}% {r['pf_n']:>4.2f} {r['net']:>+6.0f} {r['dd']:>5.0f}"


def main():
    with open(PKL_PATH, "rb") as f:
        data = pickle.load(f)
    all_sess = data["sessions"]
    split_idx = int(data["split_idx"])
    enrich_m5_rolling(all_sess)
    h1 = all_sess[:split_idx]
    h2 = all_sess[split_idx:]
    print(f"FASE 5 — M5: H1={len(h1)}d ({h1[0]['date']}..{h1[-1]['date']}) | H2={len(h2)}d ({h2[0]['date']}..{h2[-1]['date']})")

    # --- Definicao das regras M5 ---
    def mk_m5_rule(min_tier=1.0, check_fn=None, req_vwap=False, par_min_tier=0.0):
        def fn(sym, t, r, pr):
            b = r["bars"][t]
            d, _, _ = wall_pierce_dir(sym, b, r["walls"], min_tier)
            if d == 0:
                return 0
            if req_vwap and not vwap_dist_ok(b, d, 0.5):
                return 0
            if par_min_tier > 0:
                opp_t, _, _, _ = pair_wall_stats(b["time"], d, pr, 6)
                if opp_t < par_min_tier:
                    return 0
            if check_fn is not None and not check_fn(sym, t, r, pr, d):
                return 0
            return d
        return fn

    def chk_vol_wick(sym, t, r, pr, d):
        b = r["bars"][t]
        o, h, l, c = b["open"], b["high"], b["low"], b["close"]
        rng = max(h - l, 1e-6)
        wk = ((min(o, c) - l) if d == 1 else (h - max(o, c))) / rng
        return wk >= 0.45 and float(b.get("total_vol") or 0.0) >= 1.2 * b["_m20_total_vol"]

    def chk_delta_opp(sym, t, r, pr, d):
        return (d * float(r["bars"][t].get("delta_bar") or 0.0)) < 0

    def chk_inst_pass_15(sym, t, r, pr, d):
        b = r["bars"][t]
        return (d * float(b.get("inst_pass_delta") or 0.0)) >= 1.5 * b["_m20_inst_pass_delta"]

    def chk_inst_pass_20(sym, t, r, pr, d):
        b = r["bars"][t]
        return (d * float(b.get("inst_pass_delta") or 0.0)) >= 2.0 * b["_m20_inst_pass_delta"]

    def chk_wyk_15(sym, t, r, pr, d):
        b = r["bars"][t]
        return (d * float(b.get("wyckoff_abs_bar") or 0.0)) >= 1.5 * b["_m20_wyckoff_abs_bar"]

    def chk_var_15(sym, t, r, pr, d):
        b = r["bars"][t]
        return (d * float(b.get("ret_delta_bar") or 0.0)) <= -1.5 * b["_m20_ret_delta_bar"]

    def chk_delta_or_pass(sym, t, r, pr, d):
        return chk_delta_opp(sym, t, r, pr, d) or chk_inst_pass_15(sym, t, r, pr, d)

    def chk_2bar(sym, t, r, pr, d):
        if t < 1: return False
        b = r["bars"][t]; pb = r["bars"][t - 1]
        if not chk_vol_wick(sym, t, r, pr, d): return False
        # Barra anterior testou a mesma direcao/extremo com volume alto ou delta contra
        _, wpx, _ = wall_pierce_dir(sym, b, r["walls"], 1.0)
        tol = 120.0 if sym == "WIN" else 4.5
        prev_hit = (abs(pb["low"] - wpx) <= tol) if d == 1 else (abs(pb["high"] - wpx) <= tol)
        return prev_hit and (float(pb.get("total_vol") or 0.0) >= pb["_m20_total_vol"] or (d * float(pb.get("delta_bar") or 0.0)) < 0)

    m5_rules = [
        ("W1a. Spring/Upth puro (LEVE+MED+FORTE)",    mk_m5_rule(1.0), 1.0, 1.5),
        ("W1b. Spring/Upth puro (MEDIA+FORTE)",         mk_m5_rule(2.0), 1.0, 1.5),
        ("W2a. W1a + pavio>=45% + Vol>=1.2x (t>=1)",    mk_m5_rule(1.0, chk_vol_wick), 1.0, 1.5),
        ("W2b. W1b + pavio>=45% + Vol>=1.2x (t>=2)",    mk_m5_rule(2.0, chk_vol_wick), 1.0, 1.5),
        ("W3a. W1a + Delta intra-barra contra (t>=1)",  mk_m5_rule(1.0, chk_delta_opp), 1.0, 1.5),
        ("W3b. W1b + Delta intra-barra contra (t>=2)",  mk_m5_rule(2.0, chk_delta_opp), 1.0, 1.5),
        ("W4a. W1a + InstPass>=1.5x med20 (t>=1)",      mk_m5_rule(1.0, chk_inst_pass_15), 1.0, 1.5),
        ("W4b. W1a + InstPass>=2.0x med20 (t>=1)",      mk_m5_rule(1.0, chk_inst_pass_20), 1.0, 1.5),
        ("W4c. W1b + InstPass>=1.5x med20 (t>=2)",      mk_m5_rule(2.0, chk_inst_pass_15), 1.0, 1.5),
        ("W5a. W1a + WyckoffAbs>=1.5x med20 (t>=1)",    mk_m5_rule(1.0, chk_wyk_15), 1.0, 1.5),
        ("W6a. W1a + VarejoPreso<=-1.5x (t>=1)",        mk_m5_rule(1.0, chk_var_15), 1.0, 1.5),
        ("W7a. (DeltaOpp|InstP1.5) + VWAP>=0.5 (t>=1)", mk_m5_rule(1.0, chk_delta_or_pass, req_vwap=True), 1.0, 1.5),
        ("W7b. (DeltaOpp|InstP1.5) + VWAP>=0.5 (t>=2)", mk_m5_rule(2.0, chk_delta_or_pass, req_vwap=True), 1.0, 1.5),
        ("W8a. W7a + Par Wall>=1 oposta (30m)",         mk_m5_rule(1.0, chk_delta_or_pass, req_vwap=True, par_min_tier=1.0), 1.0, 1.5),
        ("W8b. W7a + Par Wall>=2 oposta (30m)",         mk_m5_rule(1.0, chk_delta_or_pass, req_vwap=True, par_min_tier=2.0), 1.0, 1.5),
        ("W8c. W7b + Par Wall>=2 oposta (30m)",         mk_m5_rule(2.0, chk_delta_or_pass, req_vwap=True, par_min_tier=2.0), 1.0, 1.5),
        ("W9. Absorcao 2 barras na Wall (t>=1)",        mk_m5_rule(1.0, chk_2bar), 1.0, 1.5),
        ("W9b. Absorcao 2 barras + VWAP>=0.5 (t>=1)",   mk_m5_rule(1.0, chk_2bar, req_vwap=True), 1.0, 1.5),
        ("W10. CONTROLE Rompimento cheio c/ Vol (t>=1)",lambda s, t, r, pr: wall_breakout_dir(r["bars"][t], r["bars"][t-1], r["walls"], 1.0), 1.0, 1.5),
        ("W7a-SL08. W7a com SL 0.8x ATR / TP 1.5R",     mk_m5_rule(1.0, chk_delta_or_pass, req_vwap=True), 0.8, 1.5),
    ]

    print("\n=== PARTE A — M5 WALLS (LEVE/MEDIA/FORTE) + ABSORCAO RIGIDA: H1 vs H2 vs ANO (224d) ===")
    print(f"{'Regra M5':<44} | {'H1 n  (/d)  WR% PF_L     R$    DD':<33} | {'H2 n  (/d)  WR% PF_L     R$    DD':<33} | {'ANO PF_L     R$   W/D':<21}")
    print("-" * 140)
    for lbl, fn, slm, tpm in m5_rules:
        r1 = sim_m5(h1, fn, slm, tpm)
        r2 = sim_m5(h2, fn, slm, tpm)
        ra = sim_m5(all_sess, fn, slm, tpm)
        star = "*" if (r1["pf_n"] >= 1.15 and r2["pf_n"] >= 1.15) else " "
        print(f"{star}{lbl:<43} | {fmt_blk(r1, len(h1)):<33} | {fmt_blk(r2, len(h2)):<33} | {ra['pf_n']:>4.2f} {ra['net']:>+6.0f} {ra['pf_w']:4.2f}/{ra['pf_d']:4.2f}")

    # --- PARTE B: M1 ---
    m1_all = build_m1_sessions(all_sess)
    m1_h1 = [x for x in m1_all if x["date"] <= "2026-06-18"]
    m1_h2 = [x for x in m1_all if x["date"] >= "2026-06-19"]
    print(f"\n=== PARTE B — M1 WALLS + ABSORCAO / CLIMAX DE VOLUME: H1={len(m1_h1)}d | H2={len(m1_h2)}d ===")

    def m1_base(min_tier=1.0, min_wick=0.45, min_vol=1.5, req_vw=False, req_m5_abs=False, req_par2=False, two_touch=False):
        def fn(sym, i, r, pm5):
            b = r["bars"][i]
            d, wpx, wt = m1_wall_pierce(sym, b, r["walls"], min_tier, min_wick, min_vol)
            if d == 0:
                return 0, 0.0, 0.0
            if req_vw and ((b["vwap_inc"] - b["close"]) * d) < 1.5 * b["atr20"]:
                return 0, 0.0, 0.0
            m5i = b["last_closed_m5"]
            if req_m5_abs:
                if m5i < 0: return 0, 0.0, 0.0
                mb = r["m5_bars"][m5i]
                if (d * float(mb.get("inst_pass_delta") or 0.0)) <= 0 and (d * float(mb.get("delta_bar") or 0.0)) >= 0:
                    return 0, 0.0, 0.0
            if req_par2:
                if m5i < 0: return 0, 0.0, 0.0
                mb = r["m5_bars"][m5i]
                opp_t, _, _, _ = pair_wall_stats(mb["time"], d, pm5, 6)
                if opp_t < 2.0:
                    return 0, 0.0, 0.0
            if two_touch:
                if i < 5: return 0, 0.0, 0.0
                tol_w = 40.0 if sym == "WIN" else 1.5
                prev_hit = any(
                    ((abs(r["bars"][k]["low"] - wpx) <= tol_w) if d == 1 else (abs(r["bars"][k]["high"] - wpx) <= tol_w))
                    for k in range(max(0, i - 5), i)
                )
                if not prev_hit:
                    return 0, 0.0, 0.0
            return d, wpx, wt
        return fn

    m1_rules = [
        ("M1_A. Furo+Pavio45%+Vol1.5x (t>=1, 2ATR/1.5R)", m1_base(1.0, 0.45, 1.5), "ATR2", 1.5),
        ("M1_A2. M1_A com TP 2.0R (t>=1)",                m1_base(1.0, 0.45, 1.5), "ATR2", 2.0),
        ("M1_B. Furo+Pavio45%+Vol1.5x (MEDIA/FORTE t>=2)", m1_base(2.0, 0.45, 1.5), "ATR2", 1.5),
        ("M1_C. Climax Vol>=2.0x + VWAP>=1.5ATR (t>=1)",   m1_base(1.0, 0.45, 2.0, req_vw=True), "ATR2", 1.5),
        ("M1_C2. Climax Vol>=2.0x + VWAP (t>=2)",          m1_base(2.0, 0.45, 2.0, req_vw=True), "ATR2", 1.5),
        ("M1_D1. M1_C + M5 fechado Absorcao (t>=1)",       m1_base(1.0, 0.45, 2.0, req_vw=True, req_m5_abs=True), "ATR2", 1.5),
        ("M1_D2. M1_C + M5 Par Wall>=2 (t>=1)",            m1_base(1.0, 0.45, 2.0, req_vw=True, req_par2=True), "ATR2", 1.5),
        ("M1_E. Duplo toque 5m na Wall + Vol1.5x+VWAP",    m1_base(1.0, 0.45, 1.5, req_vw=True, two_touch=True), "ATR2", 1.5),
        ("M1_F1. M1_A Stop Wall apertado / TP 2.0R (t>=1)",m1_base(1.0, 0.45, 1.5, req_vw=True), "WALL_TIGHT", 2.0),
        ("M1_F2. M1_C Stop Wall apertado / TP 2.5R (t>=1)",m1_base(1.0, 0.45, 2.0, req_vw=True), "WALL_TIGHT", 2.5),
    ]

    print(f"{'Regra M1':<46} | {'H1 n  (/d)  WR% PF_L     R$    DD':<33} | {'H2 n  (/d)  WR% PF_L     R$    DD':<33} | {'TOT PF_L     R$   W/D':<21}")
    print("-" * 142)
    for lbl, fn, slm, tpm in m1_rules:
        r1 = sim_m1(m1_h1, fn, slm, tpm)
        r2 = sim_m1(m1_h2, fn, slm, tpm)
        ra = sim_m1(m1_all, fn, slm, tpm)
        star = "*" if (r1["pf_n"] >= 1.15 and r2["pf_n"] >= 1.15) else " "
        print(f"{star}{lbl:<45} | {fmt_blk(r1, len(m1_h1)):<33} | {fmt_blk(r2, len(m1_h2)):<33} | {ra['pf_n']:>4.2f} {ra['net']:>+6.0f} {ra['pf_w']:4.2f}/{ra['pf_d']:4.2f}")


if __name__ == "__main__":
    main()
