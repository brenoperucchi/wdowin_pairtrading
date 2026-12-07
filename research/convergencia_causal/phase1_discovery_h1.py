# -*- coding: utf-8 -*-
"""
Fase 1 — Mapa Amplo de Gatilhos Primários (ESTRITAMENTE no 1o Semestre · H1).

Usa exclusivamente `dataset_224d.pkl` truncado em `sessions[:split_idx]` (112 pregões: 2026-01-02 .. 2026-06-18).
Nunca acessa dados do 2o semestre (OOS).
Protocolo:
  - Sinal no fechamento da barra fechada `t`; entrada realista em `bars[t + 1]["open"]`.
  - Uma posição aberta por ativo de cada vez (sem sobreposição).
  - SL = 1.0 * atr14[t], TP = 1.5 * atr14[t] (desempate pessimista pró-stop no mesmo candle).
  - Custos redondos: WIN = R$ 2,00 (10 pts), WDO = R$ 5,00 (0,5 pt).
"""
from __future__ import annotations

import os
import pickle
import sys
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PKL_PATH = os.path.join(ROOT, "research", "convergencia_causal", "dataset_224d.pkl")

COST_BRL = {"WIN": 2.0, "WDO": 5.0}
MULT_BRL = {"WIN": 0.20, "WDO": 10.0}
TICK = {"WIN": 5.0, "WDO": 0.5}


def round_tick(px: float, sym: str) -> float:
    st = TICK[sym]
    d = 0 if sym == "WIN" else 1
    return round(round(float(px) / st) * st, d)


def to_min(hhmm: str) -> int:
    h, m = str(hhmm)[:5].split(":")
    return int(h) * 60 + int(m)


def pair_wall_stats(
    t_str: str, d: int, p_rec: dict, lookback_bars: int = 3
) -> Tuple[float, float, bool, int]:
    """Retorna (opp_wall_tier, same_wall_tier, opp_wave_turning, p_wdir) estritamente até barra fechada atual."""
    oi = p_rec["t_map"].get(t_str)
    if oi is None:
        return 0.0, 0.0, False, 0
    pb = p_rec["bars"]
    opp_t = 0.0
    same_t = 0.0
    for ok in range(max(0, oi - lookback_bars), oi + 1):
        rt = float(pb[ok].get("res_t") or 0.0)
        st = float(pb[ok].get("sup_t") or 0.0)
        ot = rt if d == 1 else st
        sm = st if d == 1 else rt
        if ot > opp_t:
            opp_t = ot
        if sm > same_t:
            same_t = sm
    opp_wave = False
    if oi >= 1:
        dw = float(pb[oi].get("smart_swing_wave") or 0.0) - float(pb[oi - 1].get("smart_swing_wave") or 0.0)
        opp_wave = (dw * (-d)) > 0
    p_wdir = int(pb[oi].get("window_dir") or 0)
    return opp_t, same_t, opp_wave, p_wdir


def simulate_setup(
    h1_sessions: List[dict],
    signal_fn: Callable[[str, int, dict, dict], int],
    sl_mult: float = 1.0,
    tp_mult: float = 1.5,
) -> dict:
    """
    signal_fn(sym, t, asset_rec, pair_rec) -> +1 (COMPRA), -1 (VENDA), ou 0 (sem sinal) na barra fechada `t`.
    """
    trades = []
    n_days = len(h1_sessions)
    for di, sess in enumerate(h1_sessions):
        for sym in ("WIN", "WDO"):
            rec = sess[sym]
            prec = sess["WDO" if sym == "WIN" else "WIN"]
            bars = rec["bars"]
            n_b = len(bars)
            busy_until = -1
            for t in range(3, n_b - 2):
                if t <= busy_until:
                    continue
                d = signal_fn(sym, t, rec, prec)
                if d not in (1, -1):
                    continue
                entry = round_tick(bars[t + 1]["open"], sym)
                atr = float(bars[t]["atr14"])
                sl_d = max(TICK[sym] * 2, round_tick(sl_mult * atr, sym))
                tp_d = max(TICK[sym] * 2, round_tick(tp_mult * atr, sym))

                pnl_pts = (bars[-1]["close"] - entry) * d
                exit_k = n_b - 1
                outcome = "EOD"
                for k in range(t + 1, n_b):
                    bh, bl = bars[k]["high"], bars[k]["low"]
                    fav = (bh - entry) if d == 1 else (entry - bl)
                    adv = (entry - bl) if d == 1 else (bh - entry)
                    if adv >= sl_d:
                        pnl_pts = -sl_d
                        exit_k = k
                        outcome = "SL"
                        break
                    if fav >= tp_d:
                        pnl_pts = tp_d
                        exit_k = k
                        outcome = "TP"
                        break

                busy_until = exit_k
                gross = pnl_pts * MULT_BRL[sym]
                net = gross - COST_BRL[sym]
                trades.append({
                    "di": di,
                    "date": sess["date"],
                    "sym": sym,
                    "time": bars[t]["time"],
                    "min": to_min(bars[t]["time"]),
                    "dir": d,
                    "gross": gross,
                    "net": net,
                    "r_net": net / max(1e-6, sl_d * MULT_BRL[sym]),
                    "outcome": outcome,
                })

    return summarize_trades(trades, n_days)


