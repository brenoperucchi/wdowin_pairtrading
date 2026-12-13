# -*- coding: utf-8 -*-
"""
Backtest Causal 2026 (Zero Look-Ahead) — Caminho B:
Overlay Adaptativo de Walls com Peso Real (|GEX|) nas Estratégias Existentes
+ Matriz por Estratégia Individual
+ Sinergia de Portfólio com L3_LIMIT_DEEP_HV_W23 (WIN)

Fontes de trades reais (sem edição em produção):
  - research/div_gate/results/portfolio_div_trades.csv (2.163 trades)
  - research/div_gate/results/oos_trades.csv (24.295 trades)
  - research/gex_dashboard_validation/bt_mt5_limit_hybrid_trades_2026.csv (L3 WIN)
"""
from __future__ import annotations

import datetime
import json
import math
import os
import sys
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.eod_walls_audit import _adaptive_params_for_asset, _evaluate_first_touch_outcome
from core.profit_wall_players_engine import _load_profit_min_index
from research.gex_dashboard_validation.bt_adaptive_weighted_walls_2026 import compute_strike_abs_gex_map
from research.gex_dashboard_validation.validate_3_blocks_2026 import (
    compute_clean_trend_day,
    discover_b3_oi_files,
    estimate_win_factor,
    extract_m1_session,
    load_walls_history,
    parse_b3_csv_fast_lines,
    select_dol_front_month,
    select_ibov_front_month,
)

OUT_DIR = os.path.dirname(os.path.abspath(__file__))
GEX_DATA_DIR = os.path.join(PROJECT_ROOT, "gex", "data")

VARIANTS = (
    "B0_BASELINE",
    "B1_FILTER_ZONES_ONLY",
    "B2_BOOST_TOP_GEX_1.5x",
    "B3_BOOST_ZONES_1.5x",
    "B4_REALLOC_2x_1.5x_0.5x",
    "B5A_HV_HALF_OUTSIDE",
    "B5B_HV_HALF_ALL",
    "B6_COMBO_BOOST_HV",
    "B7_WALL_ALIGN_1.5x_0.5x",
)

PERIODS = (
    ("FULL", "Ano 2026 (Jan–Nov 06)"),
    ("IS_H1", "In-Sample (Jan–Jun)"),
    ("OOS_H2", "Out-of-Sample (Jul–Nov 06)"),
    ("OCT_NOV", "Recente (Out–Nov 06)"),
)


def parse_hhmm_to_mod(t_str: object) -> int:
    s = str(t_str).strip()
    if ":" not in s:
        return -1
    parts = s.split(":")
    try:
        return int(parts[0]) * 60 + int(parts[1])
    except (ValueError, IndexError):
        return -1


