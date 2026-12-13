# -*- coding: utf-8 -*-
"""
Fase 4 — Validação Cega Out-of-Sample (H2 · 2o semestre, 112 pregões) + Teste de Paridade Barra-a-Barra.

Avalia exclusivamente as configurações CONGELADAS da Fase 3 no H2 nunca tocado,
consolida o ano completo (224 pregões, 12 meses, últimos 30 pregões) e verifica
paridade barra-a-barra end-to-end (0 repinturas) a partir dos JSONs brutos.
"""
from __future__ import annotations

import copy
import json
import os
import pickle
import sys
from collections import defaultdict
from typing import Dict, List, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if THIS_DIR not in sys.path:
    sys.path.insert(0, THIS_DIR)

import core.setups_live as sl  # noqa: E402
sl.trades_for = lambda *a, **kw: []

from core.gex_live_dealer_engine import gex_dealer_engine_singleton  # noqa: E402
from phase0_audit_and_build import build_asset_record, make_prefix_payload  # noqa: E402
from phase1_discovery_h1 import (  # noqa: E402
    PKL_PATH,
    pair_wall_stats,
    poc_dist_ok,
    to_min,
    vwap_dist_ok,
    wall_reject_dir,
)
from phase2_confluences_h1 import enrich_h1_rolling_medians, in_op_window  # noqa: E402
from phase3_exits_h1 import make_finalist_signals, make_m3_win, simulate_exit  # noqa: E402


def eval_window_stats(sessions: List[dict], fn, slm: str, tpm: str) -> dict:
    r = simulate_exit(sessions, fn, slm, tpm)
    months = sorted(set(s["date"][:7] for s in sessions))
    by_m = defaultdict(float)
    for tr in r["trades"]:
        by_m[tr["date"][:7]] += tr["net"]
    r["pos_m"] = sum(1 for ym in months if by_m[ym] > 0)
    r["tot_m"] = len(months)
    return r


def run_parity_gate(oos_dates: List[str], fn_map: Dict[str, callable]) -> Tuple[int, int, int]:
    # Pick 3 H2 dates (preferring 2026-08-18, 2026-10-28, 2026-12-02 or nearest)
    targets = ["2026-08-18", "2026-10-28", "2026-12-02"]
    chosen = []
    for t in targets:
        if t in oos_dates:
            chosen.append(t)
        else:
            # pick closest available in oos_dates
            chosen.append(min(oos_dates, key=lambda x: abs(int(x.replace("-", "")) - int(t.replace("-", "")))))
    chosen = list(dict.fromkeys(chosen))

    with open(PKL_PATH, "rb") as f:
        wl_set = set(pickle.load(f)["whitelist"])

    total_checks = 0
    mismatches = 0
    disappeared = 0

    for d in chosen:
        fp = os.path.join(ROOT, "data", "processed", "gex_historical_sessions_v1", f"{d}.json")
        with open(fp, "r", encoding="utf-8") as f:
            raw = json.load(f)
        wp_full = copy.deepcopy(raw["WIN"])
        dp_full = copy.deepcopy(raw["WDO"])
        for k in ("caminho_a", "caminho_b"):
            wp_full.pop(k, None)
            dp_full.pop(k, None)

        w_rec_f = build_asset_record("WIN", copy.deepcopy(wp_full), wl_set)
        d_rec_f = build_asset_record("WDO", copy.deepcopy(dp_full), wl_set)
        full_sess = [{"date": d, "WIN": w_rec_f, "WDO": d_rec_f}]
        enrich_h1_rolling_medians(full_sess)

        full_sigs = {}
        for fname, fn in fn_map.items():
            smap = {}
            for sym, rec, prec in (("WIN", w_rec_f, d_rec_f), ("WDO", d_rec_f, w_rec_f)):
                for i in range(3, len(rec["bars"]) - 2):
                    dir_v = fn(sym, i, rec, prec)
                    if dir_v != 0:
                        smap[(sym, rec["bars"][i]["time"])] = dir_v
            full_sigs[fname] = smap

        w_bars_f = w_rec_f["bars"]
        d_bars_f = d_rec_f["bars"]
        n_min = min(len(w_bars_f), len(d_bars_f))
        seen = {fname: set() for fname in fn_map}

        for t in range(15, n_min - 2, 5):
            cutoff_ts = min(int(w_bars_f[t].get("timestamp") or 0), int(d_bars_f[t].get("timestamp") or 0))
            wp_pref = make_prefix_payload(wp_full, cutoff_ts, t)
            dp_pref = make_prefix_payload(dp_full, cutoff_ts, t)
            if not wp_pref or not dp_pref:
                continue
            w_rec_p = build_asset_record("WIN", wp_pref, wl_set)
            d_rec_p = build_asset_record("WDO", dp_pref, wl_set)
            if not w_rec_p or not d_rec_p:
                continue
            enrich_h1_rolling_medians([{"date": d, "WIN": w_rec_p, "WDO": d_rec_p}])

            # Do not evaluate signals at the very last bar if pair hasn't reached that bar's timestamp yet
            max_common_time = min(w_rec_p["bars"][-1]["time"], d_rec_p["bars"][-1]["time"])

            for fname, fn in fn_map.items():
                cur_keys = set()
                for sym, rec, prec in (("WIN", w_rec_p, d_rec_p), ("WDO", d_rec_p, w_rec_p)):
                    for i in range(3, len(rec["bars"])):
                        bt = rec["bars"][i]["time"]
                        if bt > max_common_time:
                            continue
                        if i >= len(w_bars_f) - 2 or i >= len(d_bars_f) - 2:
                            continue
                        dir_v = fn(sym, i, rec, prec)
                        if dir_v != 0:
                            cur_keys.add((sym, bt))
                        total_checks += 1
                        exp_v = full_sigs[fname].get((sym, bt), 0)
                        if dir_v != exp_v:
                            mismatches += 1
                            print(f"  [REPAINT] {d} {fname} {sym} t={t} bar={bt}: pref={dir_v} full={exp_v}")
                lost = seen[fname] - cur_keys
                if lost:
                    disappeared += len(lost)
                    print(f"  [DISAPPEARED] {d} {fname} t={t}: {lost}")
                seen[fname] |= cur_keys

    return total_checks, mismatches, disappeared