def summarize_trades(trades: List[dict], n_days: int) -> dict:
    n = len(trades)
    if n == 0:
        return dict(n=0, n_day=0.0, wr=0.0, pf_g=0.0, pf_n=0.0, net=0.0, exp_r=0.0, dd=0.0, pf_w=0.0, pf_d=0.0, nw=0, nd=0, pos_d=0, act_d=0, trades=trades)

    def pf_calc(sub, key):
        if not sub:
            return 0.0
        gp = sum(x[key] for x in sub if x[key] > 0)
        gl = -sum(x[key] for x in sub if x[key] < 0)
        return gp / gl if gl > 0 else (99.9 if gp > 0 else 0.0)

    wins = sum(1 for x in trades if x["net"] > 0)
    net = sum(x["net"] for x in trades)
    exp_r = float(np.mean([x["r_net"] for x in trades]))
    w_sub = [x for x in trades if x["sym"] == "WIN"]
    d_sub = [x for x in trades if x["sym"] == "WDO"]

    by_day = {}
    for x in trades:
        by_day[x["di"]] = by_day.get(x["di"], 0.0) + x["net"]
    eq = pk = dd = 0.0
    pos_d = 0
    for d_i in range(n_days):
        if d_i in by_day:
            v = by_day[d_i]
            if v > 0:
                pos_d += 1
            eq += v
            if eq > pk:
                pk = eq
            if eq - pk < dd:
                dd = eq - pk

    return dict(
        n=n,
        n_day=n / n_days,
        wr=100.0 * wins / n,
        pf_g=pf_calc(trades, "gross"),
        pf_n=pf_calc(trades, "net"),
        net=net,
        exp_r=exp_r,
        dd=dd,
        pf_w=pf_calc(w_sub, "net"),
        pf_d=pf_calc(d_sub, "net"),
        nw=len(w_sub),
        nd=len(d_sub),
        pos_d=pos_d,
        act_d=len(by_day),
        trades=trades,
    )


def wall_reject_dir(b: dict, min_tier: float = 2.0, min_wick: float = 0.0) -> int:
    sup_t = float(b.get("sup_t") or 0.0)
    res_t = float(b.get("res_t") or 0.0)
    o, h, l, c = b["open"], b["high"], b["low"], b["close"]
    rng = max(h - l, 1e-6)
    lw = (min(o, c) - l) / rng
    uw = (h - max(o, c)) / rng
    bull = sup_t >= min_tier and (c > o or lw >= max(0.35, min_wick)) and lw >= min_wick
    bear = res_t >= min_tier and (c < o or uw >= max(0.35, min_wick)) and uw >= min_wick
    if bull and not bear:
        return 1
    if bear and not bull:
        return -1
    return 0


def vwap_dist_ok(b: dict, d: int, min_atr: float = 0.5) -> bool:
    return ((float(b["vwap_inc"]) - b["close"]) * d) >= min_atr * float(b["atr14"])


def poc_dist_ok(b: dict, d: int, min_atr: float = 0.5) -> bool:
    return ((float(b["poc_inc"]) - b["close"]) * d) >= min_atr * float(b["atr14"])