def build_causal_daily_meta() -> Tuple[Dict[Tuple[str, str], dict], Dict[str, dict]]:
    """Constrói metadados estritamente causais por (data, ativo) para 2026."""
    df_hist_ref = pd.read_csv(os.path.join(GEX_DATA_DIR, "b3_gex_history_2026.csv"), sep=";")
    win_hist_factors: Dict[str, float] = {}
    for _, row in df_hist_ref.iterrows():
        s_ib, f_wn = float(row["s_ibov"]), float(row["f_win"])
        if s_ib > 0 and f_wn > 0:
            win_hist_factors[str(row["date"])] = f_wn / s_ib

    oi_files = discover_b3_oi_files()
    oi_dates = sorted(oi_files.keys())
    print(f"[1/5] Carregando {len(oi_dates)} arquivos B3 OI...")
    b3_cache = {d: parse_b3_csv_fast_lines(oi_files[d], datetime.date.fromisoformat(d)) for d in oi_dates}

    daily_meta: Dict[Tuple[str, str], dict] = {}
    gex_match_stats: Dict[str, dict] = {}

    print("[2/5] Calculando zonas adaptativas + |GEX| causal (WIN e WDO)...")
    for asset in ("WIN", "WDO"):
        min_idx = _load_profit_min_index(asset)
        walls_by_day = load_walls_history(asset)
        common_days = sorted(
            d for d in min_idx.keys()
            if d.startswith("2026-") and d in walls_by_day and min_idx[d].get("m1") is not None
        )

        prior_ranges: List[float] = []
        prior_range_pcts: List[float] = []
        prior_strong_flags: List[bool] = []
        prior_w23_outcomes: List[str] = []
        prior_w1_outcomes: List[str] = []

        matched_gex = 0
        total_real_walls = 0
        approach_buf = 100.0 if asset == "WIN" else 8.0
        touch_tol = 25.0 if asset == "WIN" else 2.0

        for d_str in common_days:
            m1 = extract_m1_session(min_idx[d_str]["m1"], d_str)
            if m1 is None:
                continue

            walls_day = walls_by_day[d_str]
            real_walls = [w for w in walls_day if w["type"] == "Wall"]
            if not real_walls:
                continue

            open_0900 = float(m1["open"][0])
            median_wall = float(np.median([w["price"] for w in real_walls]))
            if abs(open_0900 - median_wall) / open_0900 > 0.15:
                continue

            # 1. Causal D_oi < D e |GEX| real por Wall
            prior_oi = [od for od in oi_dates if od < d_str]
            d_oi = prior_oi[-1] if prior_oi else None
            if d_oi is not None:
                assert d_oi < d_str

            session_date = datetime.date.fromisoformat(d_str)
            win_factor = 1.0
            dol_carry_map: Dict[str, float] = {}
            front_exp = None
            df_front = pd.DataFrame()

            if d_oi is not None:
                df_ib, df_dl = b3_cache[d_oi]
                if asset == "WIN":
                    win_factor = estimate_win_factor(d_str, walls_day, win_hist_factors, session_date)
                    front_exp, df_front = select_ibov_front_month(df_ib, d_oi)
                else:
                    sel_exps, df_front, dol_carry_map = select_dol_front_month(df_dl, d_oi, session_date)
                    front_exp = sel_exps[0] if sel_exps else None

            strike_gex_map = compute_strike_abs_gex_map(
                asset, df_front, open_0900, session_date, win_factor, dol_carry_map
            )
            dol_primary_carry = dol_carry_map.get(front_exp, 1.0) if front_exp else 1.0

            enriched_walls: List[dict] = []
            for w in real_walls:
                total_real_walls += 1
                px = float(w["price"])
                wd = int(w["width"])
                abs_gex = abs(float(w.get("gex", 0.0)))
                matched = False
                if strike_gex_map:
                    if asset == "WIN":
                        est_k = round((px / win_factor) / 1000.0) * 1000.0
                        if abs(px - est_k * win_factor) <= 150.0 and est_k in strike_gex_map:
                            abs_gex = strike_gex_map[est_k]
                            matched = True
                    else:
                        est_k = round((px / dol_primary_carry) / 10.0) * 10.0
                        if abs(px - est_k * dol_primary_carry) <= 4.0 and est_k in strike_gex_map:
                            abs_gex = strike_gex_map[est_k]
                            matched = True
                if matched or (asset == "WDO" and abs_gex > 0):
                    matched_gex += 1
                enriched_walls.append({"price": px, "width": wd, "abs_gex": abs_gex})

            # 2. Volatilidade 20d e placares causais (< D)
            if len(prior_ranges) >= 5:
                r20_pts = float(np.mean(prior_ranges[-20:]))
                r20_pct = float(np.mean(prior_range_pcts[-20:]))
                strong_cnt = int(sum(prior_strong_flags[-20:]))
            else:
                r20_pts = 2600.0 if asset == "WIN" else 65.0
                r20_pct = 1.60 if asset == "WIN" else 1.15
                strong_cnt = 4

            adaptive = _adaptive_params_for_asset(asset, r20_pts, r20_pct, strong_cnt)
            adapt_thr = adaptive["adaptive_audit_thr_pts"]
            half_w = adaptive["adaptive_half_width_pts"]
            is_hv = bool(adaptive["high_vol_mode"])

            w23_tail = prior_w23_outcomes[-20:]
            w1_tail = prior_w1_outcomes[-20:]
            w23_pct = (sum(1 for x in w23_tail if x == "HOLD") / len(w23_tail) * 100.0) if len(w23_tail) >= 10 else 65.0
            w1_pct = (sum(1 for x in w1_tail if x == "HOLD") / len(w1_tail) * 100.0) if len(w1_tail) >= 10 else 60.0

            reach_lim = 1.2 * r20_pts
            w23_walls = [w for w in enriched_walls if w["width"] >= 2]
            w23_above = any(open_0900 < w["price"] <= open_0900 + reach_lim for w in w23_walls)
            w23_below = any(open_0900 - reach_lim <= w["price"] < open_0900 for w in w23_walls)

            local_top_walls: List[dict] = []
            w1_walls = [w for w in enriched_walls if w["width"] == 1]
            if not w23_above:
                cands_ab = [w for w in w1_walls if open_0900 + 0.15 * half_w < w["price"] <= open_0900 + reach_lim]
                if cands_ab:
                    cands_ab.sort(key=lambda x: (-x["abs_gex"], abs(x["price"] - open_0900)))
                    local_top_walls.append(cands_ab[0])
            if not w23_below:
                cands_bl = [w for w in w1_walls if open_0900 - reach_lim <= w["price"] < open_0900 - 0.15 * half_w]
                if cands_bl:
                    cands_bl.sort(key=lambda x: (-x["abs_gex"], abs(x["price"] - open_0900)))
                    local_top_walls.append(cands_bl[0])

            daily_meta[(d_str, asset)] = {
                "open_0900": open_0900,
                "w23_walls": w23_walls,
                "local_top_walls": local_top_walls,
                "half_w": float(half_w),
                "range_20d_pts": float(r20_pts),
                "high_vol": is_hv,
                "w23_20t_pct": float(w23_pct),
                "w23_20t_n": int(len(w23_tail)),
                "w1_20t_pct": float(w1_pct),
                "w1_20t_n": int(len(w1_tail)),
                "m1_mod": m1["mod"],
                "m1_close": m1["close"],
            }

            # 3. Atualização EOD estritamente APÓS o fechamento de D
            t_info = compute_clean_trend_day(asset, m1)
            prior_ranges.append(float(t_info["day_range"]))
            prior_range_pcts.append(float(t_info["day_range_pct"]))
            prior_strong_flags.append(
                bool(t_info["dir_efficiency"] >= 0.45 and t_info["best_clean_leg_pct"] >= (1.50 if asset == "WIN" else 1.10))
            )

            mod, hi, lo, cl = m1["mod"], m1["high"], m1["low"], m1["close"]
            scan_idx = np.where((mod >= 545) & (mod <= 1020))[0]
            if len(scan_idx) >= 10:
                for w in enriched_walls:
                    lvl, wd = w["price"], w["width"]
                    side, ti = 0, -1
                    for i in scan_idx:
                        if side == 0:
                            if cl[i] >= lvl + approach_buf:
                                side = 1
                            elif cl[i] <= lvl - approach_buf:
                                side = -1
                            continue
                        if (side == 1 and lo[i] <= lvl + touch_tol) or (side == -1 and hi[i] >= lvl - touch_tol):
                            ti = int(i)
                            break
                    if ti < 0:
                        continue
                    out, _ = _evaluate_first_touch_outcome(hi, lo, cl, lvl, side, ti, adapt_thr)
                    if out in ("HOLD", "BREAK"):
                        if wd >= 2:
                            prior_w23_outcomes.append(out)
                        else:
                            prior_w1_outcomes.append(out)

        m_rate = (matched_gex / total_real_walls * 100.0) if total_real_walls else 0.0
        gex_match_stats[asset] = {"matched": matched_gex, "total": total_real_walls, "pct": round(m_rate, 1)}
        print(f"      {asset}: {matched_gex}/{total_real_walls} walls com |GEX| ({m_rate:.1f}%)")

    return daily_meta, gex_match_stats


