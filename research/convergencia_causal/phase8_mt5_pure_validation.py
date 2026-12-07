# -*- coding: utf-8 -*-
"""
Fase 8 — Validação 100% MT5 Puro (Zero Dependência de Corretoras do Profit).

Remove completamente campos exclusivos de corretoras do Profit (inst_aggr_delta,
inst_pass_delta de corretora, ret_delta_bar de corretora) da reconstrução da onda
de fluxo que alimenta a Divergência M5, usando apenas colunas nativas MT5:
  OHLC + buy_vol + sell_vol + delta_bar + avg_buy_lot + avg_sell_lot.
"""
import os
import sys
import glob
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

RAW_DIR = os.path.join(ROOT, "data", "processed", "gex_historical_sessions_v1")
TEST_DATES = ["2026-02-12", "2026-05-12", "2026-08-14", "2026-10-27"]

MODES = [
    "M0_ORIG_PROFIT_MIX",
    "M1_MT5_WYK_PORTE",
    "M2_MT5_WYK_ONLY",
    "M3_MT5_WYK_PORTE_DELTA",
    "M4_MT5_WYK_PORTE_ESTIP",
    "M5_WALL_ONLY_NO_DIV",
]


def build_mt5_wave(bars: List[dict], sym: str, mode: str) -> List[float]:
    """Reconstrói a onda causal de fluxo por sessão usando apenas colunas nativas MT5."""
    is_win = sym == "WIN"
    tick = TICK[sym]
    def_lot = 3.1 if is_win else 4.0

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
        abs_buy = sv * ((c - l) / rng) * (0.80 + 1.40 * (lw / rng))
        abs_sell = bv * ((h - c) / rng) * (0.80 + 1.40 * (uw / rng))
        phi_wyk = round(abs_buy - abs_sell, 0)

        bl = float(b.get("avg_buy_lot") or def_lot)
        sl_lot = float(b.get("avg_sell_lot") or def_lot)
        phi_porte = round(tv * ((bl - sl_lot) / max(0.5, bl + sl_lot)) * 2.2, 0)

        pas_b = float(np.clip(0.28 + 0.42 * (lw / rng) + (0.12 if c >= o else -0.05), 0.10, 0.78))
        pas_s = float(np.clip(0.28 + 0.42 * (uw / rng) + (0.12 if c <= o else -0.05), 0.10, 0.78))
        est_ip = round((sv * pas_b - bv * pas_s) * 0.24, 0)

        if mode == "M1_MT5_WYK_PORTE":
            bar_force = round(0.65 * phi_wyk + 0.35 * phi_porte, 0)
        elif mode == "M2_MT5_WYK_ONLY":
            bar_force = phi_wyk
        elif mode == "M3_MT5_WYK_PORTE_DELTA":
            bar_force = round(0.45 * phi_wyk + 0.25 * phi_porte + 0.30 * delta, 0)
        elif mode == "M4_MT5_WYK_PORTE_ESTIP":
            phi_mt5_inst = round(0.55 * delta + 1.15 * est_ip, 0)
            bar_force = round(0.45 * phi_wyk + 0.25 * phi_porte + 0.30 * phi_mt5_inst, 0)
        else:
            bar_force = 0.0

        forces.append(bar_force)
        f1 = forces[i - 1] if i >= 1 else bar_force
        f2 = forces[i - 2] if i >= 2 else f1
        imp3 = round(0.45 * bar_force + 0.35 * f1 + 0.20 * f2, 0)

        cum_eff += bar_force
        if i == 0:
            ema_fast = cum_eff
            ema_slow = cum_eff
        else:
            ema_fast = 0.50 * cum_eff + 0.50 * ema_fast
            ema_slow = (2.0 / 11.0) * cum_eff + (1.0 - 2.0 / 11.0) * ema_slow

        detrended = ema_fast - ema_slow
        wave = round(0.55 * detrended + 0.45 * imp3, 0)
        waves.append(wave)

    return waves


