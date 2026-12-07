# -*- coding: utf-8 -*-
"""
Fase 6 — Portão de Paridade Barra-a-Barra (4 Trimestres, JSON Bruto) + Sumário Completo dos Vencedores.
Verifica que o sinal #1 (G_UNION + PAR2_30 + ABS_DELTA + VWAP08) avaliado em prefixo estrito
(0..t) é 100% idêntico ao dataset congelado de dia inteiro (0 repaints, 0 sinais desaparecidos).
"""
import os
import sys
import json
import time
import pickle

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
    to_min,
    pair_wall_stats,
    vwap_dist_ok,
)
from phase5_walls_absorption_m5_m1 import wall_pierce_dir
from phase6_systematic_search import (
    EXITS,
    MIN_ENTRY_MIN,
    MAX_ENTRY_MIN,
    enrich_extra_causal,
    materialize_trades,
    fast_metrics,
)

RAW_DIR = os.path.join(ROOT, "data", "processed", "gex_historical_sessions_v1")
TEST_DATES = ["2026-02-12", "2026-05-12", "2026-08-14", "2026-10-27"]


def eval_bar_signal_winner(sym: str, b: dict, walls: list, pair_rec: dict) -> int:
    """
    Avalia o sinal causal do vencedor #1 na barra fechada b:
      G_UNION (Wall tier>=1.0 OU Divergencia) + PAR2_30 + ABS_DELTA + VWAP08
    Retorna +1, -1 ou 0 (neutro / ambiguo).
    """
    t_min = to_min(b["time"])
    if t_min < MIN_ENTRY_MIN or t_min > MAX_ENTRY_MIN:
        return 0

    w_dir_10, _, _ = wall_pierce_dir(sym, b, walls, min_tier=1.0)
    div_dirs = {dv["div_dir"] for dv in b.get("divs", []) if dv.get("div_dir") in (1, -1)}

    valid = []
    for d in (1, -1):
        trig = (w_dir_10 == d) or (d in div_dirs)
        if not trig:
            continue
        opp30, _, _, _ = pair_wall_stats(b["time"], d, pair_rec, lookback_bars=6)
        if opp30 < 2.0:
            continue
        if (d * float(b.get("delta_bar", 0.0) or 0.0)) >= 0.0:
            continue
        if not vwap_dist_ok(b, d, min_atr=0.8):
            continue
        valid.append(d)

    return valid[0] if len(valid) == 1 else 0