def enrich_trades(df: pd.DataFrame, daily_meta: Dict[Tuple[str, str], dict]) -> Tuple[pd.DataFrame, dict]:
    """Ordena cronologicamente e anexa classificação causal de zona/alinhamento."""
    df = df.copy()
    df["date"] = df["date"].astype(str)
    df["asset"] = df["asset"].astype(str)
    df["time"] = df["time"].astype(str)
    df["exit_time"] = df["exit_time"].astype(str)
    df["strategy_id"] = df["strategy_id"].astype(str)

    # Ordenação cronológica obrigatória antes de calcular curva/DD
    df = df.sort_values(["date", "exit_time", "time", "strategy_id"], kind="mergesort").reset_index(drop=True)

    zones: List[str] = []
    aligns: List[str] = []
    high_vols: List[bool] = []
    matched_cnt = 0

    for _, r in df.iterrows():
        key = (r["date"], r["asset"])
        meta = daily_meta.get(key)
        if meta is None:
            zones.append("SEM_META")
            aligns.append("SEM_META")
            high_vols.append(False)
            continue

        matched_cnt += 1
        ep = float(r["entry_price"])
        hw = meta["half_w"]
        is_hv = bool(meta["high_vol"])
        high_vols.append(is_hv)

        best_w23 = None
        best_w23_dist = 1e18
        for w in meta["w23_walls"]:
            d = abs(ep - w["price"])
            if d <= hw and d < best_w23_dist:
                best_w23 = w
                best_w23_dist = d

        best_loc = None
        best_loc_dist = 1e18
        if best_w23 is None:
            for w in meta["local_top_walls"]:
                d = abs(ep - w["price"])
                if d <= hw and d < best_loc_dist:
                    best_loc = w
                    best_loc_dist = d

        if best_w23 is not None:
            zone = "ZONA_W2_W3"
            nearest_px = float(best_w23["price"])
        elif best_loc is not None:
            zone = "ZONA_TOP_GEX_LOCAL"
            nearest_px = float(best_loc["price"])
        else:
            zone = "FORA_OU_W1_COMUM"
            nearest_px = 0.0

        zones.append(zone)

        if zone in ("ZONA_W2_W3", "ZONA_TOP_GEX_LOCAL"):
            entry_mod = parse_hhmm_to_mod(r["time"])
            m1_mod = meta["m1_mod"]
            m1_close = meta["m1_close"]

            idx_5 = np.where(m1_mod <= entry_mod - 5)[0] if entry_mod >= 0 else np.array([], dtype=int)
            if len(idx_5) > 0:
                ref_px = float(m1_close[idx_5[-1]])
            else:
                idx_lt = np.where(m1_mod < entry_mod)[0] if entry_mod >= 0 else np.array([], dtype=int)
                if len(idx_lt) > 0:
                    ref_px = float(m1_close[idx_lt[-1]])
                else:
                    ref_px = float(meta["open_0900"])

            dir_up = str(r["direction"]).upper()
            is_buy = ("COMPRA" in dir_up) or ("BUY" in dir_up)
            if ref_px > nearest_px:
                aligns.append("A_FAVOR_DA_WALL" if is_buy else "CONTRA_A_WALL")
            elif ref_px < nearest_px:
                aligns.append("A_FAVOR_DA_WALL" if (not is_buy) else "CONTRA_A_WALL")
            else:
                aligns.append("FORA")
        else:
            aligns.append("FORA")

    df["wall_zone"] = zones
    df["wall_align"] = aligns
    df["high_vol"] = high_vols

    cov = {
        "total": int(len(df)),
        "matched": int(matched_cnt),
        "pct": round((matched_cnt / len(df) * 100.0) if len(df) else 0.0, 2),
    }
    return df, cov