def compute_divs_for_rec(bars: List[dict], walls: List[dict], sym: str, mode: str) -> Dict[int, Set[int]]:
    """Retorna {bar_idx: set(div_dirs)} para o modo especificado sem mutar `bars`."""
    if mode == "M0_ORIG_PROFIT_MIX":
        out: Dict[int, Set[int]] = {}
        for i, b in enumerate(bars):
            ds = {int(dv["div_dir"]) for dv in b.get("divs", []) if dv.get("div_dir") in (1, -1)}
            if ds:
                out[i] = ds
        return out

    if mode == "M5_WALL_ONLY_NO_DIV":
        return {}

    waves = build_mt5_wave(bars, sym, mode)
    P = _M.PARAMS[sym]
    tick = P["tick"]
    levels = sorted(w["price"] for w in walls if w["type"] in _M.LEVEL_TYPES)
    bars_m = []
    for i, b in enumerate(bars):
        bars_m.append({
            "time": str(b["time"])[:5],
            "open": float(b.get("open") or 0.0),
            "high": float(b.get("high") or 0.0),
            "low": float(b.get("low") or 0.0),
            "close": float(b.get("close") or 0.0),
            "wave": waves[i],
        })
    atr_m = _M.atr_series(bars_m, tick)
    cands = _M.engine_v32(bars_m, levels, P, "common", atr=atr_m, opt=_M.V32_PROD)
    out = {}
    for c in cands:
        ci = int(c["conf"])
        dr = int(c["dir"])
        if dr in (1, -1):
            out.setdefault(ci, set()).add(dr)
    return out


def precompute_divs_by_mode(sessions: List[dict]) -> dict:
    """Pré-computa mapa de divergências (mode, sym, di) -> {bi: set(dirs)} nos 224 pregões."""
    t0 = time.time()
    div_store = {}
    for mode in MODES:
        div_store[mode] = {"WIN": [], "WDO": []}
        for sess in sessions:
            for sym in ("WIN", "WDO"):
                rec = sess[sym]
                div_store[mode][sym].append(compute_divs_for_rec(rec["bars"], rec["walls"], sym, mode))
    print(f"[DIV_CACHE] {len(MODES)} modos pré-computados em 224d em {time.time() - t0:.2f}s")
    return div_store


def build_signal_candidates(
    sessions: List[dict],
    div_store: dict,
    mode: str,
    pair_lookback: int = 6,
) -> dict:
    """Pré-computa candidatos que passam SIG_CHAMP (G_UNION + PAR2_30 + ABS_DELTA + VWAP08)."""
    out = {"WIN": [], "WDO": []}
    for di, sess in enumerate(sessions):
        for sym in ("WIN", "WDO"):
            pair_sym = "WDO" if sym == "WIN" else "WIN"
            rec = sess[sym]
            pair_rec = sess[pair_sym]
            bars = rec["bars"]
            walls = rec["walls"]
            lvls_all, lvls_w1 = extract_wall_levels(walls, sym)
            div_map = div_store[mode][sym][di]

            cands = []
            for bi in range(len(bars) - 1):
                b = bars[bi]
                t_min = to_min(b["time"])
                if t_min < MIN_ENTRY_MIN or t_min > MAX_ENTRY_MIN:
                    continue

                w_dir_05, w_px_05, w_tier = wall_pierce_dir(sym, b, walls, min_tier=0.5)
                w_dir_10 = w_dir_05 if (w_dir_05 != 0 and w_tier >= 1.0) else 0
                w_px_10 = w_px_05 if w_dir_10 != 0 else 0.0
                div_dirs = div_map.get(bi, set())

                valid = []
                for d in (1, -1):
                    if not ((w_dir_10 == d) or (d in div_dirs)):
                        continue
                    opp30, _, _, _ = pair_wall_stats(b["time"], d, pair_rec, lookback_bars=pair_lookback)
                    if opp30 < 2.0:
                        continue
                    if (d * float(b.get("delta_bar", 0.0) or 0.0)) >= 0.0:
                        continue
                    if not vwap_dist_ok(b, d, min_atr=0.8):
                        continue
                    valid.append(d)

                if len(valid) == 1:
                    d = valid[0]
                    cands.append((
                        bi, d, w_dir_10, w_px_10, w_dir_05, w_px_05,
                        str(b.get("gex_regime_bar", "UNK")),
                        bool(b.get("above_flip", False)),
                    ))
            out[sym].append((lvls_all, lvls_w1, cands))
    return out


