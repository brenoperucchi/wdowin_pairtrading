# -*- coding: utf-8 -*-
"""
Fase 2 — Auditoria de Fatores de Microestrutura, Novas Famílias e Combinações Limpas (ESTRITAMENTE no H1).

Usa exclusivamente `dataset_224d.pkl` truncado em `sessions[:split_idx]` (112 pregões: 2026-01-02 .. 2026-06-18).
Nunca acessa dados do 2o semestre (OOS).
"""
from __future__ import annotations

import os
import pickle
import sys
from collections import defaultdict
from typing import Callable, Dict, List, Tuple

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
    simulate_setup,
    summarize_trades,
    to_min,
    vwap_dist_ok,
    wall_reject_dir,
)

ROLL_COLS = (
    "inst_aggr_delta",
    "inst_pass_delta",
    "ret_delta_bar",
    "wyckoff_abs_bar",
    "effective_force_bar",
    "dealer_score_bar",
)


def enrich_h1_rolling_medians(h1_sessions: List[dict]) -> None:
    """Anexa medianas móveis causais [max(0, t-20)..t] de magnitude a cada barra do H1."""
    for sess in h1_sessions:
        for sym in ("WIN", "WDO"):
            bars = sess[sym]["bars"]
            n = len(bars)
            for col in ROLL_COLS:
                vals = [abs(float(b.get(col) or 0.0)) for b in bars]
                med_key = f"_med20_{col}"
                for t in range(n):
                    win_v = vals[max(0, t - 20):t + 1]
                    bars[t][med_key] = float(np.median(win_v)) if win_v else 0.0
            # Precompute pair stats cache for fast evaluation? Wait - simple helper is fast enough!


def in_op_window(sym: str, hhmm: str) -> bool:
    m = to_min(hhmm)
    if sym == "WIN":
        return 10 * 60 <= m <= 16 * 60
    return 10 * 60 <= m <= 14 * 60


def run_factor_audit(
    title: str,
    h1_sessions: List[dict],
    base_fn: Callable[[str, int, dict, dict], int],
    filters: List[Tuple[str, Callable[[str, int, dict, dict, int], bool]]],
) -> None:
    print(f"\n=== SECAO 1 — {title} (H1 · 112 pregoes) ===")
    print(f"{'Filtro':<40} | {'WIN n':>5} {'WR%':>5} {'PF_L':>5} {'R$ W':>7} | {'WDO n':>5} {'WR%':>5} {'PF_L':>5} {'R$ D':>7} | {'Comb PF_L':>9} {'Comb R$':>8}")
    print("-" * 124)

    for flt_name, flt_pred in filters:
        def wrapped(sym, t, r, pr, _pred=flt_pred):
            d = base_fn(sym, t, r, pr)
            if d == 0:
                return 0
            return d if _pred(sym, t, r, pr, d) else 0

        res = simulate_setup(h1_sessions, wrapped)
        w_tr = [x for x in res["trades"] if x["sym"] == "WIN"]
        d_tr = [x for x in res["trades"] if x["sym"] == "WDO"]

        def sub_s(trs):
            if not trs:
                return 0, 0.0, 0.0, 0.0
            nw = sum(1 for x in trs if x["net"] > 0)
            gp = sum(x["net"] for x in trs if x["net"] > 0)
            gl = -sum(x["net"] for x in trs if x["net"] < 0)
            pf = gp / gl if gl > 0 else (99.9 if gp > 0 else 0.0)
            return len(trs), 100.0 * nw / len(trs), pf, gp - gl

        wn, wwr, wpf, wrs = sub_s(w_tr)
        dn, dwr, dpf, drs = sub_s(d_tr)
        print(
            f"{flt_name:<40} | {wn:>5} {wwr:>5.1f} {wpf:>5.2f} {wrs:>+7.0f} | "
            f"{dn:>5} {dwr:>5.1f} {dpf:>5.2f} {drs:>+7.0f} | {res['pf_n']:>9.2f} {res['net']:>+8.0f}"
        )