def compute_multiplier(df: pd.DataFrame, variant: str) -> np.ndarray:
    wz = df["wall_zone"].to_numpy()
    wa = df["wall_align"].to_numpy()
    hv = df["high_vol"].to_numpy(dtype=bool)
    n = len(df)
    mult = np.ones(n, dtype=np.float64)

    if variant == "B0_BASELINE":
        return mult
    if variant == "B1_FILTER_ZONES_ONLY":
        in_z = (wz == "ZONA_W2_W3") | (wz == "ZONA_TOP_GEX_LOCAL")
        return np.where(in_z, 1.0, 0.0)
    if variant == "B2_BOOST_TOP_GEX_1.5x":
        return np.where(wz == "ZONA_TOP_GEX_LOCAL", 1.5, 1.0)
    if variant == "B3_BOOST_ZONES_1.5x":
        mult = np.where(wz == "ZONA_W2_W3", 1.25, mult)
        mult = np.where(wz == "ZONA_TOP_GEX_LOCAL", 1.5, mult)
        return mult
    if variant == "B4_REALLOC_2x_1.5x_0.5x":
        mult = np.where(wz == "FORA_OU_W1_COMUM", 0.5, mult)
        mult = np.where(wz == "ZONA_W2_W3", 1.5, mult)
        mult = np.where(wz == "ZONA_TOP_GEX_LOCAL", 2.0, mult)
        return mult
    if variant == "B5A_HV_HALF_OUTSIDE":
        return np.where(hv & (wz == "FORA_OU_W1_COMUM"), 0.5, 1.0)
    if variant == "B5B_HV_HALF_ALL":
        return np.where(hv, 0.5, 1.0)
    if variant == "B6_COMBO_BOOST_HV":
        mult = np.where(hv & (wz == "FORA_OU_W1_COMUM"), 0.5, mult)
        mult = np.where(wz == "ZONA_W2_W3", 1.25, mult)
        mult = np.where(wz == "ZONA_TOP_GEX_LOCAL", 1.5, mult)
        return mult
    if variant == "B7_WALL_ALIGN_1.5x_0.5x":
        mult = np.where(wa == "A_FAVOR_DA_WALL", 1.5, mult)
        mult = np.where(wa == "CONTRA_A_WALL", 0.5, mult)
        return mult

    raise ValueError(f"Variante desconhecida: {variant}")


def max_drawdown(arr: np.ndarray) -> float:
    if len(arr) == 0:
        return 0.0
    eq = np.cumsum(arr)
    eq0 = np.insert(eq, 0, 0.0)
    return float(np.max(np.maximum.accumulate(eq0) - eq0))


def summarize_overlay(
    df_period: pd.DataFrame,
    mult_all: np.ndarray,
    all_dates_in_period: List[str],
    b0_ref: Optional[dict] = None,
) -> dict:
    base_n = len(df_period)
    if base_n == 0 or len(all_dates_in_period) == 0:
        return {
            "trades": 0, "avg_mult": 0.0, "win_rate_pct": 0.0, "pf": 0.0,
            "exp_brl": 0.0, "total_pnl_brl": 0.0, "max_dd_brl": 0.0,
            "max_dd_daily_brl": 0.0, "sharpe_daily": 0.0, "pnl_dd": 0.0,
            "d_sharpe": 0.0, "d_pnl_dd": 0.0,
        }

    mask = mult_all > 0.0
    df_act = df_period.loc[mask]
    m_act = mult_all[mask]
    if len(df_act) == 0:
        res = {
            "trades": 0, "avg_mult": 0.0, "win_rate_pct": 0.0, "pf": 0.0,
            "exp_brl": 0.0, "total_pnl_brl": 0.0, "max_dd_brl": 0.0,
            "max_dd_daily_brl": 0.0, "sharpe_daily": 0.0, "pnl_dd": 0.0,
            "d_sharpe": 0.0, "d_pnl_dd": 0.0,
        }
        if b0_ref:
            res["d_sharpe"] = round(-b0_ref["sharpe_daily"], 2)
            res["d_pnl_dd"] = round(-b0_ref["pnl_dd"], 2)
        return res

    pnl = df_act["brl_1c"].to_numpy(dtype=np.float64) * m_act
    avg_mult = float(np.sum(m_act) / base_n)
    wr = float(np.mean(pnl > 0.0) * 100.0)
    wins = float(np.sum(pnl[pnl > 0.0]))
    losses = float(abs(np.sum(pnl[pnl < 0.0])))
    pf = (wins / losses) if losses > 0 else 99.0
    tot = float(np.sum(pnl))
    exp = float(np.mean(pnl))
    dd_trade = max_drawdown(pnl)

    daily_s = pd.Series(pnl, index=df_act["date"].to_numpy()).groupby(level=0).sum()
    daily_full = daily_s.reindex(all_dates_in_period, fill_value=0.0).to_numpy(dtype=np.float64)
    dd_daily = max_drawdown(daily_full)

    std_d = float(np.std(daily_full, ddof=1)) if len(daily_full) > 1 else 0.0
    sharpe = float((np.mean(daily_full) / std_d) * math.sqrt(252.0)) if std_d > 1e-9 else 0.0
    pnl_dd = (tot / dd_trade) if dd_trade > 0 else 99.0

    res = {
        "trades": int(len(df_act)),
        "avg_mult": round(avg_mult, 2),
        "win_rate_pct": round(wr, 1),
        "pf": round(pf, 2),
        "exp_brl": round(exp, 2),
        "total_pnl_brl": round(tot, 1),
        "max_dd_brl": round(dd_trade, 1),
        "max_dd_daily_brl": round(dd_daily, 1),
        "sharpe_daily": round(sharpe, 2),
        "pnl_dd": round(pnl_dd, 2),
        "d_sharpe": 0.0,
        "d_pnl_dd": 0.0,
    }
    if b0_ref is not None:
        res["d_sharpe"] = round(res["sharpe_daily"] - b0_ref["sharpe_daily"], 2)
        res["d_pnl_dd"] = round(res["pnl_dd"] - b0_ref["pnl_dd"], 2)
    return res


def classify_verdict(res_by_period: Dict[str, dict], b0_by_period: Dict[str, dict]) -> str:
    def _ok(p: str) -> bool:
        r = res_by_period[p]
        b = b0_by_period[p]
        size_ok = (r["avg_mult"] >= 0.60) or (b["total_pnl_brl"] > 0 and r["total_pnl_brl"] >= 0.80 * b["total_pnl_brl"])
        return (r["sharpe_daily"] > b["sharpe_daily"]) and (r["pnl_dd"] > b["pnl_dd"]) and size_ok

    if _ok("IS_H1") and _ok("OOS_H2"):
        return "APROVADO"
    if _ok("FULL"):
        return "PARCIAL"
    return "REPROVADO"