def sim_mode_scenario(
    sessions: List[dict],
    dates: List[str],
    cand_map: dict,
    sl_cfg: str,
    tp_cfg: str,
    scope: str,
    sl_buf_override: Optional[float] = None,
    tp_param_override: Optional[float] = None,
) -> List[dict]:
    syms = ("WIN", "WDO") if scope == "WIN+WDO" else ("WIN",)
    trades = []
    for di, sess in enumerate(sessions):
        dt = dates[di]
        for sym in syms:
            bars = sess[sym]["bars"]
            lvls_all, lvls_w1, cands = cand_map[sym][di]
            if not cands:
                continue
            busy_until = -1
            for bi, d, wd10, wpx10, wd05, wpx05, gex_reg, abv in cands:
                if bi <= busy_until:
                    continue
                res = simulate_exit_wall_structural(
                    sym, bars, bi, d, lvls_all, lvls_w1, wd10, wpx10, wd05, wpx05,
                    sl_cfg, tp_cfg, sl_buf_override=sl_buf_override, tp_param_override=tp_param_override,
                )
                if res is None:
                    continue
                exit_k, entry, exit_px, gross, net, r_net, reason, sl_px, tp_px = res
                busy_until = exit_k
                trades.append({
                    "di": di, "bi": bi, "date": dt, "sym": sym,
                    "time": bars[bi]["time"], "exit_time": bars[exit_k]["time"],
                    "dir": d, "entry": entry, "sl_px": sl_px, "tp_px": tp_px,
                    "exit_px": exit_px, "reason": reason,
                    "gross": gross, "net": net, "r_net": r_net,
                    "gex_reg": gex_reg, "above_flip": abv,
                })
    trades.sort(key=lambda x: (x["di"], x["time"], x["sym"]))
    return trades


def discover_mt5_dates() -> Set[str]:
    mt5_set = set()
    for fp in sorted(glob.glob(os.path.join(RAW_DIR, "*.json"))):
        try:
            with open(fp, "r", encoding="utf-8") as fh:
                d = json.load(fh)
            sw = (d.get("WIN") or {}).get("source", "")
            if "HISTÓRICO MT5" in sw and "M1/M5" not in sw:
                mt5_set.add(os.path.basename(fp)[:-5])
        except Exception:
            pass
    return mt5_set


