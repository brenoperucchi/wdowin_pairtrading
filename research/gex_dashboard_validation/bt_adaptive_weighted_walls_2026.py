# -*- coding: utf-8 -*-
"""
Backtest Causal 2026 (Zero Look-Ahead) — Walls Adaptativas + Peso Real (|GEX|):
  V0: Baseline (Todas Walls W1/W2/W3, stop/alvo fixo)
  V1: Só Peso Global (W2/W3, stop/alvo adaptativo ao Range 20d)
  V2: Peso Real Local (W2/W3 + Top |GEX| W1 local por lado se placar W1 20t >= 55%)
  V3: Adaptativo Completo (V2 + entrada estendida W2 em Alta Vol + sizing 0.5x se placar 20t < 55%)

Inclui:
  - Custos reais B3 (WIN: 10 pts / R$ 0.20/pt = R$ 2/1c; WDO: 0.5 pt / R$ 10/pt = R$ 5/1c)
  - Quebra In-Sample (2026-01..2026-06), Out-of-Sample (2026-07..2026-12) e Alta Vol (Nov-Dez)
  - Overlay sobre os trades reais do portfólio (`portfolio_div_trades.csv` e `oos_trades.csv`)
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

from core.eod_walls_audit import _adaptive_params_for_asset, _evaluate_first_touch_outcome, _round_to_tick
from core.profit_wall_players_engine import _load_profit_min_index
from gex.engine.b3_history_calculator import get_selic_for_date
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


def compute_strike_abs_gex_map(
    asset: str,
    df_front: pd.DataFrame,
    open_price: float,
    session_date: datetime.date,
    win_factor: float,
    dol_carry_map: Dict[str, float],
) -> Dict[float, float]:
    """Calcula |GEX| real por strike arredondado usando apenas OI de D_oi < D no open_0900(D)."""
    if df_front.empty or open_price <= 0:
        return {}

    d_iso = session_date.isoformat()
    iv = 0.20 if asset == "WIN" else 0.12
    mult = 1.0 if asset == "WIN" else 50.0

    k_raw = df_front["strike"].to_numpy(dtype=np.float64)
    if asset == "WIN":
        K = k_raw * win_factor
        sr = (np.round(k_raw / 1000.0) * 1000.0)
    else:
        cr = df_front["expiry"].map(lambda e: dol_carry_map.get(e, 1.0)).to_numpy(dtype=np.float64)
        K = k_raw * cr
        sr = (np.round(k_raw / 10.0) * 10.0)

    exps = df_front["expiry"].to_numpy()
    T_arr = np.array(
        [max(1.0 / 252.0, int(np.busday_count(d_iso, str(e)[:10])) / 252.0) for e in exps],
        dtype=np.float64,
    )
    oi = df_front["oi"].to_numpy(dtype=np.float64)
    sign = np.where(df_front["type"].str.upper().to_numpy() == "CALL", 1.0, -1.0)

    sqrt_T = np.sqrt(T_arr)
    d1 = (np.log(open_price / K) + 0.5 * (iv ** 2) * T_arr) / (iv * sqrt_T)
    pdf_d1 = np.exp(-0.5 * (d1 ** 2)) / math.sqrt(2.0 * math.pi)
    gamma = pdf_d1 / (open_price * iv * sqrt_T)
    contrib = sign * oi * gamma * (open_price ** 2) * 0.01 * mult

    out: Dict[float, float] = {}
    for s_val, g_val in zip(sr, contrib):
        s_key = float(s_val)
        out[s_key] = out.get(s_key, 0.0) + float(g_val)
    return {k: abs(v) for k, v in out.items()}


def simulate_variant_day(
    asset: str,
    d_str: str,
    m1: dict,
    candidates: List[dict],
    tp_sl_pts: float,
    approach_buf: float,
) -> List[dict]:
    """
    Execução conservadora em M1 (09:05..17:00 entradas, flat até 17:25 ou +60m):
    - Sem sobreposição de trades no mesmo ativo; máx 1 trade por Wall/dia.
    - Na barra de entrada t0 verifica SL antes de qualquer TP; nas seguintes SL antes de TP.
    """
    if not candidates:
        return []

    mod = m1["mod"]
    hi = m1["high"]
    lo = m1["low"]
    cl = m1["close"]
    n = len(cl)

    cost_pts = 10.0 if asset == "WIN" else 0.5
    brl_per_pt = 0.20 if asset == "WIN" else 10.0

    # Last allowed exit bar index (mod <= 1045 -> 17:25)
    valid_eod = np.where(mod <= 1045)[0]
    if len(valid_eod) == 0:
        return []
    eod_idx = int(valid_eod[-1])

    # State per candidate level: approach side (0, +1, -1) and used flag
    cand_state = [
        {"side": 0, "used": False, **c}
        for c in candidates
    ]

    trades: List[dict] = []
    busy_until_idx = -1

    for i in range(n):
        m_now = int(mod[i])
        if m_now < 545 or m_now > 1020:
            continue

        c_px = cl[i]
        # Update approach side continuously even while another trade is active
        for cs in cand_state:
            if cs["used"]:
                continue
            ep = cs["entry_px"]
            if c_px >= ep + approach_buf:
                cs["side"] = 1
            elif c_px <= ep - approach_buf:
                cs["side"] = -1

        if i <= busy_until_idx:
            continue

        # Check trigger on available candidates (closest to current close if multiple)
        triggered = []
        for cs in cand_state:
            if cs["used"] or cs["side"] == 0:
                continue
            ep = cs["entry_px"]
            if cs["side"] == 1 and lo[i] <= ep:
                triggered.append(cs)
            elif cs["side"] == -1 and hi[i] >= ep:
                triggered.append(cs)

        if not triggered:
            continue

        # Deterministic tie-break: pick level closest to bar open/close
        triggered.sort(key=lambda x: abs(x["entry_px"] - c_px))
        chosen = triggered[0]
        chosen["used"] = True

        side = int(chosen["side"])  # +1 = BUY (approached from above), -1 = SELL
        ep = float(chosen["entry_px"])
        size = float(chosen["size"])
        sl_px = ep - tp_sl_pts if side == 1 else ep + tp_sl_pts
        tp_px = ep + tp_sl_pts if side == 1 else ep - tp_sl_pts

        exit_idx = min(eod_idx, i + 60)
        exit_px = float(cl[exit_idx])
        exit_reason = "TIME"

        # Same-bar SL check on t0 (conservative: never allow same-bar TP)
        if (side == 1 and lo[i] <= sl_px) or (side == -1 and hi[i] >= sl_px):
            exit_idx = i
            exit_px = sl_px
            exit_reason = "SL_SAMEBAR"
        else:
            for j in range(i + 1, min(eod_idx, i + 60) + 1):
                hit_sl = (lo[j] <= sl_px) if side == 1 else (hi[j] >= sl_px)
                hit_tp = (hi[j] >= tp_px) if side == 1 else (lo[j] <= tp_px)
                if hit_sl:
                    exit_idx = j
                    exit_px = sl_px
                    exit_reason = "SL"
                    break
                if hit_tp:
                    exit_idx = j
                    exit_px = tp_px
                    exit_reason = "TP"
                    break

        pts_gross = (exit_px - ep) * side
        pts_net = pts_gross - cost_pts
        brl_net = pts_net * brl_per_pt * size
        brl_1c = pts_net * brl_per_pt

        busy_until_idx = exit_idx
        trades.append({
            "date": d_str,
            "month": d_str[:7],
            "asset": asset,
            "entry_mod": int(mod[i]),
            "exit_mod": int(mod[exit_idx]),
            "side": "BUY" if side == 1 else "SELL",
            "wall_price": float(chosen["wall_price"]),
            "entry_price": ep,
            "exit_price": exit_px,
            "width": int(chosen["width"]),
            "source_tier": chosen["source_tier"],
            "abs_gex": float(chosen["abs_gex"]),
            "tp_sl_pts": float(tp_sl_pts),
            "size": size,
            "exit_reason": exit_reason,
            "pts_net": round(pts_net, 2),
            "brl_1c": round(brl_1c, 2),
            "brl_net": round(brl_net, 2),
        })

    return trades


def summarize_trades(df: pd.DataFrame, total_days: int) -> dict:
    if df.empty:
        return {
            "days": total_days, "trades": 0, "win_rate_pct": 0.0,
            "pf": 0.0, "exp_brl": 0.0, "total_pnl_brl": 0.0,
            "max_dd_brl": 0.0, "sharpe_daily": 0.0, "pnl_dd": 0.0,
        }
    pnl = df["brl_net"].to_numpy(dtype=np.float64)
    wr = float(np.mean(pnl > 0) * 100.0)
    wins = float(np.sum(pnl[pnl > 0]))
    losses = float(abs(np.sum(pnl[pnl < 0])))
    pf = wins / losses if losses > 0 else 99.0
    tot = float(np.sum(pnl))
    exp = float(np.mean(pnl))

    daily = df.groupby("date")["brl_net"].sum().to_numpy(dtype=np.float64)
    # Pad zero-trade days for accurate daily Sharpe
    if total_days > len(daily):
        daily_full = np.concatenate([daily, np.zeros(total_days - len(daily), dtype=np.float64)])
    else:
        daily_full = daily
    std_d = float(np.std(daily_full, ddof=1)) if len(daily_full) > 1 else 0.0
    sharpe = float((np.mean(daily_full) / std_d) * math.sqrt(252.0)) if std_d > 1e-9 else 0.0

    # Equity curve in chronological trade order
    eq = np.cumsum(pnl)
    eq0 = np.insert(eq, 0, 0.0)
    dd = float(np.max(np.maximum.accumulate(eq0) - eq0))
    pnl_dd = (tot / dd) if dd > 0 else 99.0

    return {
        "days": int(total_days),
        "trades": int(len(df)),
        "win_rate_pct": round(wr, 1),
        "pf": round(pf, 2),
        "exp_brl": round(exp, 2),
        "total_pnl_brl": round(tot, 1),
        "max_dd_brl": round(dd, 1),
        "sharpe_daily": round(sharpe, 2),
        "pnl_dd": round(pnl_dd, 2),
    }


def run_backtest() -> None:
    print("=" * 72)
    print("  BACKTEST CAUSAL 2026 — WALLS ADAPTATIVAS + PESO REAL (|GEX|)")
    print("=" * 72)

    df_hist_ref = pd.read_csv(os.path.join(GEX_DATA_DIR, "b3_gex_history_2026.csv"), sep=";")
    win_hist_factors: Dict[str, float] = {}
    for _, row in df_hist_ref.iterrows():
        s_ib, f_wn = float(row["s_ibov"]), float(row["f_win"])
        if s_ib > 0 and f_wn > 0:
            win_hist_factors[str(row["date"])] = f_wn / s_ib

    oi_files = discover_b3_oi_files()
    oi_dates = sorted(oi_files.keys())
    print(f"[1/4] Carregando {len(oi_dates)} arquivos B3 OI...")
    b3_cache = {d: parse_b3_csv_fast_lines(oi_files[d], datetime.date.fromisoformat(d)) for d in oi_dates}

    all_bt_trades: List[dict] = []
    daily_overlay_meta: Dict[Tuple[str, str], dict] = {}
    gex_match_stats: Dict[str, dict] = {}
    day_counts_by_period: Dict[str, Dict[str, int]] = {}

    variants = ("V0_BASE", "V1_W23_ADAPT", "V2_W23_TOP_GEX", "V3_FULL_ADAPT")

    print("[2/4] Simulando V0..V3 em M1 (WIN e WDO, estritamente causal)...")
    for asset in ("WIN", "WDO"):
        min_idx = _load_profit_min_index(asset)
        walls_by_day = load_walls_history(asset)
        common_days = sorted(
            d for d in min_idx.keys()
            if d.startswith("2026-") and d in walls_by_day and min_idx[d].get("m1") is not None
        )

        # Strictly causal historical buffers (only updated AFTER session D ends)
        prior_ranges: List[float] = []
        prior_range_pcts: List[float] = []
        prior_strong_flags: List[bool] = []
        prior_w23_outcomes: List[str] = []
        prior_w1_outcomes: List[str] = []

        matched_gex = 0
        total_real_walls = 0
        approach_buf = 100.0 if asset == "WIN" else 8.0
        touch_tol = 25.0 if asset == "WIN" else 2.0
        fixed_tp_sl = 250.0 if asset == "WIN" else 15.0

        day_counts_by_period[asset] = {"FULL": 0, "IS": 0, "OOS": 0, "NOV_DEC": 0}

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

            day_counts_by_period[asset]["FULL"] += 1
            if d_str <= "2026-06-30":
                day_counts_by_period[asset]["IS"] += 1
            else:
                day_counts_by_period[asset]["OOS"] += 1
            if d_str >= "2026-11-01":
                day_counts_by_period[asset]["NOV_DEC"] += 1

            # 1. Causal D_oi < D and real |GEX| per Wall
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
                        res_pts = abs(px - est_k * win_factor)
                        if res_pts <= 150.0 and est_k in strike_gex_map:
                            abs_gex = strike_gex_map[est_k]
                            matched = True
                    else:
                        est_k = round((px / dol_primary_carry) / 10.0) * 10.0
                        res_pts = abs(px - est_k * dol_primary_carry)
                        if res_pts <= 4.0 and est_k in strike_gex_map:
                            abs_gex = strike_gex_map[est_k]
                            matched = True
                if matched or (asset == "WDO" and abs_gex > 0):
                    matched_gex += 1
                enriched_walls.append({"price": px, "width": wd, "abs_gex": abs_gex})

            # 2. Causal prior-20-day volatility & 20-touch scoreboards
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
            is_hv = adaptive["high_vol_mode"]
            ext_shift = (
                min(225.0, _round_to_tick(0.07 * r20_pts, 5.0))
                if asset == "WIN"
                else min(6.0, _round_to_tick(0.07 * r20_pts, 0.5))
            )

            w23_tail = prior_w23_outcomes[-20:]
            w1_tail = prior_w1_outcomes[-20:]
            w23_pct = (sum(1 for x in w23_tail if x == "HOLD") / len(w23_tail) * 100.0) if len(w23_tail) >= 10 else 65.0
            w1_pct = (sum(1 for x in w1_tail if x == "HOLD") / len(w1_tail) * 100.0) if len(w1_tail) >= 10 else 60.0
            w1_allowed = w1_pct >= 55.0

            # Identify Local Top |GEX| W1 on each side within +-1.2 * r20_pts when no W2/W3 on that side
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

            # Store metadata for Part 2 Portfolio Overlay
            daily_overlay_meta[(d_str, asset)] = {
                "w23_prices": [w["price"] for w in w23_walls],
                "local_top_prices": [w["price"] for w in local_top_walls],
                "half_w": half_w,
                "w23_20t_pct": w23_pct,
                "w23_20t_n": len(w23_tail),
                "high_vol": is_hv,
            }

            # 3. Build candidate level lists for V0..V3
            cands_v0 = [
                {"wall_price": w["price"], "entry_px": w["price"], "width": w["width"],
                 "source_tier": f"W{w['width']}", "abs_gex": w["abs_gex"], "size": 1.0}
                for w in enriched_walls
            ]
            cands_v1 = [
                {"wall_price": w["price"], "entry_px": w["price"], "width": w["width"],
                 "source_tier": f"W{w['width']}", "abs_gex": w["abs_gex"], "size": 1.0}
                for w in w23_walls
            ]
            cands_v2 = list(cands_v1)
            if w1_allowed:
                for w in local_top_walls:
                    cands_v2.append({
                        "wall_price": w["price"], "entry_px": w["price"], "width": 1,
                        "source_tier": "W1_TOP_GEX", "abs_gex": w["abs_gex"], "size": 1.0,
                    })

            cands_v3: List[dict] = []
            sz_maj = 0.5 if (len(w23_tail) >= 10 and w23_pct < 55.0) else 1.0
            sz_loc = 0.5 if (len(w1_tail) >= 10 and w1_pct < 55.0) else 1.0
            for w in w23_walls:
                ep = w["price"]
                if is_hv and w["width"] == 2:
                    ep = (w["price"] - ext_shift) if w["price"] <= open_0900 else (w["price"] + ext_shift)
                cands_v3.append({
                    "wall_price": w["price"], "entry_px": ep, "width": w["width"],
                    "source_tier": f"W{w['width']}_EXT" if (is_hv and w["width"] == 2) else f"W{w['width']}",
                    "abs_gex": w["abs_gex"], "size": sz_maj,
                })
            if w1_allowed:
                for w in local_top_walls:
                    cands_v3.append({
                        "wall_price": w["price"], "entry_px": w["price"], "width": 1,
                        "source_tier": "W1_TOP_GEX", "abs_gex": w["abs_gex"], "size": sz_loc,
                    })

            for v_name, c_list, tpsl in (
                ("V0_BASE", cands_v0, fixed_tp_sl),
                ("V1_W23_ADAPT", cands_v1, adapt_thr),
                ("V2_W23_TOP_GEX", cands_v2, adapt_thr),
                ("V3_FULL_ADAPT", cands_v3, adapt_thr),
            ):
                trs = simulate_variant_day(asset, d_str, m1, c_list, tpsl, approach_buf)
                for t in trs:
                    t["variant"] = v_name
                all_bt_trades.extend(trs)

            # 4. EOD Causal State Update (AFTER session D ends)
            t_info = compute_clean_trend_day(asset, m1)
            prior_ranges.append(float(t_info["day_range"]))
            prior_range_pcts.append(float(t_info["day_range_pct"]))
            prior_strong_flags.append(bool(t_info["dir_efficiency"] >= 0.45 and t_info["best_clean_leg_pct"] >= (1.50 if asset == "WIN" else 1.10)))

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
        print(f"      {asset}: {day_counts_by_period[asset]['FULL']} sessões | Match |GEX|: {matched_gex}/{total_real_walls} ({m_rate:.1f}%)")

    df_bt = pd.DataFrame(all_bt_trades)
    df_bt.to_csv(os.path.join(OUT_DIR, "bt_trades_2026.csv"), index=False)

    # Aggregate V0..V3 across FULL, IS, OOS, NOV_DEC
    print("[3/4] Consolidando resultados IS / OOS / Alta Vol...")
    bt_summary: Dict[str, dict] = {}
    for asset in ("WIN", "WDO"):
        bt_summary[asset] = {}
        sub_a = df_bt[df_bt["asset"] == asset]
        dc = day_counts_by_period[asset]
        for v_name in variants:
            sub_v = sub_a[sub_a["variant"] == v_name]
            bt_summary[asset][v_name] = {
                "FULL": summarize_trades(sub_v, dc["FULL"]),
                "IS_H1": summarize_trades(sub_v[sub_v["date"] <= "2026-06-30"], dc["IS"]),
                "OOS_H2": summarize_trades(sub_v[sub_v["date"] >= "2026-07-01"], dc["OOS"]),
                "NOV_DEC": summarize_trades(sub_v[sub_v["date"] >= "2026-11-01"], dc["NOV_DEC"]),
            }

    # Part 2: Overlay on existing portfolio trades
    print("[4/4] Cruzando zonas de peso + placar 20t com trades reais do portfólio...")
    overlay_summary = {}
    for label, path in (
        ("portfolio_div_2163", os.path.join(PROJECT_ROOT, "research", "div_gate", "results", "portfolio_div_trades.csv")),
        ("oos_trades_24k", os.path.join(PROJECT_ROOT, "research", "div_gate", "results", "oos_trades.csv")),
    ):
        tr = pd.read_csv(path)
        zones = []
        scores_ge55 = []
        for _, r in tr.iterrows():
            meta = daily_overlay_meta.get((str(r["date"]), str(r["asset"])))
            if not meta:
                zones.append("SEM_META")
                scores_ge55.append("SEM_META")
                continue
            ep = float(r["entry_price"])
            hw = meta["half_w"]
            in_23 = any(abs(ep - p) <= hw for p in meta["w23_prices"])
            in_loc = any(abs(ep - p) <= hw for p in meta["local_top_prices"])
            if in_23:
                zones.append("ZONA_W2_W3")
            elif in_loc:
                zones.append("ZONA_TOP_GEX_LOCAL")
            else:
                zones.append("FORA_OU_W1_COMUM")
            if meta["w23_20t_n"] < 10:
                scores_ge55.append("WARMUP")
            elif meta["w23_20t_pct"] >= 55.0:
                scores_ge55.append("PLACAR_>=55%")
            else:
                scores_ge55.append("PLACAR_<55%")

        tr["wall_zone"] = zones
        tr["score_bucket"] = scores_ge55

        res_lbl = {}
        for asset in ("WIN", "WDO"):
            ta = tr[tr["asset"] == asset].copy()
            ta["brl_net"] = ta["brl_1c"]
            z_map = {
                zk: summarize_trades(ta[ta["wall_zone"] == zk], ta[ta["wall_zone"] == zk]["date"].nunique())
                for zk in ("ZONA_W2_W3", "ZONA_TOP_GEX_LOCAL", "FORA_OU_W1_COMUM")
            }
            s_map = {
                sk: summarize_trades(ta[ta["score_bucket"] == sk], ta[ta["score_bucket"] == sk]["date"].nunique())
                for sk in ("PLACAR_>=55%", "PLACAR_<55%")
            }
            res_lbl[asset] = {"by_zone": z_map, "by_20t_score": s_map}
        overlay_summary[label] = res_lbl

    out_json = {
        "generated_at": datetime.datetime.now().isoformat(),
        "gex_match_stats": gex_match_stats,
        "day_counts": day_counts_by_period,
        "standalone_bt": bt_summary,
        "portfolio_overlay": overlay_summary,
    }
    with open(os.path.join(OUT_DIR, "bt_summary_2026.json"), "w", encoding="utf-8") as f:
        json.dump(out_json, f, indent=2, ensure_ascii=False)

    # Write BT_REPORT_2026.md
    md = []
    md.append("# Backtest Causal 2026 — Walls Adaptativas + Peso Real (`|GEX|`)\n")
    md.append(f"Gerado em: `{out_json['generated_at'][:19]}` | Custos inclusos: WIN `10 pts (R$ 2/1c)` · WDO `0.5 pt (R$ 5/1c)`.\n")

    for asset in ("WIN", "WDO"):
        gm = gex_match_stats[asset]
        md.append(f"## {asset} — Backtest Standalone em M1 (Match `|GEX|` = {gm['matched']}/{gm['total']} = {gm['pct']}%)\n")
        for period, p_lbl in (("FULL", "Ano 2026 Completo"), ("IS_H1", "In-Sample (Jan–Jun)"), ("OOS_H2", "Out-of-Sample (Jul–Dez)"), ("NOV_DEC", "Alta Vol (Nov–Dez)")):
            md.append(f"### {asset} · {p_lbl}\n")
            md.append("| Variante | Dias | Trades | WR % | PF | Expect. (R$) | PnL Total (R$) | Max DD (R$) | Sharpe | PnL/DD |")
            md.append("| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
            for v_name in variants:
                r = bt_summary[asset][v_name][period]
                md.append(f"| **{v_name}** | {r['days']} | {r['trades']} | {r['win_rate_pct']}% | {r['pf']} | {r['exp_brl']:+.2f} | {r['total_pnl_brl']:+.1f} | {r['max_dd_brl']:.1f} | {r['sharpe_daily']} | {r['pnl_dd']} |")
            md.append("")

    md.append("## Parte 2 — Overlay sobre os Trades Reais do Portfólio 2026\n")
    for ds_name, ds_lbl in (("portfolio_div_2163", "Portfólio Oficial (`portfolio_div_trades.csv`, 2.163 trades)"), ("oos_trades_24k", "Universo OOS (`oos_trades.csv`, 24.295 trades)")):
        md.append(f"### {ds_lbl}\n")
        for asset in ("WIN", "WDO"):
            md.append(f"**{asset} — Por Proximidade da Zona (`±adaptive_half_width`)**\n")
            md.append("| Zona | Trades | WR % | PF | Expect. (R$/1c) | PnL Total (R$) | Max DD (R$) |")
            md.append("| :--- | ---: | ---: | ---: | ---: | ---: | ---: |")
            for zk, r in overlay_summary[ds_name][asset]["by_zone"].items():
                md.append(f"| {zk} | {r['trades']} | {r['win_rate_pct']}% | {r['pf']} | {r['exp_brl']:+.2f} | {r['total_pnl_brl']:+.1f} | {r['max_dd_brl']:.1f} |")
            md.append("")
            md.append(f"**{asset} — Por Placar Causal 20t (`W2/W3`)**\n")
            md.append("| Placar 20t | Trades | WR % | PF | Expect. (R$/1c) | PnL Total (R$) | Max DD (R$) |")
            md.append("| :--- | ---: | ---: | ---: | ---: | ---: | ---: |")
            for sk, r in overlay_summary[ds_name][asset]["by_20t_score"].items():
                md.append(f"| {sk} | {r['trades']} | {r['win_rate_pct']}% | {r['pf']} | {r['exp_brl']:+.2f} | {r['total_pnl_brl']:+.1f} | {r['max_dd_brl']:.1f} |")
            md.append("")

    with open(os.path.join(OUT_DIR, "BT_REPORT_2026.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(md))

    print("Backtest concluído! Arquivos salvos em:", OUT_DIR)


if __name__ == "__main__":
    run_backtest()