def evaluate_dataset(df: pd.DataFrame) -> dict:
    """Avalia B0..B7 por escopo (WIN, WDO, COMBINED) e período (FULL, IS_H1, OOS_H2, OCT_NOV)."""
    results: Dict[str, dict] = {}
    scopes = (
        ("WIN", df[df["asset"] == "WIN"]),
        ("WDO", df[df["asset"] == "WDO"]),
        ("COMBINED", df),
    )

    for scope_name, sub_scope in scopes:
        period_dates = {}
        period_dfs = {}
        for p_key, _ in PERIODS:
            if p_key == "FULL":
                sp = sub_scope
            elif p_key == "IS_H1":
                sp = sub_scope[sub_scope["date"] <= "2026-06-30"]
            elif p_key == "OOS_H2":
                sp = sub_scope[sub_scope["date"] >= "2026-07-01"]
            else:
                sp = sub_scope[sub_scope["date"] >= "2026-10-01"]
            period_dfs[p_key] = sp
            period_dates[p_key] = sorted(sp["date"].unique().tolist())

        b0_map: Dict[str, dict] = {}
        for p_key, _ in PERIODS:
            sp = period_dfs[p_key]
            m0 = compute_multiplier(sp, "B0_BASELINE")
            b0_map[p_key] = summarize_overlay(sp, m0, period_dates[p_key], None)

        var_map: Dict[str, dict] = {}
        for v_name in VARIANTS:
            res_p = {}
            for p_key, _ in PERIODS:
                sp = period_dfs[p_key]
                mv = compute_multiplier(sp, v_name)
                res_p[p_key] = summarize_overlay(sp, mv, period_dates[p_key], b0_map[p_key])
            verdict = "BASE" if v_name == "B0_BASELINE" else classify_verdict(res_p, b0_map)
            var_map[v_name] = {"verdict": verdict, "periods": res_p}

        results[scope_name] = var_map

    return results


def _simple_stats(sub: pd.DataFrame) -> dict:
    if sub.empty:
        return {"n": 0, "wr_pct": 0.0, "pf": 0.0, "exp_brl": 0.0, "pnl_brl": 0.0}
    pnl = sub["brl_1c"].to_numpy(dtype=np.float64)
    wins = float(np.sum(pnl[pnl > 0.0]))
    losses = float(abs(np.sum(pnl[pnl < 0.0])))
    return {
        "n": int(len(pnl)),
        "wr_pct": round(float(np.mean(pnl > 0.0) * 100.0), 1),
        "pf": round((wins / losses) if losses > 0 else 99.0, 2),
        "exp_brl": round(float(np.mean(pnl)), 2),
        "pnl_brl": round(float(np.sum(pnl)), 1),
    }


def compute_strategy_matrix(df_port: pd.DataFrame) -> Tuple[List[dict], dict]:
    """Matriz por strategy_id (Dentro vs Fora da Zona) + agregado de alinhamento A_FAVOR vs CONTRA."""
    in_zone_mask = df_port["wall_zone"].isin(["ZONA_W2_W3", "ZONA_TOP_GEX_LOCAL"])
    rows: List[dict] = []

    for (asset, sid), grp in df_port.groupby(["asset", "strategy_id"]):
        st_all = _simple_stats(grp)
        st_in = _simple_stats(grp[in_zone_mask.loc[grp.index]])
        st_w23 = _simple_stats(grp[grp["wall_zone"] == "ZONA_W2_W3"])
        st_loc = _simple_stats(grp[grp["wall_zone"] == "ZONA_TOP_GEX_LOCAL"])
        st_out = _simple_stats(grp[grp["wall_zone"] == "FORA_OU_W1_COMUM"])

        d_exp = round(st_in["exp_brl"] - st_out["exp_brl"], 2) if (st_in["n"] > 0 and st_out["n"] > 0) else 0.0
        d_pf = round(st_in["pf"] - st_out["pf"], 2) if (st_in["n"] > 0 and st_out["n"] > 0) else 0.0

        rows.append({
            "asset": asset,
            "strategy_id": sid,
            "all": st_all,
            "in_zone": st_in,
            "w23": st_w23,
            "top_gex": st_loc,
            "out_zone": st_out,
            "delta_exp": d_exp,
            "delta_pf": d_pf,
        })

    rows.sort(key=lambda x: (x["in_zone"]["n"] >= 8, x["delta_exp"]), reverse=True)

    align_agg: Dict[str, dict] = {}
    for asset in ("WIN", "WDO"):
        sa = df_port[df_port["asset"] == asset]
        align_agg[asset] = {
            k: _simple_stats(sa[sa["wall_align"] == k])
            for k in ("A_FAVOR_DA_WALL", "CONTRA_A_WALL", "FORA")
        }

    return rows, align_agg


def _daily_curve_stats(daily_pnl: np.ndarray, dates: List[str]) -> dict:
    tot = float(np.sum(daily_pnl))
    dd = max_drawdown(daily_pnl)
    std_d = float(np.std(daily_pnl, ddof=1)) if len(daily_pnl) > 1 else 0.0
    sharpe = float((np.mean(daily_pnl) / std_d) * math.sqrt(252.0)) if std_d > 1e-9 else 0.0
    pnl_dd = (tot / dd) if dd > 0 else 99.0

    s_m = pd.Series(daily_pnl, index=[d[:7] for d in dates]).groupby(level=0).sum()
    pos_m = int((s_m > 0).sum())
    tot_m = int(len(s_m))
    return {
        "days": int(len(dates)),
        "total_pnl_brl": round(tot, 1),
        "max_dd_daily_brl": round(dd, 1),
        "sharpe_daily": round(sharpe, 2),
        "pnl_dd_daily": round(pnl_dd, 2),
        "pos_months": pos_m,
        "total_months": tot_m,
    }