def run_parity_gate(sessions: list, dates: list, wl: set) -> None:
    date_to_idx = {d: i for i, d in enumerate(dates)}
    eng = GexLiveDealerEngine()

    total_checks = 0
    total_mismatches = 0
    total_disappeared = 0
    total_prefix_sigs = 0
    total_full_sigs = 0
    t0 = time.time()

    for dt in TEST_DATES:
        raw_fp = os.path.join(RAW_DIR, f"{dt}.json")
        if not os.path.exists(raw_fp) or dt not in date_to_idx:
            print(f"[SKIP] {dt} ausente")
            continue
        with open(raw_fp, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        sess_full = sessions[date_to_idx[dt]]

        # Alinha índices pelos timestamps brutos em WIN e WDO
        ser_w = raw["WIN"]["m5_cvd_series"]
        ser_d = raw["WDO"]["m5_cvd_series"]
        ts_to_idx_w = {int(b["time"]): idx for idx, b in enumerate(ser_w)}
        ts_to_idx_d = {int(b["time"]): idx for idx, b in enumerate(ser_d)}
        full_ts_w = {int(b["timestamp"]): b for b in sess_full["WIN"]["bars"]}
        full_ts_d = {int(b["timestamp"]): b for b in sess_full["WDO"]["bars"]}

        common_ts = sorted(set(ts_to_idx_w.keys()) & set(ts_to_idx_d.keys()))
        prev_sigs = {"WIN": {}, "WDO": {}}
        day_mism = 0
        day_disp = 0
        day_sigs = 0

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

            # Avalia na última barra fechada do prefixo vs barra correspondente no dataset completo
            bw_pref = rw["bars"][-1]
            bd_pref = rd["bars"][-1]
            sig_w_pref = eval_bar_signal_winner("WIN", bw_pref, rw["walls"], rd)
            sig_d_pref = eval_bar_signal_winner("WDO", bd_pref, rd["walls"], rw)

            bw_full = full_ts_w.get(ts)
            bd_full = full_ts_d.get(ts)
            if bw_full is None or bd_full is None:
                continue

            sig_w_full = eval_bar_signal_winner("WIN", bw_full, sess_full["WIN"]["walls"], sess_full["WDO"])
            sig_d_full = eval_bar_signal_winner("WDO", bd_full, sess_full["WDO"]["walls"], sess_full["WIN"])

            total_checks += 2
            if sig_w_pref != sig_w_full:
                day_mism += 1
                total_mismatches += 1
                print(f"  [MISMATCH] {dt} WIN {bw_pref['time']} pref={sig_w_pref} full={sig_w_full}")
            if sig_d_pref != sig_d_full:
                day_mism += 1
                total_mismatches += 1
                print(f"  [MISMATCH] {dt} WDO {bd_pref['time']} pref={sig_d_pref} full={sig_d_full}")

            if sig_w_pref != 0:
                total_prefix_sigs += 1
                day_sigs += 1
            if sig_d_pref != 0:
                total_prefix_sigs += 1
                day_sigs += 1
            if sig_w_full != 0:
                total_full_sigs += 1
            if sig_d_full != 0:
                total_full_sigs += 1

            # Verifica que sinais registrados em barras anteriores não mudam nem desaparecem depois
            for sym, rec, pair_rec in (("WIN", rw, rd), ("WDO", rd, rw)):
                for b_hist in rec["bars"]:
                    bts = int(b_hist["timestamp"])
                    s_now = eval_bar_signal_winner(sym, b_hist, rec["walls"], pair_rec)
                    if bts in prev_sigs[sym]:
                        if prev_sigs[sym][bts] != s_now:
                            day_disp += 1
                            total_disappeared += 1
                            print(f"  [REPAINT] {dt} {sym} {b_hist['time']} old={prev_sigs[sym][bts]} new={s_now}")
                    else:
                        prev_sigs[sym][bts] = s_now

        print(f"[PARITY {dt}] checks OK | sinais_pref={day_sigs} | mismatches={day_mism} | repaints={day_disp}")

    print(
        f"\n[PARITY TOTAL] checks={total_checks} | prefix_sigs={total_prefix_sigs} | "
        f"full_sigs={total_full_sigs} | mismatches={total_mismatches} | repaints={total_disappeared} | "
        f"tempo={time.time()-t0:.2f}s"
    )


def print_detailed_winner(label: str, scope: str, exit_name: str, exit_cfg: tuple, sessions: list, dates: list, split_idx: int) -> None:
    _, sl_m, tp_mode, tp1, tp2, max_b = exit_cfg
    trades = materialize_trades(
        sessions, dates, "G_UNION", ["PAR2_30", "ABS_DELTA", "VWAP08"],
        sl_m, tp_mode, tp1, tp2, max_b, scope
    )
    day_months = [d[:7] for d in dates]
    all_months = sorted(set(day_months))

    tuples_all = [(t["di"], 0, t["net"], t["gross"], t["r_net"]) for t in trades]
    m_all = fast_metrics(tuples_all, day_months, all_months, split_idx)

    # Separado WIN e WDO dentro do escopo
    tw = [(t["di"], 0, t["net"], t["gross"], t["r_net"]) for t in trades if t["sym"] == "WIN"]
    td = [(t["di"], 0, t["net"], t["gross"], t["r_net"]) for t in trades if t["sym"] == "WDO"]
    mw = fast_metrics(tw, day_months, all_months, split_idx)
    md = fast_metrics(td, day_months, all_months, split_idx)

    # H1 e H2 DD isolados
    t_h1 = [x for x in tuples_all if x[0] < split_idx]
    t_h2 = [x for x in tuples_all if x[0] >= split_idx]
    m_h1 = fast_metrics(t_h1, day_months, all_months, split_idx)
    m_h2 = fast_metrics(t_h2, day_months, all_months, split_idx)

    # Razões de saída
    reasons = {}
    for t in trades:
        reasons[t["reason"]] = reasons.get(t["reason"], 0) + 1
    avg_r = sum(t["r_net"] for t in trades) / len(trades) if trades else 0.0

    print(f"\n--- RESUMO VERIFICADO: {label} ({scope} | {exit_name}) ---")
    print(
        f"ANO (224d): N={m_all['n']} ({m_all['n']/len(dates):.2f}/dia) | WR={m_all['wr']:.1f}% | "
        f"PF_L={m_all['pf']:.2f} | Liq=R$ {m_all['net']:+.0f} | DD=R$ {m_all['dd']:.0f} | "
        f"Ret/DD={m_all['ret_dd']:.2f} | Exp={avg_r:+.3f}R | Saidas={reasons}"
    )
    print(
        f"H1  (112d): N={m_h1['n']} | WR={m_h1['wr']:.1f}% | PF_L={m_h1['pf']:.2f} | "
        f"Liq=R$ {m_h1['net']:+.0f} | DD=R$ {m_h1['dd']:.0f} | Ret/DD={m_h1['ret_dd']:.2f}"
    )
    print(
        f"H2  (112d): N={m_h2['n']} | WR={m_h2['wr']:.1f}% | PF_L={m_h2['pf']:.2f} | "
        f"Liq=R$ {m_h2['net']:+.0f} | DD=R$ {m_h2['dd']:.0f} | Ret/DD={m_h2['ret_dd']:.2f}"
    )
    if scope == "WIN+WDO":
        print(f"  WIN: N={mw['n']} | WR={mw['wr']:.1f}% | PF_L={mw['pf']:.2f} | Liq=R$ {mw['net']:+.0f} | DD=R$ {mw['dd']:.0f} | H1={mw['h1_pf']:.2f} | H2={mw['h2_pf']:.2f}")
        print(f"  WDO: N={md['n']} | WR={md['wr']:.1f}% | PF_L={md['pf']:.2f} | Liq=R$ {md['net']:+.0f} | DD=R$ {md['dd']:.0f} | H1={md['h1_pf']:.2f} | H2={md['h2_pf']:.2f}")


def main() -> None:
    with open(PKL_PATH, "rb") as f:
        data = pickle.load(f)
    sessions = data["sessions"]
    dates = data["dates"]
    split_idx = data["split_idx"]
    wl = set(data["whitelist"])
    enrich_extra_causal(sessions)

    print_detailed_winner("#1 WIN+WDO", "WIN+WDO", EXITS[1][0], EXITS[1], sessions, dates, split_idx)
    print_detailed_winner("#1 SO WIN", "SO_WIN", EXITS[0][0], EXITS[0], sessions, dates, split_idx)
    print("\n=== PORTAO DE PARIDADE BARRA-A-BARRA (4 TRIMESTRES, JSON BRUTO) ===")
    run_parity_gate(sessions, dates, wl)


if __name__ == "__main__":
    main()