def main():
    with open(PKL_PATH, "rb") as f:
        data = pickle.load(f)

    split_idx = int(data["split_idx"])
    h1 = data["sessions"][:split_idx]
    enrich_h1_rolling_medians(h1)
    print(f"FASE 2 (SOMENTE H1): {len(h1)} pregoes ({h1[0]['date']} .. {h1[-1]['date']})")

    # --- Base Pools ---
    def pool_div(sym, t, r, pr):
        divs = r["bars"][t].get("divs") or []
        return int(divs[0]["div_dir"]) if divs else 0

    def pool_wall_rej(sym, t, r, pr):
        b = r["bars"][t]
        d = wall_reject_dir(b, 2.0)
        if d == 0:
            return 0
        return d if (vwap_dist_ok(b, d, 0.5) or poc_dist_ok(b, d, 0.5)) else 0

    # --- Fatores de filtro compartilhados ---
    def mk_filters():
        return [
            ("BASE (sem filtro extra)",              lambda s, t, r, pr, d: True),
            ("Par Wall>=2 oposta (<=30m)",           lambda s, t, r, pr, d: pair_wall_stats(r["bars"][t]["time"], d, pr, 6)[0] >= 2.0),
            ("Par Wall>=2 oposta (<=15m)",           lambda s, t, r, pr, d: pair_wall_stats(r["bars"][t]["time"], d, pr, 3)[0] >= 2.0),
            ("Sem choque mesmo lado (same_t < 2)",   lambda s, t, r, pr, d: pair_wall_stats(r["bars"][t]["time"], d, pr, 6)[1] < 2.0),
            ("Par Wall>=2 oposta & same_t < 2",      lambda s, t, r, pr, d: (lambda st: st[0] >= 2.0 and st[1] < 2.0)(pair_wall_stats(r["bars"][t]["time"], d, pr, 6))),
            ("Espaco VWAP >= 0.4 ATR",               lambda s, t, r, pr, d: vwap_dist_ok(r["bars"][t], d, 0.4)),
            ("Espaco VWAP >= 0.8 ATR",               lambda s, t, r, pr, d: vwap_dist_ok(r["bars"][t], d, 0.8)),
            ("Espaco VWAP >= 1.2 ATR",               lambda s, t, r, pr, d: vwap_dist_ok(r["bars"][t], d, 1.2)),
            ("Gamma Negativo (< Flip)",              lambda s, t, r, pr, d: r["bars"][t].get("above_flip") is False),
            ("Gamma Positivo (> Flip)",              lambda s, t, r, pr, d: r["bars"][t].get("above_flip") is True),
            ("Inst Aggr forte a favor (>1.5*med20)", lambda s, t, r, pr, d: d * float(r["bars"][t].get("inst_aggr_delta") or 0.0) > 1.5 * r["bars"][t]["_med20_inst_aggr_delta"]),
            ("Absorcao forte (pass ou wyk >1.5*med)",lambda s, t, r, pr, d: (d * float(r["bars"][t].get("inst_pass_delta") or 0.0) > 1.5 * r["bars"][t]["_med20_inst_pass_delta"]) or (d * float(r["bars"][t].get("wyckoff_abs_bar") or 0.0) > 1.5 * r["bars"][t]["_med20_wyckoff_abs_bar"])),
            ("Varejo preso contra (<-1.2*med20)",    lambda s, t, r, pr, d: d * float(r["bars"][t].get("ret_delta_bar") or 0.0) < -1.2 * r["bars"][t]["_med20_ret_delta_bar"]),
            ("Dealer pressure a favor (> +20)",      lambda s, t, r, pr, d: d * float(r["bars"][t].get("dealer_score_bar") or 0.0) > 20.0),
            ("Dealer pressure contra (< -20)",       lambda s, t, r, pr, d: d * float(r["bars"][t].get("dealer_score_bar") or 0.0) < -20.0),
            ("HFT churn baixo (< 35%)",              lambda s, t, r, pr, d: float(r["bars"][t].get("hft_churn_pct") or 0.0) < 35.0),
            ("HFT churn alto (> 45%)",               lambda s, t, r, pr, d: float(r["bars"][t].get("hft_churn_pct") or 0.0) > 45.0),
            ("RLP share baixo (< 25%)",              lambda s, t, r, pr, d: float(r["bars"][t].get("rlp_share_pct") or 0.0) < 25.0),
            ("RLP share alto (> 35%)",               lambda s, t, r, pr, d: float(r["bars"][t].get("rlp_share_pct") or 0.0) > 35.0),
            ("Janela Fluxo a favor (wdir == d)",     lambda s, t, r, pr, d: int(r["bars"][t].get("window_dir") or 0) == d),
            ("Janela Fluxo contra (wdir == -d)",     lambda s, t, r, pr, d: int(r["bars"][t].get("window_dir") or 0) == -d),
            ("Horario (WIN 10-16h / WDO 10-14h)",    lambda s, t, r, pr, d: in_op_window(s, r["bars"][t]["time"])),
        ]

    run_factor_audit("POOL 1: DIVERGENCIA CAUSAL", h1, pool_div, mk_filters())
    run_factor_audit("POOL 2: REJEICAO WALL>=2 + ESPACO VWAP/POC", h1, pool_wall_rej, mk_filters())

    # --- SECAO 2: 3 Novas Familias Puras de Microestrutura / Convergencia ---
    def m1a(sym, t, r, pr):
        b = r["bars"][t]
        atr = float(b["atr14"])
        nu = float(b.get("nwe_upper") or 0.0)
        nl = float(b.get("nwe_lower") or 0.0)
        vw = float(b["vwap_inc"])
        # Esticado >= 1.0 ATR da VWAP ou fora NWE + candle fecha revertendo
        bull_ext = (vw - b["low"] >= 1.0 * atr) or (nl > 0 and b["low"] <= nl)
        bear_ext = (b["high"] - vw >= 1.0 * atr) or (nu > 0 and b["high"] >= nu)
        d = 0
        if bull_ext and b["close"] > b["open"]:
            d = 1
        elif bear_ext and b["close"] < b["open"]:
            d = -1
        if d == 0:
            return 0
        abs_ok = (d * float(b.get("inst_pass_delta") or 0.0) > b["_med20_inst_pass_delta"]) or (d * float(b.get("ret_delta_bar") or 0.0) < -b["_med20_ret_delta_bar"])
        return d if abs_ok else 0

    def m1b(sym, t, r, pr):
        d = m1a(sym, t, r, pr)
        if d == 0:
            return 0
        opp_t, same_t, _, _ = pair_wall_stats(r["bars"][t]["time"], d, pr, 6)
        return d if (opp_t >= 2.0 and same_t < 2.0) else 0

    def m2(sym, t, r, pr):
        b = r["bars"][t]
        wd = int(b.get("window_dir") or 0)
        if wd not in (1, -1):
            return 0
        if wd * float(b.get("inst_aggr_delta") or 0.0) <= 1.5 * b["_med20_inst_aggr_delta"]:
            return 0
        if wd * float(b.get("dealer_score_bar") or 0.0) <= 15.0:
            return 0
        dist_w = b["next_res_dist_atr"] if wd == 1 else b["next_sup_dist_atr"]
        if dist_w < 1.2:
            return 0
        oi = pr["t_map"].get(b["time"])
        if oi is None:
            return 0
        o_ia = float(pr["bars"][oi].get("inst_aggr_delta") or 0.0)
        return wd if (o_ia * (-wd) > 0) else 0

    def m3(sym, t, r, pr):
        if t < 1:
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
        # Par rompendo no sentido oposto OU inst_aggr oposto
        p_break = (ob["close"] < pob["day_low_inc"]) if d == 1 else (ob["close"] > pob["day_high_inc"])
        o_ia = float(ob.get("inst_aggr_delta") or 0.0)
        return d if (p_break or (o_ia * (-d) > ob["_med20_inst_aggr_delta"])) else 0

    print("\n=== SECAO 2 — NOVAS FAMILIAS PURAS DE MICROESTRUTURA (INDEPENDENTES DE DIV, H1) ===")
    print(f"{'Familia':<45} | {'n':>4} {'/dia':>4} {'WR%':>5} {'PF_B':>5} {'PF_L':>5} {'R$ Liq':>7} {'DD':>6} | {'PF_W':>5} {'PF_D':>5} {'Dias+':>7}")
    print("-" * 116)
    for name, fn in [
        ("M1a. Exaustao (>=1ATR VWAP/NWE)+Absorcao/Var", m1a),
        ("M1b. M1a + Par Wall>=2 oposta (<=30m)",       m1b),
        ("M2. Alinh. Triplo (Jan+Inst+Dealer+Liv+Par)",  m2),
        ("M3. Romp. Extremo (>=10h)+Inst+Par oposto",    m3),
    ]:
        res = simulate_setup(h1, fn)
        print(
            f"{name:<45} | {res['n']:>4} {res['n_day']:>4.2f} {res['wr']:>5.1f} {res['pf_g']:>5.2f} {res['pf_n']:>5.2f} "
            f"{res['net']:>+7.0f} {res['dd']:>6.0f} | {res['pf_w']:>5.2f} {res['pf_d']:>5.2f} {res['pos_d']:>3}/{res['act_d']:<3}"
        )

    # --- SECAO 3: Combinacoes Limpas (sem veto same_t<2) e Estabilidade Mensal em H1 ---
    def make_comb(
        use_c2_win=True,
        use_c2_wdo=True,
        c2_op_win=False,
        use_a4_win=False,
        a4_vwap_min=0.5,
        a4_par_opp=False,
        a4_gamma_neg=False,
        use_m3_win=False,
    ):
        def fn(sym, t, r, pr):
            b = r["bars"][t]
            # 1) Divergencia C2 (Par Wall>=2 oposta <=30m + VWAP >= 0.4 ATR)
            if (sym == "WIN" and use_c2_win) or (sym == "WDO" and use_c2_wdo):
                divs = b.get("divs") or []
                for dv in divs:
                    d = int(dv["div_dir"])
                    if not vwap_dist_ok(b, d, 0.4):
                        continue
                    opp_t, _, _, _ = pair_wall_stats(b["time"], d, pr, 6)
                    if opp_t < 2.0:
                        continue
                    if c2_op_win and not in_op_window(sym, b["time"]):
                        continue
                    return d

            # 2) Rejeicao Wall>=2 no WIN (A4 assimetrica)
            if use_a4_win and sym == "WIN":
                d = wall_reject_dir(b, 2.0)
                if d != 0 and (10 * 60 <= to_min(b["time"]) <= 16 * 60):
                    space_ok = vwap_dist_ok(b, d, a4_vwap_min) if a4_vwap_min > 0.5 else (vwap_dist_ok(b, d, 0.5) or poc_dist_ok(b, d, 0.5))
                    if space_ok:
                        ok = True
                        if a4_par_opp:
                            opp_t, _, _, _ = pair_wall_stats(b["time"], d, pr, 6)
                            if opp_t < 2.0:
                                ok = False
                        if ok and a4_gamma_neg and b.get("above_flip") is not False:
                            ok = False
                        if ok:
                            return d

            # 3) Rompimento M3 no WIN
            if use_m3_win and sym == "WIN":
                dm = m3(sym, t, r, pr)
                if dm != 0:
                    return dm
            return 0
        return fn

    combos = [
        ("P1. C2 puro (WIN+WDO · Div+ParWall30m+VWAP)",   make_comb(use_c2_win=True, use_c2_wdo=True, c2_op_win=False)),
        ("P2. C2 + Horario (WIN 10-16h / WDO 10-14h)",    make_comb(use_c2_win=True, use_c2_wdo=True, c2_op_win=True)),
        ("P3. Assim Base: WIN RejWall(10-16) + WDO C2h",  make_comb(use_c2_win=False, use_c2_wdo=True, c2_op_win=True, use_a4_win=True)),
        ("P4. Assim VW08: WIN Rej(VW>=0.8) + WDO C2h",    make_comb(use_c2_win=False, use_c2_wdo=True, c2_op_win=True, use_a4_win=True, a4_vwap_min=0.8)),
        ("P5. Assim Par: WIN Rej(ParWall>=2) + WDO C2h",  make_comb(use_c2_win=False, use_c2_wdo=True, c2_op_win=True, use_a4_win=True, a4_par_opp=True)),
        ("P6. Assim Dual-WIN: WIN(Rej|C2) + WDO C2h",     make_comb(use_c2_win=True, use_c2_wdo=True, c2_op_win=True, use_a4_win=True)),
        ("P7. Assim Gamma<: WIN Rej(<Flip) + WDO C2h",    make_comb(use_c2_win=False, use_c2_wdo=True, c2_op_win=True, use_a4_win=True, a4_gamma_neg=True)),
        ("P8. Assim + M3: P3 + M3 Romp WIN",              make_comb(use_c2_win=False, use_c2_wdo=True, c2_op_win=True, use_a4_win=True, use_m3_win=True)),
        ("P9. So WIN RejWall (10-16h, VWAP>=0.8)",        make_comb(use_c2_win=False, use_c2_wdo=False, use_a4_win=True, a4_vwap_min=0.8)),
        ("P10. So WDO C2 (10-14h)",                       make_comb(use_c2_win=False, use_c2_wdo=True, c2_op_win=True)),
    ]

    h1_months = sorted(set(s["date"][:7] for s in h1))
    comb_results = []
    print("\n=== SECAO 3 — CANDIDATOS COMBINADOS NO H1 (112 PREGOES) ===")
    print(f"{'Candidato':<45} | {'n':>4} {'/dia':>4} {'WR%':>5} {'PF_B':>5} {'PF_L':>5} {'R$ Liq':>7} {'ExpR':>6} {'DD':>6} | {'PF_W':>5} {'PF_D':>5} {'Mes+':>5}")
    print("-" * 124)
    for name, fn in combos:
        res = simulate_setup(h1, fn)
        by_m = defaultdict(float)
        for tr in res["trades"]:
            by_m[tr["date"][:7]] += tr["net"]
        pos_m = sum(1 for ym in h1_months if by_m[ym] > 0)
        comb_results.append((name, res, by_m, pos_m))
        print(
            f"{name:<45} | {res['n']:>4} {res['n_day']:>4.2f} {res['wr']:>5.1f} {res['pf_g']:>5.2f} {res['pf_n']:>5.2f} "
            f"{res['net']:>+7.0f} {res['exp_r']:>+5.2f}R {res['dd']:>6.0f} | {res['pf_w']:>5.2f} {res['pf_d']:>5.2f} {pos_m:>2}/{len(h1_months)}"
        )

    # Monthly table for top 4 candidates (sorted by Net PF)
    top4 = sorted(comb_results, key=lambda x: (x[1]["n"] >= 60, x[1]["pf_n"], x[1]["net"]), reverse=True)[:4]
    print("\n=== ESTABILIDADE MENSAL H1 (2026-01 .. 2026-06) — TOP 4 CANDIDATOS ===")
    hdr = " | ".join(f"{x[0][:24]:<24}" for x in top4)
    print(f"{'Mes':<7} | {hdr}")
    for ym in h1_months:
        cells = []
        for _, res, _, _ in top4:
            sub = [tr for tr in res["trades"] if tr["date"][:7] == ym]
            if not sub:
                cells.append(f"{'n=0':<24}")
            else:
                gp = sum(x["net"] for x in sub if x["net"] > 0); gl = -sum(x["net"] for x in sub if x["net"] < 0)
                pf = gp / gl if gl > 0 else 99.9
                wr = 100.0 * sum(1 for x in sub if x["net"] > 0) / len(sub)
                cells.append(f"n={len(sub):>2} WR={wr:4.0f}% PF={pf:4.2f} {gp-gl:>+5.0f}")
        print(f"{ym:<7} | " + " | ".join(f"{c:<24}" for c in cells))


if __name__ == "__main__":
    main()