def compute_portfolio_synergy(
    df_port: pd.DataFrame,
    port_results: dict,
    all_session_dates: List[str],
) -> dict:
    """Combinação Portfólio Oficial (WIN e WIN+WDO) + L3_LIMIT_DEEP_HV_W23 (WIN)."""
    l3_path = os.path.join(OUT_DIR, "bt_mt5_limit_hybrid_trades_2026.csv")
    df_l3_all = pd.read_csv(l3_path)
    df_l3 = df_l3_all[
        (df_l3_all["asset"] == "WIN")
        & (df_l3_all["variant"] == "L3_LIMIT_DEEP_HV_W23")
        & (df_l3_all["date"] <= "2026-11-06")
    ].copy()

    common_dates = sorted(d for d in all_session_dates if d <= "2026-11-06")
    if not common_dates:
        common_dates = sorted(set(df_port["date"]).union(set(df_l3["date"])))

    d_port_win = df_port[df_port["asset"] == "WIN"].groupby("date")["brl_1c"].sum().reindex(common_dates, fill_value=0.0).to_numpy(dtype=np.float64)
    d_port_all = df_port.groupby("date")["brl_1c"].sum().reindex(common_dates, fill_value=0.0).to_numpy(dtype=np.float64)
    d_l3_1c = df_l3.groupby("date")["brl_net"].sum().reindex(common_dates, fill_value=0.0).to_numpy(dtype=np.float64)

    # Seleciona melhor variante não-B0 em COMBINED (priorizando APROVADO, depois maior Sharpe FULL com avg_mult >= 0.60)
    comb_vars = port_results["COMBINED"]
    cands = []
    for vn, vinfo in comb_vars.items():
        if vn == "B0_BASELINE":
            continue
        p_full = vinfo["periods"]["FULL"]
        if p_full["avg_mult"] < 0.60 and p_full["total_pnl_brl"] < 0.80 * comb_vars["B0_BASELINE"]["periods"]["FULL"]["total_pnl_brl"]:
            continue
        rank_tier = 2 if vinfo["verdict"] == "APROVADO" else (1 if vinfo["verdict"] == "PARCIAL" else 0)
        cands.append((rank_tier, p_full["sharpe_daily"], p_full["pnl_dd"], vn))
    cands.sort(reverse=True)
    best_var_name = cands[0][3] if cands else "B2_BOOST_TOP_GEX_1.5x"

    mult_best = compute_multiplier(df_port, best_var_name)
    s_best = pd.Series(df_port["brl_1c"].to_numpy(dtype=np.float64) * mult_best, index=df_port["date"].to_numpy()).groupby(level=0).sum()
    d_port_best = s_best.reindex(common_dates, fill_value=0.0).to_numpy(dtype=np.float64)

    corr_win = float(np.corrcoef(d_port_win, d_l3_1c)[0, 1]) if np.std(d_port_win) > 0 and np.std(d_l3_1c) > 0 else 0.0
    corr_all = float(np.corrcoef(d_port_all, d_l3_1c)[0, 1]) if np.std(d_port_all) > 0 and np.std(d_l3_1c) > 0 else 0.0

    worst10_win_idx = np.argsort(d_port_win)[:10]
    worst10_all_idx = np.argsort(d_port_all)[:10]
    l3_on_worst10_win = float(np.sum(d_l3_1c[worst10_win_idx]))
    l3_on_worst10_all = float(np.sum(d_l3_1c[worst10_all_idx]))

    combos = [
        ("Portfolio WIN (B0)", _daily_curve_stats(d_port_win, common_dates)),
        ("L3 WIN (1c)", _daily_curve_stats(d_l3_1c, common_dates)),
        ("L3 WIN (2c)", _daily_curve_stats(2.0 * d_l3_1c, common_dates)),
        ("Portfolio WIN (B0) + L3 WIN (1c)", _daily_curve_stats(d_port_win + d_l3_1c, common_dates)),
        ("Portfolio WIN+WDO (B0)", _daily_curve_stats(d_port_all, common_dates)),
        ("Portfolio WIN+WDO (B0) + L3 WIN (1c)", _daily_curve_stats(d_port_all + d_l3_1c, common_dates)),
        (f"{best_var_name} (WIN+WDO)", _daily_curve_stats(d_port_best, common_dates)),
        (f"{best_var_name} (WIN+WDO) + L3 WIN (1c)", _daily_curve_stats(d_port_best + d_l3_1c, common_dates)),
    ]

    return {
        "l3_trades_common": int(len(df_l3)),
        "l3_pnl_common": round(float(df_l3["brl_net"].sum()), 1),
        "best_overlay_variant": best_var_name,
        "best_overlay_verdict": comb_vars[best_var_name]["verdict"],
        "corr_daily_l3_vs_port_win": round(corr_win, 3),
        "corr_daily_l3_vs_port_all": round(corr_all, 3),
        "l3_pnl_on_worst10_win_days": round(l3_on_worst10_win, 1),
        "port_worst10_win_sum": round(float(np.sum(d_port_win[worst10_win_idx])), 1),
        "l3_pnl_on_worst10_all_days": round(l3_on_worst10_all, 1),
        "port_worst10_all_sum": round(float(np.sum(d_port_all[worst10_all_idx])), 1),
        "combinations": combos,
    }