def main():
    with open(PKL_PATH, "rb") as f:
        data = pickle.load(f)

    split_idx = int(data["split_idx"])
    h1 = data["sessions"][:split_idx]
    print(f"FASE 1 (SOMENTE 1o SEMESTRE / H1): {len(h1)} pregoes ({h1[0]['date']} .. {h1[-1]['date']})")
    print(f"Custos descontados: WIN R$ {COST_BRL['WIN']:.2f}/trade | WDO R$ {COST_BRL['WDO']:.2f}/trade | Entrada: bars[t+1]['open']")

    # --- Definicao das 4 Familias de Gatilhos ---
    setups: List[Tuple[str, Callable[[str, int, dict, dict], int]]] = []

    # FAMILIA A: Rejeicao em Wall (FORTE/MEDIA)
    setups.append(("A1. Rej Wall>=2 (fecha a favor)", lambda sym, t, r, pr: wall_reject_dir(r["bars"][t], 2.0)))
    def a2(sym, t, r, pr):
        b = r["bars"][t]
        d = wall_reject_dir(b, 2.0)
        if d == 0: return 0
        if d * float(b.get("wyckoff_abs_bar") or 0) > 0 or d * float(b.get("inst_pass_delta") or 0) > 0:
            return d
        return 0
    setups.append(("A2. A1 + absorcao (wyckoff/inst_pass)", a2))
    def a3(sym, t, r, pr):
        b = r["bars"][t]
        d = wall_reject_dir(b, 2.0)
        if d == 0: return 0
        if d * float(b.get("ret_delta_bar") or 0) < 0 or d * float(b.get("inst_aggr_delta") or 0) > 0:
            return d
        return 0
    setups.append(("A3. A1 + varejo contra / inst a favor", a3))
    def a4(sym, t, r, pr):
        b = r["bars"][t]
        d = wall_reject_dir(b, 2.0)
        if d == 0: return 0
        return d if (vwap_dist_ok(b, d, 0.5) or poc_dist_ok(b, d, 0.5)) else 0
    setups.append(("A4. A1 + espaco VWAP ou POC (>=0.5ATR)", a4))
    setups.append(("A5. Rej Wall==3 (somente FORTE)", lambda sym, t, r, pr: wall_reject_dir(r["bars"][t], 3.0)))
    def a6_pos(sym, t, r, pr):
        b = r["bars"][t]; d = wall_reject_dir(b, 2.0)
        return d if (d != 0 and b.get("above_flip") is True) else 0
    def a6_neg(sym, t, r, pr):
        b = r["bars"][t]; d = wall_reject_dir(b, 2.0)
        return d if (d != 0 and b.get("above_flip") is False) else 0
    setups.append(("A6a. A1 + Gamma Positivo (>Flip)", a6_pos))
    setups.append(("A6b. A1 + Gamma Negativo (<Flip)", a6_neg))

    # FAMILIA B: Convergencia Cruzada WIN x WDO
    def b1(sym, t, r, pr):
        b = r["bars"][t]
        d = wall_reject_dir(b, 2.0)
        if d == 0: return 0
        opp_t, same_t, _, _ = pair_wall_stats(b["time"], d, pr, 3)
        return d if (opp_t >= 2.0 and same_t < 2.0) else 0
    setups.append(("B1. Espelho Walls>=2 (<=15m) + fecha favor", b1))

    def b2(sym, t, r, pr):
        b = r["bars"][t]
        d = wall_reject_dir(b, 2.0)
        if d == 0: return 0
        opp_t, same_t, _, _ = pair_wall_stats(b["time"], d, pr, 6)
        return d if (opp_t >= 2.0 and same_t < 2.0 and vwap_dist_ok(b, d, 0.4)) else 0
    setups.append(("B2. Espelho Walls>=2 (<=30m) + espaco VWAP", b2))

    def b3(sym, t, r, pr):
        b = r["bars"][t]
        d = wall_reject_dir(b, 2.0)
        if d == 0: return 0
        _, same_t, opp_w, _ = pair_wall_stats(b["time"], d, pr, 3)
        return d if (opp_w and same_t < 2.0) else 0
    setups.append(("B3. Rej Wall>=2 + onda par oposta (s/choq)", b3))

    def b4(sym, t, r, pr):
        b = r["bars"][t]
        if not b.get("is_window_start"): return 0
        wd = int(b.get("window_dir") or 0)
        if wd not in (1, -1): return 0
        oi = pr["t_map"].get(b["time"])
        if oi is None: return 0
        # Par mudou janela para -wd nos ultimos 15m (3 barras) ou ja esta em -wd com start recente
        pb = pr["bars"]
        ok_mirror = any(pb[k].get("is_window_start") and int(pb[k].get("window_dir") or 0) == -wd for k in range(max(0, oi - 3), oi + 1))
        return wd if ok_mirror else 0
    setups.append(("B4. Virada Janela Fluxo espelhada (<=15m)", b4))

    def b5(sym, t, r, pr):
        b = r["bars"][t]
        # Toque Wall >=1 OU perto VWAP + fluxo inst agressivo oposto nos dois ativos
        near_vw = abs(b["close"] - b["vwap_inc"]) <= 0.4 * b["atr14"]
        near_w = (b["sup_t"] >= 1.0) or (b["res_t"] >= 1.0)
        if not (near_vw or near_w): return 0
        ia = float(b.get("inst_aggr_delta") or 0.0)
        ef = float(b.get("effective_force_bar") or 0.0)
        d = 1 if (ia > 0 and ef > 0 and b["close"] > b["open"]) else (-1 if (ia < 0 and ef < 0 and b["close"] < b["open"]) else 0)
        if d == 0: return 0
        oi = pr["t_map"].get(b["time"])
        if oi is None: return 0
        ob = pr["bars"][oi]
        o_ia = float(ob.get("inst_aggr_delta") or 0.0)
        o_ef = float(ob.get("effective_force_bar") or 0.0)
        return d if (o_ia * (-d) > 0 and o_ef * (-d) > 0) else 0
    setups.append(("B5. Delta+Forca opostos em Wall/VWAP", b5))

    # FAMILIA C: Divergencia + Filtro Estrutural
    def c_base(sym, t, r, pr, pred):
        b = r["bars"][t]
        for dv in b.get("divs", []):
            d = dv["div_dir"]
            if pred(sym, t, r, pr, b, dv, d):
                return d
        return 0

    setups.append(("C1. Divergencia causal bruta (baseline)", lambda sym, t, r, pr: c_base(sym, t, r, pr, lambda s, t_, r_, pr_, b, dv, d: True)))
    setups.append(("C2. Div + Par Wall>=2 oposta(30m) + VWAP", lambda sym, t, r, pr: c_base(sym, t, r, pr, lambda s, t_, r_, pr_, b, dv, d: pair_wall_stats(b["time"], d, pr_, 6)[0] >= 2.0 and vwap_dist_ok(b, d, 0.4))))
    setups.append(("C3. Div + 1o sinal perna + espaco VWAP", lambda sym, t, r, pr: c_base(sym, t, r, pr, lambda s, t_, r_, pr_, b, dv, d: (not dv["div_ext"]) and vwap_dist_ok(b, d, 0.4))))
    setups.append(("C4. Div + absorcao(wyk/pass) ou var contra", lambda sym, t, r, pr: c_base(sym, t, r, pr, lambda s, t_, r_, pr_, b, dv, d: d*float(b.get("wyckoff_abs_bar") or 0)>0 or d*float(b.get("inst_pass_delta") or 0)>0 or d*float(b.get("ret_delta_bar") or 0)<0)))
    setups.append(("C5a. Div + Gamma Positivo (>Flip)", lambda sym, t, r, pr: c_base(sym, t, r, pr, lambda s, t_, r_, pr_, b, dv, d: b.get("above_flip") is True and vwap_dist_ok(b, d, 0.4))))
    setups.append(("C5b. Div + Gamma Negativo (<Flip)", lambda sym, t, r, pr: c_base(sym, t, r, pr, lambda s, t_, r_, pr_, b, dv, d: b.get("above_flip") is False and vwap_dist_ok(b, d, 0.4))))
    setups.append(("C6. Div + espaco POC inc (>=0.5ATR)", lambda sym, t, r, pr: c_base(sym, t, r, pr, lambda s, t_, r_, pr_, b, dv, d: poc_dist_ok(b, d, 0.5))))
    setups.append(("C7. Div + fora banda Gauss (NWE)", lambda sym, t, r, pr: c_base(sym, t, r, pr, lambda s, t_, r_, pr_, b, dv, d: (d==1 and float(b.get("nwe_lower") or 0)>0 and b["low"]<=float(b["nwe_lower"])) or (d==-1 and float(b.get("nwe_upper") or 0)>0 and b["high"]>=float(b["nwe_upper"])))))

    # FAMILIA D: Continuacao / Rompimento apos Fluxo
    def d1(sym, t, r, pr):
        b = r["bars"][t]
        if not b.get("is_window_start"): return 0
        wd = int(b.get("window_dir") or 0)
        if wd == 1 and b["next_res_dist_atr"] >= 1.2: return 1
        if wd == -1 and b["next_sup_dist_atr"] >= 1.2: return -1
        return 0
    setups.append(("D1. Virada Janela Fluxo + caminho livre", d1))

    def d2(sym, t, r, pr):
        # Rompimento fechado de Wall>=2 com inst_aggr a favor e varejo contra
        b = r["bars"][t]
        pb = r["bars"][t - 1]
        for w in r["walls"]:
            if w["_tier"] < 2.0: continue
            wp = w["price"]
            if pb["close"] <= wp < b["close"] and float(b.get("inst_aggr_delta") or 0) > 0 and float(b.get("ret_delta_bar") or 0) < 0:
                return 1
            if pb["close"] >= wp > b["close"] and float(b.get("inst_aggr_delta") or 0) < 0 and float(b.get("ret_delta_bar") or 0) > 0:
                return -1
        return 0
    setups.append(("D2. Romp Wall>=2 + inst favor + var contra", d2))

    def d3(sym, t, r, pr):
        b = r["bars"][t]
        wd = int(b.get("window_dir") or 0)
        if wd not in (1, -1): return 0
        tol_v = 0.25 * b["atr14"]
        near_vp = abs(b["low"] - b["vwap_inc"]) <= tol_v or abs(b["low"] - b["poc_inc"]) <= tol_v if wd == 1 else (abs(b["high"] - b["vwap_inc"]) <= tol_v or abs(b["high"] - b["poc_inc"]) <= tol_v)
        if near_vp and wd * (b["close"] - b["open"]) > 0:
            if (wd == 1 and b["close"] > b["vwap_inc"]) or (wd == -1 and b["close"] < b["vwap_inc"]):
                return wd
        return 0
    setups.append(("D3. Pullback VWAP/POC a favor Janela", d3))

    def d4(sym, t, r, pr):
        b = r["bars"][t]
        # Ambos WIN e WDO em Res (ou Sup) -> operar rompimento a favor do inst_aggr_delta + candle
        oi = pr["t_map"].get(b["time"])
        if oi is None: return 0
        ob = pr["bars"][oi]
        ia = float(b.get("inst_aggr_delta") or 0)
        if b["res_t"] >= 2.0 and ob["res_t"] >= 2.0 and ia > 0 and b["close"] > b["open"]:
            return 1
        if b["sup_t"] >= 2.0 and ob["sup_t"] >= 2.0 and ia < 0 and b["close"] < b["open"]:
            return -1
        return 0
    setups.append(("D4. Descolamento (ambos mesmo lado->romp)", d4))

    results = []
    for name, fn in setups:
        res = simulate_setup(h1, fn)
        results.append((name, res))

    # Rank by Net PF (requiring n >= 20 to avoid tiny sample noise at top, show all)
    results_sorted = sorted(results, key=lambda x: (x[1]["n"] >= 35, x[1]["pf_n"], x[1]["net"]), reverse=True)

    print("\n" + "=" * 124)
    print(f"{'Setup (H1 · 112 pregoes · entrada open[t+1])':<43} | {'n':>4} {'/dia':>4} {'WR%':>5} {'PF_B':>5} {'PF_L':>5} {'R$ Liq':>7} {'ExpR':>6} {'DD':>6} | {'PF_W':>5} {'PF_D':>5} {'Dias+':>7}")
    print("-" * 124)
    for name, r in results_sorted:
        star = "*" if (r["n"] >= 40 and r["pf_n"] >= 1.25 and r["pf_w"] >= 1.05 and r["pf_d"] >= 1.05) else " "
        print(
            f"{star}{name:<42} | {r['n']:>4} {r['n_day']:>4.2f} {r['wr']:>5.1f} {r['pf_g']:>5.2f} {r['pf_n']:>5.2f} "
            f"{r['net']:>+7.0f} {r['exp_r']:>+5.2f}R {r['dd']:>6.0f} | {r['pf_w']:>5.2f} {r['pf_d']:>5.2f} {r['pos_d']:>3}/{r['act_d']:<3}"
        )

    # Time-of-day check on top 3 promising candidates strictly inside H1
    top3 = [x for x in results_sorted if x[1]["n"] >= 40][:3]
    print("\n=== PERFIL HORARIO EM H1 DOS 3 MELHORES CANDIDATOS ===")
    win_buckets = [
        ("09:00-09:59", 9*60, 9*60+59),
        ("10:00-11:59", 10*60, 11*60+59),
        ("12:00-13:59", 12*60, 13*60+59),
        ("14:00-15:59", 14*60, 15*60+59),
        ("16:00-18:30", 16*60, 18*60+30),
    ]
    for name, r in top3:
        print(f"\n-- {name} (n={r['n']}, R$ Liq={r['net']:+.0f}) --")
        for sym in ("WIN", "WDO"):
            parts = []
            for bl, a, b in win_buckets:
                sub = [x for x in r["trades"] if x["sym"] == sym and a <= x["min"] <= b]
                if not sub:
                    parts.append(f"{bl}:0")
                else:
                    gp = sum(x["net"] for x in sub if x["net"] > 0); gl = -sum(x["net"] for x in sub if x["net"] < 0)
                    pf = gp / gl if gl > 0 else 99.9
                    parts.append(f"{bl}:n={len(sub)},PF={pf:.2f},R${gp-gl:+.0f}")
            print(f"  {sym}: " + " | ".join(parts))


if __name__ == "__main__":
    main()