def run_plateau_and_detail(
    best_mode: str,
    sessions: List[dict],
    dates: List[str],
    split_idx: int,
    div_store: dict,
    mt5_dates: Set[str],
) -> None:
    print(f"\n===================================================================================")
    print(f"DETALHAMENTO DO VENCEDOR 100% MT5 PURO: {best_mode} (WIN+WDO | SL 1.0 ATR / TP 1.5R)")
    print("===================================================================================")

    cand_lb6 = build_signal_candidates(sessions, div_store, best_mode, pair_lookback=6)
    trades = sim_mode_scenario(sessions, dates, cand_lb6, "SL_ATR10", "TP_1.5R", "WIN+WDO")
    m = score_trade_list(trades, dates, split_idx, include_wd=True)
    print(
        f"ANO (224d): N={m['n']} ({m['n']/len(dates):.2f}/d) | WR={m['wr']:.1f}% | PF_L={m['pf']:.2f} | "
        f"Liq=R$ {m['net']:+.0f} | DD=R$ {m['dd']:.0f} | Ret/DD={m['ret_dd']:.2f} | "
        f"H1={m['h1_pf']:.2f} | H2={m['h2_pf']:.2f} | WIN={m['pf_w']:.2f} | WDO={m['pf_d']:.2f}"
    )

    # Profit vs MT5 Ticks
    t_mt5 = [t for t in trades if t["date"] in mt5_dates]
    t_prof = [t for t in trades if t["date"] not in mt5_dates]
    for lbl, sub in (
        (f"DIAS MT5_TICKS ({len(mt5_dates)}d)", t_mt5),
        (f"DIAS PROFIT ({len(dates)-len(mt5_dates)}d)", t_prof),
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

    # Platô: SL 0.8/1.0/1.2 x TP 1.2/1.5/1.8 x LB 20m/30m/40m
    print("\n--- Teste de Plato (SL x TP x LB_par) ---")
    cands_by_lb = {
        4: build_signal_candidates(sessions, div_store, best_mode, pair_lookback=4),
        6: cand_lb6,
        8: build_signal_candidates(sessions, div_store, best_mode, pair_lookback=8),
    }
    ok_cnt = 0
    tot = 0
    for sl_m in (0.8, 1.0, 1.2):
        for tp_r in (1.2, 1.5, 1.8):
            for lb in (4, 6, 8):
                tot += 1
                # Simula saída ATR * sl_m e TP = tp_r * sl_dist
                day_months = [d[:7] for d in dates]
                all_m = sorted(set(day_months))
                ts_n = []
                for di, sess in enumerate(sessions):
                    for sym in ("WIN", "WDO"):
                        bars = sess[sym]["bars"]
                        _, _, cands = cands_by_lb[lb][sym][di]
                        busy = -1
                        for bi, d, _, _, _, _, _, _ in cands:
                            if bi <= busy or bi + 1 >= len(bars):
                                continue
                            b = bars[bi]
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
    print(f"Plato 100% MT5 Puro: {ok_cnt}/{tot} vizinhos solidos")


def run_mt5_parity_gate(best_mode: str, sessions: List[dict], dates: List[str], wl: set) -> None:
    print(f"\n===================================================================================")
    print(f"PARIDADE BARRA-A-BARRA (4 TRIMESTRES, JSON BRUTO): {best_mode}")
    print("===================================================================================")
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

        # Mapa completo calculado com best_mode sobre todas as barras do dia
        full_divs_w = compute_divs_for_rec(sess_full["WIN"]["bars"], sess_full["WIN"]["walls"], "WIN", best_mode)
        full_divs_d = compute_divs_for_rec(sess_full["WDO"]["bars"], sess_full["WDO"]["walls"], "WDO", best_mode)
        full_ts_w = {int(b["timestamp"]): i for i, b in enumerate(sess_full["WIN"]["bars"])}
        full_ts_d = {int(b["timestamp"]): i for i, b in enumerate(sess_full["WDO"]["bars"])}

        ser_w = raw["WIN"]["m5_cvd_series"]
        ser_d = raw["WDO"]["m5_cvd_series"]
        ts_to_idx_w = {int(b["time"]): idx for idx, b in enumerate(ser_w)}
        ts_to_idx_d = {int(b["time"]): idx for idx, b in enumerate(ser_d)}
        common_ts = sorted(set(ts_to_idx_w.keys()) & set(ts_to_idx_d.keys()))

        prev_sigs = {"WIN": {}, "WDO": {}}
        day_mism = 0
        day_rep = 0
        day_sigs = 0

        def eval_with_divmap(sym: str, bars_list: list, bi: int, walls_list: list, pair_r: dict, dmap: dict) -> int:
            b = bars_list[bi]
            t_min = to_min(b["time"])
            if t_min < MIN_ENTRY_MIN or t_min > MAX_ENTRY_MIN:
                return 0
            w_dir_10, _, _ = wall_pierce_dir(sym, b, walls_list, min_tier=1.0)
            div_dirs = dmap.get(bi, set())
            valid = []
            for d in (1, -1):
                if not ((w_dir_10 == d) or (d in div_dirs)):
                    continue
                opp30, _, _, _ = pair_wall_stats(b["time"], d, pair_r, lookback_bars=6)
                if opp30 < 2.0:
                    continue
                if (d * float(b.get("delta_bar", 0.0) or 0.0)) >= 0.0:
                    continue
                if not vwap_dist_ok(b, d, min_atr=0.8):
                    continue
                valid.append(d)
            return valid[0] if len(valid) == 1 else 0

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

            pref_divs_w = compute_divs_for_rec(rw["bars"], rw["walls"], "WIN", best_mode)
            pref_divs_d = compute_divs_for_rec(rd["bars"], rd["walls"], "WDO", best_mode)

            sw_p = eval_with_divmap("WIN", rw["bars"], len(rw["bars"]) - 1, rw["walls"], rd, pref_divs_w)
            sd_p = eval_with_divmap("WDO", rd["bars"], len(rd["bars"]) - 1, rd["walls"], rw, pref_divs_d)
            sw_f = eval_with_divmap("WIN", sess_full["WIN"]["bars"], full_ts_w[ts], sess_full["WIN"]["walls"], sess_full["WDO"], full_divs_w)
            sd_f = eval_with_divmap("WDO", sess_full["WDO"]["bars"], full_ts_d[ts], sess_full["WDO"]["walls"], sess_full["WIN"], full_divs_d)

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

            for sym, rec, pair_r, dmap in (("WIN", rw, rd, pref_divs_w), ("WDO", rd, rw, pref_divs_d)):
                for j in range(len(rec["bars"])):
                    bts = int(rec["bars"][j]["timestamp"])
                    s_now = eval_with_divmap(sym, rec["bars"], j, rec["walls"], pair_r, dmap)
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

    div_store = precompute_divs_by_mode(sessions)

    cand_by_mode = {}
    sig_sets = {}
    for mode in MODES:
        cm = build_signal_candidates(sessions, div_store, mode, pair_lookback=6)
        cand_by_mode[mode] = cm
        s_set = set()
        for sym in ("WIN", "WDO"):
            for di, (_, _, cands) in enumerate(cm[sym]):
                for c in cands:
                    s_set.add((sym, di, c[0], c[1]))
        sig_sets[mode] = s_set

    m0_set = sig_sets["M0_ORIG_PROFIT_MIX"]
    scenarios = [
        ("CENARIO 1: WIN+WDO | SL 1.0 ATR / TP 1.5R", "SL_ATR10", "TP_1.5R", "WIN+WDO"),
        ("CENARIO 2: SO WIN  | SL 1.0 ATR / TP 1.2R", "SL_ATR10", "TP_1.2R", "SO_WIN"),
        ("CENARIO 3: WIN+WDO | SL 1.0 ATR / TP Wall/MidWall (-0.15 ATR)", "SL_ATR10", "TP_NEXT_ANY_F15", "WIN+WDO"),
    ]

    mt5_pure_winners = []
    for title, sl_c, tp_c, sc in scenarios:
        print(f"\n===================================================================================")
        print(title)
        print("===================================================================================")
        hdr = f"{'Modo':<24} {'N':>4} {'WR%':>5} {'PF_L':>5} {'Liq(R$)':>8} {'DD(R$)':>7} {'Ret/DD':>6} {'H1_PF':>5} {'H2_PF':>5} {'Q+':>4} {'M+':>5} {'W/D PF':>11} {'OvlpM0':>7} {'Gate':<5}"
        print(hdr)
        print("-" * len(hdr))
        for mode in MODES:
            ts = sim_mode_scenario(sessions, dates, cand_by_mode[mode], sl_c, tp_c, sc)
            m = score_trade_list(ts, dates, split_idx, include_wd=(sc == "WIN+WDO"))
            ok = passes_gate(m, sc)
            wd = f"{m['pf_w']:.2f}/{m['pf_d']:.2f}" if sc == "WIN+WDO" else "-"
            ovlp = 100.0 * len(sig_sets[mode] & m0_set) / max(1, len(m0_set))
            print(
                f"{mode:<24} {m['n']:>4} {m['wr']:>5.1f} {m['pf']:>5.2f} {m['net']:>+8.0f} "
                f"{m['dd']:>7.0f} {m['ret_dd']:>6.2f} {m['h1_pf']:>5.2f} {m['h2_pf']:>5.2f} "
                f"{m['q_pos']:>2}/4 {m['m_pos']:>2}/12 {wd:>11} {ovlp:>6.1f}% {'PASS' if ok else 'FAIL':<5}"
            )
            if title.startswith("CENARIO 1") and mode in ("M1_MT5_WYK_PORTE", "M2_MT5_WYK_ONLY", "M3_MT5_WYK_PORTE_DELTA", "M4_MT5_WYK_PORTE_ESTIP") and ok:
                mt5_pure_winners.append((mode, m))

    if mt5_pure_winners:
        mt5_pure_winners.sort(key=lambda x: (x[1]["ret_dd"], x[1]["pf"]), reverse=True)
        best_mode = mt5_pure_winners[0][0]
        run_plateau_and_detail(best_mode, sessions, dates, split_idx, div_store, mt5_dates)
        run_mt5_parity_gate(best_mode, sessions, dates, wl)
    else:
        print("\n[AVISO] Nenhum modo 100% MT5 puro passou no portao completo do Cenario 1.")


if __name__ == "__main__":
    main()