def main():
    with open(PKL_PATH, "rb") as f:
        data = pickle.load(f)

    split_idx = int(data["split_idx"])
    all_sess = data["sessions"]
    enrich_h1_rolling_medians(all_sess)
    h1 = all_sess[:split_idx]
    h2 = all_sess[split_idx:]
    print(f"FASE 4 — VALIDACAO CEGA H2 ({len(h2)} pregoes: {h2[0]['date']} .. {h2[-1]['date']}) vs H1 ({len(h1)} pregoes: {h1[0]['date']} .. {h1[-1]['date']})")

    fin_list = dict(make_finalist_signals())
    p3_fn = fin_list["P3 (Assim Base ~2/d)"]
    p5_fn = fin_list["P5 (Assim Seletivo)"]
    p7_fn = fin_list["P7 (Assim <Flip)"]
    p8_fn = fin_list["P8 (P3 + M3 ~3.1/d)"]

    configs = [
        ("F0. P3 Base (SL 1.0 ATR / TP 1.5R)",       p3_fn, "S2_10", "T2_15R"),
        ("F1. P7 <Flip (SL 1.0 ATR / TP 1.2R)",      p7_fn, "S2_10", "T1_12R"),
        ("F2. P5 ParWall (SL 1.0 / P50 1.2R+BE+2.2)",p5_fn, "S2_10", "T8_P50_12_22"),
        ("F3. P3 Base (SL 1.2 / P50 1.0R+BE+2.0)",   p3_fn, "S3_12", "T7_P50_10_20"),
        ("F4. P3 Base (SL 1.0 / P50 1.2R+BE+2.2)",   p3_fn, "S2_10", "T8_P50_12_22"),
        ("F5. P3 Base (SL 1.2 ATR / TP 2.0R)",       p3_fn, "S3_12", "T3_20R"),
        ("F6. P8 +M3 (SL 1.0 / P50 1.2R+BE+2.2)",    p8_fn, "S2_10", "T8_P50_12_22"),
    ]

    print("\n=== TABELA 1 — FINALISTAS CONGELADOS: H1 (TREINO) vs. H2 (CEGO OOS) vs. ANO (224d) ===")
    print(f"{'Configuracao':<42} | {'H1 n  WR  PF_L   R$   DD':<27} | {'H2(OOS) n  WR  PF_L   R$   DD   M+  W/D':<39} | {'ANO 224d PF_L   R$   DD  M+':<27}")
    print("-" * 145)

    oos_records = []
    for lbl, fn, slm, tpm in configs:
        r1 = eval_window_stats(h1, fn, slm, tpm)
        r2 = eval_window_stats(h2, fn, slm, tpm)
        ra = eval_window_stats(all_sess, fn, slm, tpm)
        oos_records.append((lbl, fn, slm, tpm, r1, r2, ra))
        s1 = f"{r1['n']:>3} {r1['wr']:>4.0f} {r1['pf_n']:>4.2f} {r1['net']:>+5.0f} {r1['dd']:>5.0f}"
        s2 = f"{r2['n']:>3} {r2['wr']:>4.0f} {r2['pf_n']:>4.2f} {r2['net']:>+5.0f} {r2['dd']:>5.0f} {r2['pos_m']:>1}/{r2['tot_m']} {r2['pf_w']:4.2f}/{r2['pf_d']:4.2f}"
        sa = f"{ra['pf_n']:>4.2f} {ra['net']:>+6.0f} {ra['dd']:>5.0f} {ra['pos_m']:>2}/{ra['tot_m']}"
        mark = "*" if (r2["pf_n"] >= 1.50 and r2["pf_w"] > 1.0 and r2["pf_d"] > 1.0) else " "
        print(f"{mark}{lbl:<41} | {s1:<27} | {s2:<39} | {sa:<27}")

    # Standalone legs OOS check
    m3_win = make_m3_win()
    def leg_win_base(sym, t, r, pr):
        if sym != "WIN": return 0
        b = r["bars"][t]; d = wall_reject_dir(b, 2.0)
        if d == 0 or not (10*60 <= to_min(b["time"]) <= 16*60): return 0
        return d if (vwap_dist_ok(b, d, 0.5) or poc_dist_ok(b, d, 0.5)) else 0

    def leg_win_flip(sym, t, r, pr):
        d = leg_win_base(sym, t, r, pr)
        return d if (d != 0 and r["bars"][t].get("above_flip") is False) else 0

    def leg_win_par(sym, t, r, pr):
        d = leg_win_base(sym, t, r, pr)
        return d if (d != 0 and pair_wall_stats(r["bars"][t]["time"], d, pr, 6)[0] >= 2.0) else 0

    def leg_wdo_c2h(sym, t, r, pr):
        if sym != "WDO": return 0
        b = r["bars"][t]
        for dv in (b.get("divs") or []):
            d = int(dv["div_dir"])
            if vwap_dist_ok(b, d, 0.4) and pair_wall_stats(b["time"], d, pr, 6)[0] >= 2.0 and in_op_window("WDO", b["time"]):
                return d
        return 0

    print("\n=== TABELA 2 — RAIO-X POR PERNA ISOLADA: H1 vs H2 CEGO (SL 1.0 ATR / TP 1.5R) ===")
    print(f"{'Perna isolada':<34} | {'H1 n   WR%  PF_L   R$  DD':<27} | {'H2 n   WR%  PF_L   R$  DD':<27} | {'ANO n  PF_L   R$':<18}")
    print("-" * 116)
    for ln, lfn in [
        ("WIN RejWall (10-16h)",           leg_win_base),
        ("WIN RejWall (<Flip, 10-16h)",    leg_win_flip),
        ("WIN RejWall (ParWall>=2, 10-16)",leg_win_par),
        ("WIN M3 Rompimento (>=10h)",      m3_win),
        ("WDO Divergencia C2 (10-14h)",    leg_wdo_c2h),
    ]:
        r1 = eval_window_stats(h1, lfn, "S2_10", "T2_15R")
        r2 = eval_window_stats(h2, lfn, "S2_10", "T2_15R")
        ra = eval_window_stats(all_sess, lfn, "S2_10", "T2_15R")
        print(
            f"{ln:<34} | {r1['n']:>3} {r1['wr']:>5.1f} {r1['pf_n']:>5.2f} {r1['net']:>+5.0f} {r1['dd']:>5.0f} | "
            f"{r2['n']:>3} {r2['wr']:>5.1f} {r2['pf_n']:>5.2f} {r2['net']:>+5.0f} {r2['dd']:>5.0f} | "
            f"{ra['n']:>4} {ra['pf_n']:>5.2f} {ra['net']:>+6.0f}"
        )

    # Top 3 OOS performers sorted by H2 PF_L (requiring H2 n >= 50, else best)
    top3 = sorted(oos_records, key=lambda x: (x[5]["n"] >= 60, x[5]["pf_n"], x[5]["net"]), reverse=True)[:3]
    all_months = sorted(set(s["date"][:7] for s in all_sess))
    print("\n=== TABELA 3 — ESTABILIDADE DOS 12 MESES (H1 TREINO vs H2 CEGO) — TOP 3 NO OOS ===")
    print(f"{'Mes (Fase)':<14} | " + " | ".join(f"{x[0][:25]:<25}" for x in top3))
    print("-" * 100)
    for ym in all_months:
        phase_tag = "H1" if ym <= "2026-06" else "H2*"
        cells = []
        for _, _, _, _, _, _, ra in top3:
            sub = [tr for tr in ra["trades"] if tr["date"][:7] == ym]
            if not sub:
                cells.append(f"{'n=0':<25}")
            else:
                gp = sum(x["net"] for x in sub if x["net"] > 0); gl = -sum(x["net"] for x in sub if x["net"] < 0)
                pf = gp / gl if gl > 0 else 99.9
                wr = 100.0 * sum(1 for x in sub if x["net"] > 0) / len(sub)
                cells.append(f"n={len(sub):>2} {wr:4.0f}% PF={pf:4.2f} {gp-gl:>+5.0f}")
        print(f"{ym} ({phase_tag:<3})   | " + " | ".join(f"{c:<25}" for c in cells))

    # Last 30 sessions daily table for #1 OOS winner
    best_lbl, _, _, _, _, _, best_ra = top3[0]
    last30_dates = [s["date"] for s in all_sess[-30:]]
    by_day_sym = defaultdict(lambda: {"WIN": [], "WDO": []})
    for tr in best_ra["trades"]:
        if tr["date"] in last30_dates:
            by_day_sym[tr["date"]][tr["sym"]].append(tr)

    print(f"\n=== TABELA 4 — ULTIMOS 30 PREGOES DIA A DIA ({best_lbl}) ===")
    print(f"{'Data':<10} | {'WIN (W/N · R$ Liq)':<20} | {'WDO (W/N · R$ Liq)':<20} | {'Dia R$':>7} | Horarios")
    print("-" * 110)
    cum30 = 0.0; pos30 = 0; act30 = 0
    for d in last30_dates:
        wt = by_day_sym[d]["WIN"]
        dt = by_day_sym[d]["WDO"]
        wr_s = f"{sum(1 for x in wt if x['net']>0)}/{len(wt)} · {sum(x['net'] for x in wt):>+5.0f}" if wt else "0/0 ·    +0"
        dr_s = f"{sum(1 for x in dt if x['net']>0)}/{len(dt)} · {sum(x['net'] for x in dt):>+5.0f}" if dt else "0/0 ·    +0"
        tot_d = sum(x["net"] for x in wt + dt)
        cum30 += tot_d
        if wt or dt:
            act30 += 1
            if tot_d > 0: pos30 += 1
        times = ", ".join(f"{x['time']} {x['sym']}({x['net']:+.0f})" for x in sorted(wt + dt, key=lambda z: z["time"])) or "—"
        print(f"{d:<10} | {wr_s:<20} | {dr_s:<20} | {tot_d:>+7.0f} | {times}")
    print(f"Total ultimos 30 pregoes: R$ {cum30:+.0f} | Dias positivos: {pos30}/{act30}")

    # Parity gate
    print("\n=== GATE DE PARIDADE BARRA-A-BARRA END-TO-END (3 PREGOES H2) ===")
    oos_dates = [s["date"] for s in h2]
    checks, mm, disp = run_parity_gate(oos_dates, {"P3": p3_fn, "P5": p5_fn, "P7": p7_fn, "P8": p8_fn})
    print(f"PARITY GATE: checks={checks}, mismatches={mm}, disappeared={disp}")
    assert mm == 0 and disp == 0, f"Repintura detectada: mm={mm}, disp={disp}"
    print("PARITY_GATE_PASSED_ZERO_REPAINTS")


if __name__ == "__main__":
    main()
