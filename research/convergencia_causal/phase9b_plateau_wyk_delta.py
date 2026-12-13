# -*- coding: utf-8 -*-
"""
Fase 9B — Auditoria Completa de Platô e Estabilidade do Mix Wyckoff/Delta (90/10 a 60/40, sem Porte).

Avalia nos 224 pregões (2026-01-02 .. 2026-12-02):
  - Bloco 1: Platô contínuo 90/10 -> 60/40 (passo 5%) nos 3 cenários + MT5_TICKS (11d) + Gamma POS/NEG.
  - Bloco 2: Platô da curva da onda no 80/20 (27 vizinhos: wick_k x EMA x w_det).
  - Bloco 3: Breakdown mensal/trimestral e platô de gestão do 80/20 (27 vizinhos: SL x TP x LB_par).
  - Bloco 4: Paridade barra-a-barra em JSON bruto nos 4 trimestres para o 80/20.
"""
import os
import sys
import json
import time
import pickle
from collections import defaultdict
from typing import Dict, List, Set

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
from phase8_mt5_pure_validation import discover_mt5_dates
from phase9_mt5_flow_div_optimization import (
    build_custom_mt5_wave,
    compute_divs_custom,
    prepare_base_cache,
    eval_flow_div_config,
    print_row,
    hdr_line,
)

RAW_DIR = os.path.join(ROOT, "data", "processed", "gex_historical_sessions_v1")
TEST_DATES = ["2026-02-12", "2026-05-12", "2026-08-14", "2026-10-27"]
DEFAULT_DIV = (1.2, 0.15, False, "flow", 48)


def slice_pf_stats(trades: list) -> tuple:
    n = len(trades)
    w = sum(1 for x in trades if x["net"] > 0)
    gw = sum(x["net"] for x in trades if x["net"] > 0)
    gl = abs(sum(x["net"] for x in trades if x["net"] < 0))
    pf = (gw / gl) if gl > 0 else (99.0 if gw > 0 else 0.0)
    net = sum(x["net"] for x in trades)
    return n, (100.0 * w / n if n else 0.0), pf, net


def block1_mix_plateau(base: dict, dates: List[str], split_idx: int, mt5_dates: Set[str]):
    print("\n=========================================================================================================")
    print("BLOCO 1 - PLATO CONTINUO WYCKOFF/DELTA (90/10 A 60/40, SEM PORTE) - AMOSTRA COMPLETA (224d)")
    print("=========================================================================================================")

    mix_ratios = [
        (0.90, 0.10),
        (0.85, 0.15),
        (0.80, 0.20),
        (0.75, 0.25),
        (0.70, 0.30),
        (0.65, 0.35),
        (0.60, 0.40),
    ]

    print(hdr_line())
    print("-" * len(hdr_line()))
    all_res = []
    for wy, dl in mix_ratios:
        lbl = f"WYK{int(wy*100)}_DELTA{int(dl*100)}"
        fcfg = (wy, 0.0, dl, 0.0, 1.4, 0.55, 3, 10)
        res = eval_flow_div_config(base, dates, split_idx, fcfg, DEFAULT_DIV)
        print_row(lbl, res)
        all_res.append((lbl, wy, dl, res))

    print("\n--- Tabela 2: So WIN (1.2R) + MT5_TICKS (11d) + Gamma POS/NEG (sobre Cenario 1) ---")
    hdr2 = (
        f"{'Mix':<18} | {'WIN N':>5} {'PF':>4} {'R/DD':>5} {'Gt':<4} | "
        f"{'MT5_N':>5} {'WR%':>5} {'PF':>4} {'Liq':>6} | "
        f"{'POS PF':>6} {'Liq':>6} | {'NEG PF':>6} {'Liq':>6}"
    )
    print(hdr2)
    print("-" * len(hdr2))
    for lbl, wy, dl, res in all_res:
        m12 = res["m12"]
        g12 = "PASS" if res["pass12"] else "FAIL"
        ts = res["trades15"]
        n_m, wr_m, pf_m, net_m = slice_pf_stats([t for t in ts if t["date"] in mt5_dates])
        _, _, pf_p, net_p = slice_pf_stats([t for t in ts if t["gex_reg"] == "POS"])
        _, _, pf_n, net_n = slice_pf_stats([t for t in ts if t["gex_reg"] == "NEG"])
        print(
            f"{lbl:<18} | {m12['n']:>5} {m12['pf']:>4.2f} {m12['ret_dd']:>5.2f} {g12:<4} | "
            f"{n_m:>5} {wr_m:>4.1f}% {pf_m:>4.2f} {net_m:>+6.0f} | "
            f"{pf_p:>6.2f} {net_p:>+6.0f} | {pf_n:>6.2f} {net_n:>+6.0f}"
        )

    pass_c1 = sum(1 for _, _, _, r in all_res if r["pass15"])
    pass_c3 = sum(1 for _, _, _, r in all_res if r["passw"])
    rdds_1 = [r["m15"]["ret_dd"] for _, _, _, r in all_res]
    pfs_1 = [r["m15"]["pf"] for _, _, _, r in all_res]
    rdds_3 = [r["mwall"]["ret_dd"] for _, _, _, r in all_res]
    print(
        f"\n[ESTABILIDADE 90/10..60/40] Cenario 1 PASS={pass_c1}/7 (Ret/DD {min(rdds_1):.2f}..{max(rdds_1):.2f}, "
        f"media={sum(rdds_1)/7:.2f}, PF {min(pfs_1):.2f}..{max(pfs_1):.2f}) | "
        f"Cenario 3 Wall PASS={pass_c3}/7 (Ret/DD {min(rdds_3):.2f}..{max(rdds_3):.2f})"
    )
    return all_res