def render_report(
    gex_stats: dict,
    cov_port: dict,
    cov_oos: dict,
    res_port: dict,
    res_oos: dict,
    strat_rows: List[dict],
    align_agg: dict,
    synergy: dict,
) -> str:
    md: List[str] = []
    md.append("# Backtest Causal 2026 — Caminho B (Overlay Adaptativo nas Estratégias Existentes)\n")
    md.append(f"Gerado em: `{datetime.datetime.now().isoformat(timespec='seconds')}`")
    md.append(
        f"Match `|GEX|` causal: WIN `{gex_stats['WIN']['matched']}/{gex_stats['WIN']['total']} ({gex_stats['WIN']['pct']}%)` · "
        f"WDO `{gex_stats['WDO']['matched']}/{gex_stats['WDO']['total']} ({gex_stats['WDO']['pct']}%)`"
    )
    md.append(
        f"Cobertura nos trades reais: `portfolio_div_trades.csv` = `{cov_port['matched']}/{cov_port['total']} ({cov_port['pct']}%)` · "
        f"`oos_trades.csv` = `{cov_oos['matched']}/{cov_oos['total']} ({cov_oos['pct']}%)`\n"
    )

    md.append("## Resumo de Vereditos (`portfolio_div_trades.csv`, critério: melhorar Sharpe e PnL/DD em IS e OOS)\n")
    md.append("| Variante | WIN Veredito | WIN Full Sharpe (Δ) | WIN PnL/DD (Δ) | WDO Veredito | WDO Full Sharpe (Δ) | WDO PnL/DD (Δ) | Combinado Veredito | Comb Full Sharpe (Δ) | Comb PnL/DD (Δ) |")
    md.append("| :--- | :---: | ---: | ---: | :---: | ---: | ---: | :---: | ---: | ---: |")
    for vn in VARIANTS:
        w = res_port["WIN"][vn]
        d = res_port["WDO"][vn]
        c = res_port["COMBINED"][vn]
        wp, dp, cp = w["periods"]["FULL"], d["periods"]["FULL"], c["periods"]["FULL"]
        md.append(
            f"| **{vn}** | {w['verdict']} | {wp['sharpe_daily']} ({wp['d_sharpe']:+.2f}) | {wp['pnl_dd']} ({wp['d_pnl_dd']:+.2f}) | "
            f"{d['verdict']} | {dp['sharpe_daily']} ({dp['d_sharpe']:+.2f}) | {dp['pnl_dd']} ({dp['d_pnl_dd']:+.2f}) | "
            f"{c['verdict']} | {cp['sharpe_daily']} ({cp['d_sharpe']:+.2f}) | {cp['pnl_dd']} ({cp['d_pnl_dd']:+.2f}) |"
        )
    md.append("")

    for ds_title, res in (
        ("Parte 1 — Portfólio Oficial (`portfolio_div_trades.csv`, 2.163 trades)", res_port),
        ("Parte 2 — Universo OOS Completo (`oos_trades.csv`, 24.295 trades)", res_oos),
    ):
        md.append(f"## {ds_title}\n")
        for scope in ("COMBINED", "WIN", "WDO"):
            md.append(f"### {scope}\n")
            for p_key, p_lbl in PERIODS:
                md.append(f"#### {scope} · {p_lbl}\n")
                md.append("| Variante | Veredito | Trades | Exp. Média | WR % | PF | PnL (R$) | Max DD Tr (R$) | DD Diário (R$) | Sharpe (Δ) | PnL/DD (Δ) |")
                md.append("| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
                for vn in VARIANTS:
                    vinfo = res[scope][vn]
                    r = vinfo["periods"][p_key]
                    md.append(
                        f"| **{vn}** | {vinfo['verdict']} | {r['trades']} | {r['avg_mult']:.2f}x | {r['win_rate_pct']}% | {r['pf']} | "
                        f"{r['total_pnl_brl']:+.1f} | {r['max_dd_brl']:.1f} | {r['max_dd_daily_brl']:.1f} | "
                        f"{r['sharpe_daily']} ({r['d_sharpe']:+.2f}) | {r['pnl_dd']} ({r['d_pnl_dd']:+.2f}) |"
                    )
                md.append("")

    md.append("## Parte 3 — Matriz por Estratégia Individual (`portfolio_div_trades.csv`)\n")
    md.append("**Alinhamento direcional na aproximação da Wall (causado antes da entrada, `WIN` e `WDO` agregados):**\n")
    md.append("| Ativo | Alinhamento | Trades | WR % | PF | Expect. (R$/1c) | PnL Total (R$) |")
    md.append("| :--- | :--- | ---: | ---: | ---: | ---: | ---: |")
    for asset in ("WIN", "WDO"):
        for ak in ("A_FAVOR_DA_WALL", "CONTRA_A_WALL", "FORA"):
            s = align_agg[asset][ak]
            md.append(f"| {asset} | {ak} | {s['n']} | {s['wr_pct']}% | {s['pf']} | {s['exp_brl']:+.2f} | {s['pnl_brl']:+.1f} |")
    md.append("")

    md.append("**Desempenho Dentro da Zona (`W2/W3` + `Top |GEX| Local`) vs Fora por `strategy_id` (ordenado por Δ Expectância com `n_dentro >= 8`):**\n")
    md.append("| Ativo | Estratégia | Geral (n / PF / Exp) | Dentro Zona (n / PF / Exp) | W2/W3 (n / PF / Exp) | Top |GEX| (n / PF / Exp) | Fora (n / PF / Exp) | Δ Exp (Dentro−Fora) |")
    md.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- | ---: |")
    for row in strat_rows:
        g, iz, w23, tg, oz = row["all"], row["in_zone"], row["w23"], row["top_gex"], row["out_zone"]
        md.append(
            f"| {row['asset']} | **{row['strategy_id']}** | "
            f"{g['n']} / {g['pf']} / {g['exp_brl']:+.1f} | "
            f"{iz['n']} / {iz['pf']} / {iz['exp_brl']:+.1f} | "
            f"{w23['n']} / {w23['pf']} / {w23['exp_brl']:+.1f} | "
            f"{tg['n']} / {tg['pf']} / {tg['exp_brl']:+.1f} | "
            f"{oz['n']} / {oz['pf']} / {oz['exp_brl']:+.1f} | "
            f"{row['delta_exp']:+.2f} |"
        )
    md.append("")

    md.append("## Parte 4 — Sinergia de Portfólio: Estratégias Atuais + `L3_LIMIT_DEEP_HV_W23` (WIN)\n")
    md.append(
        f"Período comum (`<= 2026-11-06`): `L3 WIN` = **{synergy['l3_trades_common']} trades**, "
        f"PnL líquido = **R$ {synergy['l3_pnl_common']:+.1f}** | "
        f"Overlay selecionado para comparação = **{synergy['best_overlay_variant']}** ({synergy['best_overlay_verdict']})."
    )
    md.append(
        f"- Correlação diária (`L3 WIN` vs `Portfólio WIN`): **{synergy['corr_daily_l3_vs_port_win']:+.3f}** · "
        f"(`L3 WIN` vs `Portfólio WIN+WDO`): **{synergy['corr_daily_l3_vs_port_all']:+.3f}**"
    )
    md.append(
        f"- Nos **10 piores dias** do `Portfólio WIN` (soma `R$ {synergy['port_worst10_win_sum']:+.1f}`), o `L3 WIN` fez **R$ {synergy['l3_pnl_on_worst10_win_days']:+.1f}**."
    )
    md.append(
        f"- Nos **10 piores dias** do `Portfólio WIN+WDO` (soma `R$ {synergy['port_worst10_all_sum']:+.1f}`), o `L3 WIN` fez **R$ {synergy['l3_pnl_on_worst10_all_days']:+.1f}**.\n"
    )
    md.append("| Combinação (Curva Diária Alinhada) | Pregões | PnL Total (R$) | Max DD Diário (R$) | Sharpe Diário | PnL / DD Diário | Meses Positivos |")
    md.append("| :--- | ---: | ---: | ---: | ---: | ---: | :---: |")
    for cname, cs in synergy["combinations"]:
        md.append(
            f"| **{cname}** | {cs['days']} | {cs['total_pnl_brl']:+.1f} | {cs['max_dd_daily_brl']:.1f} | "
            f"{cs['sharpe_daily']} | {cs['pnl_dd_daily']} | {cs['pos_months']}/{cs['total_months']} |"
        )
    md.append("")

    return "\n".join(md)


def main() -> None:
    print("=" * 72)
    print("  BACKTEST CAUSAL 2026 — CAMINHO B (OVERLAY + SINERGIA L3 WIN)")
    print("=" * 72)

    daily_meta, gex_stats = build_causal_daily_meta()
    all_session_dates = sorted({d for (d, _) in daily_meta.keys()})

    print("[3/5] Enriquecendo trades reais com classificação causal de zona e alinhamento...")
    df_port_raw = pd.read_csv(os.path.join(PROJECT_ROOT, "research", "div_gate", "results", "portfolio_div_trades.csv"))
    df_oos_raw = pd.read_csv(os.path.join(PROJECT_ROOT, "research", "div_gate", "results", "oos_trades.csv"))

    df_port, cov_port = enrich_trades(df_port_raw, daily_meta)
    df_oos, cov_oos = enrich_trades(df_oos_raw, daily_meta)
    print(f"      portfolio_div_trades.csv: match {cov_port['matched']}/{cov_port['total']} ({cov_port['pct']}%)")
    print(f"      oos_trades.csv:           match {cov_oos['matched']}/{cov_oos['total']} ({cov_oos['pct']}%)")

    print("[4/5] Avaliando variantes B0..B7 (FULL, IS_H1, OOS_H2, OCT_NOV) + matriz por estratégia...")
    res_port = evaluate_dataset(df_port)
    res_oos = evaluate_dataset(df_oos)
    strat_rows, align_agg = compute_strategy_matrix(df_port)

    print("[5/5] Calculando sinergia Portfólio Oficial + L3_LIMIT_DEEP_HV_W23 (WIN)...")
    synergy = compute_portfolio_synergy(df_port, res_port, all_session_dates)

    summary = {
        "generated_at": datetime.datetime.now().isoformat(),
        "gex_match_stats": gex_stats,
        "coverage": {"portfolio_div": cov_port, "oos_trades": cov_oos},
        "portfolio_div_results": res_port,
        "oos_trades_results": res_oos,
        "strategy_matrix": strat_rows,
        "wall_alignment_agg": align_agg,
        "portfolio_synergy": synergy,
    }
    json_path = os.path.join(OUT_DIR, "bt_caminho_b_summary_2026.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)

    report_md = render_report(gex_stats, cov_port, cov_oos, res_port, res_oos, strat_rows, align_agg, synergy)
    md_path = os.path.join(OUT_DIR, "BT_CAMINHO_B_REPORT_2026.md")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(report_md)

    print("Concluído! Arquivos gravados em:")
    print(" ", json_path)
    print(" ", md_path)


if __name__ == "__main__":
    main()