def block2_wave_plateau_8020(base: dict, dates: List[str], split_idx: int):
    print("\n=========================================================================================================")
    print("BLOCO 2 - PLATO DA CURVA DA ONDA NO 80/20 (27 VIZINHOS: wick_k x EMA x w_det)")
    print("=========================================================================================================")
    print(hdr_line())
    print("-" * len(hdr_line()))

    rows = []
    for wk in (0.8, 1.4, 2.0):
        for ef, es in ((2, 8), (3, 10), (4, 16)):
            for wd in (0.45, 0.55, 0.65):
                fcfg = (0.80, 0.0, 0.20, 0.0, wk, wd, ef, es)
                res = eval_flow_div_config(base, dates, split_idx, fcfg, DEFAULT_DIV)
                lbl = f"80/20 wk={wk} E{ef}/{es} wd={wd}"
                print_row(lbl, res)
                rows.append((lbl, res))

    p1 = sum(1 for _, r in rows if r["pass15"])
    p3 = sum(1 for _, r in rows if r["passw"])
    r1 = [r["m15"]["ret_dd"] for _, r in rows]
    r3 = [r["mwall"]["ret_dd"] for _, r in rows]
    pf1 = [r["m15"]["pf"] for _, r in rows]
    print(
        f"\n[PLATO CURVA ONDA 80/20] Cenario 1 PASS={p1}/27 (Ret/DD {min(r1):.2f}..{max(r1):.2f}, PF {min(pf1):.2f}..{max(pf1):.2f}) | "
        f"Cenario 3 Wall PASS={p3}/27 (Ret/DD {min(r3):.2f}..{max(r3):.2f})"
    )


def block3_detail_and_mgmt_plateau(sessions: List[dict], base: dict, dates: List[str], split_idx: int, res_8020: dict):
    print("\n=========================================================================================================")
    print("BLOCO 3 - BREAKDOWN MENSAL/TRIMESTRAL (1.5R E WALL TP) + PLATO DE GESTAO DO 80/20")
    print("=========================================================================================================")

    all_months = sorted({d[:7] for d in dates})
    by_m15 = defaultdict(list)
    by_mw = defaultdict(list)
    for t in res_8020["trades15"]:
        by_m15[t["date"][:7]].append(t)
    for t in res_8020["trades_wall"]:
        by_mw[t["date"][:7]].append(t)

    print(f"{'Mes':<8} | {'1.5R N':>6} {'WR%':>6} {'PF_L':>6} {'Liq(R$)':>8} | {'Wall N':>6} {'WR%':>6} {'PF_L':>6} {'Liq(R$)':>8}")
    print("-" * 74)
    for mo in all_months:
        n1, w1, pf1, net1 = slice_pf_stats(by_m15[mo])
        n2, w2, pf2, net2 = slice_pf_stats(by_mw[mo])
        print(f"{mo:<8} | {n1:>6} {w1:>5.1f}% {pf1:>6.2f} {net1:>+8.0f} | {n2:>6} {w2:>5.1f}% {pf2:>6.2f} {net2:>+8.0f}")

    print("-" * 74)
    for qi, qm in enumerate((("01", "02", "03"), ("04", "05", "06"), ("07", "08", "09"), ("10", "11", "12")), 1):
        n1, w1, pf1, net1 = slice_pf_stats([t for t in res_8020["trades15"] if t["date"][5:7] in qm])
        n2, w2, pf2, net2 = slice_pf_stats([t for t in res_8020["trades_wall"] if t["date"][5:7] in qm])
        print(f"Q{qi} ({','.join(qm)}) | {n1:>4} {w1:>5.1f}% {pf1:>6.2f} {net1:>+8.0f} | {n2:>4} {w2:>5.1f}% {pf2:>6.2f} {net2:>+8.0f}")

    # Platô de Gestão 27 vizinhos (SL x TP x LB_par)
    print("\n--- Plato de Gestao 80/20 (SL 0.8/1.0/1.2 x TP 1.2/1.5/1.8 x LB 20/30/40m) ---")
    div_cache = {"WIN": [], "WDO": []}
    for di, sess in enumerate(sessions):
        for sym in ("WIN", "WDO"):
            bars = sess[sym]["bars"]
            it = base[sym][di]
            waves = build_custom_mt5_wave(bars, sym, 0.80, 0.0, 0.20, 0.0, 1.4, 0.55, 3, 10)
            div_cache[sym].append(compute_divs_custom(bars, it["levels"], it["atr_m"], sym, waves))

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
                        dmap = div_cache[sym][di]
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
    print(f"Plato Gestao 80/20: {ok_cnt}/{tot} vizinhos solidos")
    return div_cache


def block4_parity_8020(sessions: List[dict], dates: List[str], wl: set, div_cache: dict):
    print("\n=========================================================================================================")
    print("BLOCO 4 - PARIDADE BARRA-A-BARRA (4 TRIMESTRES, JSON BRUTO) - WYK80_DELTA20")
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
        full_divs_w = div_cache["WIN"][di_f]
        full_divs_d = div_cache["WDO"][di_f]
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
            wvs = build_custom_mt5_wave(bars, sym, 0.80, 0.0, 0.20, 0.0, 1.4, 0.55, 3, 10)
            return compute_divs_custom(bars, lvls, atrm, sym, wvs)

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
    all_res = block1_mix_plateau(base, dates, split_idx, mt5_dates)
    block2_wave_plateau_8020(base, dates, split_idx)
    res_8020 = [r for lbl, _, _, r in all_res if lbl == "WYK80_DELTA20"][0]
    div_cache = block3_detail_and_mgmt_plateau(sessions, base, dates, split_idx, res_8020)
    block4_parity_8020(sessions, dates, wl, div_cache)


if __name__ == "__main__":
    main()
