# -*- coding: utf-8 -*-
"""
research/bt_otm_spreads_4y.py
=============================
Backtest causal de 4 anos (2023–2026) x 10 ativos B3 no COTAHIST para Travas OTM a débito
(estilo EverHedge BOVA11 e equivalentes em Calls/Puts), avaliando:
- 6 estruturas OTM (near/mid/deep em Calls e Puts)
- 5 regras de saída (D1, TP50_MAX, TP100_DEB, TP100_SL50, TIME_5DU)
- 4 regimes de custo/montagem (MONTAGE_OPT -10%, GROSS, NET_REAL, NET_STRESS)
- Grade Walk-Forward estrita (2023-24 -> 2025 -> 2026) + Spotlight BOVA11.
"""

from __future__ import annotations

import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import date

import numpy as np
import pandas as pd

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.b3_options_strategy_radar import (
    TRADING_DAYS_YEAR,
    bs_greeks,
    business_days_between,
    ema,
    implied_vol_bs,
    is_monthly_expiry,
    realized_vol_pct,
    rsi,
)
from research.bt_battery_data import ASSETS_META, BATTERY_DIR

REPORTS_DIR = os.path.join(PROJECT_ROOT, "data", "reports")
TRADES_OUT_PKL = os.path.join(REPORTS_DIR, "bt_otm_spreads_4y_trades.pkl")
SUMMARY_OUT_JSON = os.path.join(REPORTS_DIR, "bt_otm_spreads_4y_summary.json")

DTE_BUCKETS = {
    "DTE_5": (4, 6, 5),
    "DTE_10": (9, 12, 10),
    "DTE_15": (13, 17, 15),
    "DTE_21": (19, 24, 21),
    "DTE_35": (30, 45, 35),
}

OTM_STRATS = [
    "bull_call_otm_near",
    "bear_put_otm_near",
    "bull_call_otm_mid",
    "bear_put_otm_mid",
    "bull_call_otm_deep",
    "bear_put_otm_deep",
]
BULL_STRATS = {"bull_call_otm_near", "bull_call_otm_mid", "bull_call_otm_deep"}
BEAR_STRATS = {"bear_put_otm_near", "bear_put_otm_mid", "bear_put_otm_deep"}
EXIT_RULES = ["D1", "TP50_MAX", "TP100_DEB", "TP100_SL50", "TIME_5DU"]


def _cost_per_opt(legs: list[dict], exit_prices: list[float], level: str) -> float:
    if level == "GROSS":
        return 0.0
    if level == "MONTAGE_OPT":
        total = 0.0
        for leg, p_out in zip(legs, exit_prices):
            p_in_disc = 0.90 * float(leg["price"])
            fee_in = 0.0006 * p_in_disc
            slip_out = max(0.01, 0.015 * p_out) if p_out > 0.01 else 0.0
            fee_out = 0.0006 * p_out if p_out > 0.01 else 0.0
            total += fee_in + slip_out + fee_out
        return total
    if level == "NET_REAL":
        min_slip, pct_slip = 0.01, 0.015
    else:  # NET_STRESS
        min_slip, pct_slip = 0.02, 0.025

    total = 0.0
    for leg, p_out in zip(legs, exit_prices):
        p_in = float(leg["price"])
        slip_in = max(min_slip, pct_slip * p_in)
        slip_out = max(min_slip, pct_slip * p_out) if p_out > 0.01 else 0.0
        fees = 0.0006 * (p_in + p_out)
        total += slip_in + slip_out + fees
    return total


def _construct_otm_strategies(
    spot: float,
    day_df: pd.DataFrame,
    t_years: float,
) -> tuple[list[dict], float]:
    """Constrói 6 travas OTM compradas a débito com higiene rigorosa de liquidez e largura."""
    sub = day_df[
        (day_df["close"] > 0.0)
        & ((day_df["qty"] >= 1000) | (day_df["totneg"] >= 3))
        & ((day_df["strike"] - spot).abs() / spot <= 0.28)
    ]
    if sub.empty:
        return [], 0.0

    dedup: dict[tuple[float, str], dict] = {}
    for row in sub.itertuples(index=False):
        k = round(float(row.strike), 2)
        typ = str(row.typ)
        key = (k, typ)
        cur = dedup.get(key)
        score = (int(row.qty), int(row.totneg))
        if cur is None or score > cur["_score"]:
            dedup[key] = {
                "ticker": str(row.ticker),
                "strike": k,
                "typ": typ,
                "price": float(row.close),
                "qty": int(row.qty),
                "totneg": int(row.totneg),
                "_score": score,
            }

    calls = sorted([v for v in dedup.values() if v["typ"] == "CE"], key=lambda x: x["strike"])
    puts = sorted([v for v in dedup.values() if v["typ"] == "PE"], key=lambda x: x["strike"])
    if len(calls) < 2 or len(puts) < 2:
        return [], 0.0

    atm_c = min(calls, key=lambda x: abs(x["strike"] - spot))
    atm_p = min(puts, key=lambda x: abs(x["strike"] - spot))
    iv_c = implied_vol_bs(atm_c["price"], spot, atm_c["strike"], t_years, True)
    iv_p = implied_vol_bs(atm_p["price"], spot, atm_p["strike"], t_years, False)
    ivs = [v for v in (iv_c, iv_p) if v > 0]
    atm_iv = round(sum(ivs) / len(ivs), 2) if ivs else 0.0

    def _pick(pool: list[dict], target_k: float, min_k: float = -1e9, max_k: float = 1e9) -> dict | None:
        cands = [x for x in pool if min_k <= x["strike"] <= max_k]
        if not cands:
            return None
        return min(cands, key=lambda x: abs(x["strike"] - target_k))

    min_w = max(0.40, round(spot * 0.02, 2))
    step_near = max(min_w, round(spot * 0.04, 2))
    step_mid = max(min_w, round(spot * 0.05, 2))
    strats: list[dict] = []

    def _add_debit_vertical(name: str, leg_buy: dict | None, leg_sell: dict | None):
        if not leg_buy or not leg_sell or leg_buy["ticker"] == leg_sell["ticker"]:
            return
        w = abs(leg_buy["strike"] - leg_sell["strike"])
        if w < min_w * 0.85:
            return
        p_buy = leg_buy["price"]
        p_sell = leg_sell["price"]
        debit = p_buy - p_sell
        if debit < 0.04 or debit > w - 0.02:
            return
        max_loss = debit
        max_profit = w - debit
        iv1 = implied_vol_bs(p_buy, spot, leg_buy["strike"], t_years, leg_buy["typ"] == "CE") or atm_iv
        iv2 = implied_vol_bs(p_sell, spot, leg_sell["strike"], t_years, leg_sell["typ"] == "CE") or atm_iv
        strats.append(
            {
                "strategy": name,
                "unit": "DEBIT",
                "width": round(w, 2),
                "net": round(debit, 4),
                "max_loss": round(max_loss, 4),
                "max_profit": round(max_profit, 4),
                "rr_ratio": round(max_profit / max(max_loss, 0.01), 3),
                "otm_dist_pct": round(abs(leg_buy["strike"] - spot) / spot * 100.0, 2),
                "legs": [
                    {**leg_buy, "action": "BUY", "iv": iv1},
                    {**leg_sell, "action": "SELL", "iv": iv2},
                ],
            }
        )

    # 1. bull_call_otm_near (~+2% OTM)
    cb1 = _pick(calls, spot * 1.02, min_k=spot * 1.005)
    if cb1:
        cs1 = _pick(calls, cb1["strike"] + step_near, min_k=cb1["strike"] + min_w * 0.85)
        _add_debit_vertical("bull_call_otm_near", cb1, cs1)

    # 2. bear_put_otm_near (~-2% OTM)
    pb1 = _pick(puts, spot * 0.98, max_k=spot * 0.995)
    if pb1:
        ps1 = _pick(puts, pb1["strike"] - step_near, max_k=pb1["strike"] - min_w * 0.85)
        _add_debit_vertical("bear_put_otm_near", pb1, ps1)

    # 3. bull_call_otm_mid (~+4.5% OTM, estilo EverHedge)
    cb2 = _pick(calls, spot * 1.045, min_k=spot * 1.03)
    if cb2:
        cs2 = _pick(calls, cb2["strike"] + step_mid, min_k=cb2["strike"] + min_w * 0.85)
        _add_debit_vertical("bull_call_otm_mid", cb2, cs2)

    # 4. bear_put_otm_mid (~-4.5% OTM, estilo EverHedge BOVA11 90/85)
    pb2 = _pick(puts, spot * 0.955, max_k=spot * 0.97)
    if pb2:
        ps2 = _pick(puts, pb2["strike"] - step_mid, max_k=pb2["strike"] - min_w * 0.85)
        _add_debit_vertical("bear_put_otm_mid", pb2, ps2)

    # 5. bull_call_otm_deep (~+7.5% OTM)
    cb3 = _pick(calls, spot * 1.075, min_k=spot * 1.055)
    if cb3:
        cs3 = _pick(calls, cb3["strike"] + step_mid, min_k=cb3["strike"] + min_w * 0.85)
        _add_debit_vertical("bull_call_otm_deep", cb3, cs3)

    # 6. bear_put_otm_deep (~-7.5% OTM)
    pb3 = _pick(puts, spot * 0.925, max_k=spot * 0.945)
    if pb3:
        ps3 = _pick(puts, pb3["strike"] - step_mid, max_k=pb3["strike"] - min_w * 0.85)
        _add_debit_vertical("bear_put_otm_deep", pb3, ps3)

    return strats, atm_iv


def _simulate_otm_paths(
    st: dict,
    entry_date: str,
    exp_date: str,
    all_spot_dates: list[str],
    spot_map: dict[str, float],
    opt_lookup: dict[tuple[str, str], tuple[float, float]],
    atm_iv: float,
) -> dict | None:
    path_dates = [d for d in all_spot_dates if entry_date < d <= exp_date]
    if not path_dates:
        return None

    exp_dt = date.fromisoformat(exp_date)
    d1_date = path_dates[-2] if len(path_dates) >= 2 else path_dates[-1]
    legs = st["legs"]
    entry_val = sum((1.0 if l["action"] == "BUY" else -1.0) * l["price"] for l in legs)
    latest_strikes = {l["ticker"]: float(l["strike"]) for l in legs}
    max_loss = float(st["max_loss"])
    max_profit = float(st["max_profit"])

    tp50_max_target = 0.50 * max_profit
    tp100_deb_target = 1.00 * max_loss
    sl50_target = -0.50 * max_loss

    exits: dict[str, tuple[float, list[float]] | None] = {k: None for k in EXIT_RULES}

    for d in path_dates:
        sp = spot_map.get(d)
        if sp is None:
            continue
        d_dt = date.fromisoformat(d)
        rem_bd = business_days_between(d_dt, exp_dt)
        rem_t = rem_bd / TRADING_DAYS_YEAR

        leg_pxs: list[float] = []
        val_d = 0.0
        for l in legs:
            tk = l["ticker"]
            q = opt_lookup.get((d, tk))
            if q is not None:
                px, adj_k = q
                latest_strikes[tk] = adj_k
            else:
                adj_k = latest_strikes[tk]
                if d >= exp_date or rem_bd <= 0:
                    px = max(0.0, (sp - adj_k) if l["typ"] == "CE" else (adj_k - sp))
                else:
                    px = bs_greeks(sp, adj_k, rem_t, l["iv"] or atm_iv or 32.0, l["typ"])["bs_price"]
            leg_pxs.append(px)
            val_d += (1.0 if l["action"] == "BUY" else -1.0) * px

        pnl_d = val_d - entry_val
        if d == d1_date:
            exits["D1"] = (pnl_d, leg_pxs)
        if exits["TP50_MAX"] is None and d <= d1_date and pnl_d >= tp50_max_target:
            exits["TP50_MAX"] = (pnl_d, leg_pxs)
        if exits["TP100_DEB"] is None and d <= d1_date and pnl_d >= tp100_deb_target:
            exits["TP100_DEB"] = (pnl_d, leg_pxs)
        if exits["TP100_SL50"] is None and d <= d1_date:
            if pnl_d >= tp100_deb_target or pnl_d <= sl50_target:
                exits["TP100_SL50"] = (pnl_d, leg_pxs)
        if exits["TIME_5DU"] is None and d <= d1_date:
            if pnl_d >= tp100_deb_target or rem_bd <= 5:
                exits["TIME_5DU"] = (pnl_d, leg_pxs)

    if exits["D1"] is None:
        return None
    for k in EXIT_RULES:
        if exits[k] is None:
            exits[k] = exits["D1"]

    out: dict = {}
    scale_std = 1000.0 / max(max_loss, 0.05)
    disc_debit = max(max_loss * 0.90, 0.04)
    scale_opt = 1000.0 / disc_debit

    for rname, res in exits.items():
        pnl_raw, exit_pxs = res
        for cname in ("GROSS", "NET_REAL", "NET_STRESS"):
            c = _cost_per_opt(legs, exit_pxs, cname)
            pnl_adj = max(pnl_raw - c, -(max_loss + c))
            out[f"{rname}_{cname}_1k"] = round(pnl_adj * scale_std, 2)

        c_opt = _cost_per_opt(legs, exit_pxs, "MONTAGE_OPT")
        pnl_opt = max((pnl_raw + 0.10 * max_loss) - c_opt, -(disc_debit + c_opt))
        out[f"{rname}_MONTAGE_OPT_1k"] = round(pnl_opt * scale_opt, 2)
    return out


def process_symbol(sym: str) -> list[dict]:
    sp_df = pd.read_pickle(os.path.join(BATTERY_DIR, f"{sym}_spot_4y.pkl"))
    op_df = pd.read_pickle(os.path.join(BATTERY_DIR, f"{sym}_opts_4y.pkl"))
    with open(os.path.join(BATTERY_DIR, "splits_4y.json"), "r", encoding="utf-8") as f:
        split_dates = json.load(f).get(sym, [])

    all_dates = sp_df["date"].tolist()
    spot_map = dict(zip(sp_df["date"], sp_df["close"].astype(float)))
    adj_closes = sp_df["adj_close"].astype(float).tolist()
    date_to_idx = {d: i for i, d in enumerate(all_dates)}

    opts_by_date = {d: g for d, g in op_df.groupby("date", sort=False)}
    opt_lookup = {
        (r.date, r.ticker): (float(r.close), float(r.strike))
        for r in op_df[["date", "ticker", "close", "strike"]].itertuples(index=False)
    }

    liq_opts = op_df[(op_df["qty"] >= 500) & (op_df["expiry"] <= "2026-12-11") & (op_df["expiry"] >= "2023-03-01")]
    all_exps = sorted(liq_opts["expiry"].unique().tolist())

    last_exp_dt_by_bucket: dict[str, date | None] = {b: None for b in DTE_BUCKETS}
    entries: list[tuple[str, str, str, int]] = []
    for exp_iso in all_exps:
        exp_dt = date.fromisoformat(exp_iso)
        for bname, (lo, hi, target) in DTE_BUCKETS.items():
            prev_exp = last_exp_dt_by_bucket[bname]
            min_gap = 4 if bname == "DTE_5" else 10
            if prev_exp is not None and (exp_dt - prev_exp).days < min_gap:
                continue
            cands = []
            for d in all_dates:
                idx = date_to_idx[d]
                if idx < 55 or d >= exp_iso:
                    continue
                if any(d <= sp <= exp_iso for sp in split_dates):
                    continue
                bd = business_days_between(date.fromisoformat(d), exp_dt)
                if lo <= bd <= hi:
                    cands.append((abs(bd - target), d, bd))
            if cands:
                cands.sort()
                _, chosen_d, chosen_bd = cands[0]
                entries.append((bname, chosen_d, exp_iso, chosen_bd))
                last_exp_dt_by_bucket[bname] = exp_dt

    entries.sort(key=lambda x: (x[1], x[2]))
    iv_history: list[tuple[str, float]] = []
    rows_out: list[dict] = []

    for bname, entry_d, exp_iso, bdays in entries:
        df_day = opts_by_date.get(entry_d)
        if df_day is None or df_day.empty:
            continue
        day_exp = df_day[df_day["expiry"] == exp_iso]
        if day_exp.empty:
            continue

        idx = date_to_idx[entry_d]
        spot = spot_map[entry_d]
        hist_adj = adj_closes[max(0, idx - 120) : idx + 1]
        if len(hist_adj) < 55:
            continue

        e20_cur = ema(hist_adj, 20)
        e20_5d = ema(hist_adj[:-5], 20) if len(hist_adj) >= 25 else None
        e50_cur = ema(hist_adj, 50)
        r14_cur = rsi(hist_adj, 14)
        rv20_cur = realized_vol_pct(hist_adj, 20)
        if e20_cur is None or e50_cur is None or r14_cur is None:
            continue

        px_adj = hist_adj[-1]
        slope5 = ((e20_cur / e20_5d) - 1.0) * 100.0 if (e20_5d and e20_5d > 0) else 0.0
        trend_bull = bool(px_adj > e20_cur > e50_cur and slope5 > 0)
        trend_bear = bool(px_adj < e20_cur < e50_cur and slope5 < 0)

        t_years = max(bdays, 1) / TRADING_DAYS_YEAR
        strats, atm_iv = _construct_otm_strategies(spot, day_exp, t_years)
        if not strats or atm_iv <= 0:
            continue

        prior_ivs = [v for dt_iv, v in iv_history if dt_iv < entry_d][-60:]
        if len(prior_ivs) >= 10:
            iv_rank60 = round((sum(1 for v in prior_ivs if v <= atm_iv) / len(prior_ivs)) * 100.0, 1)
        else:
            iv_rank60 = 50.0
        if bname in ("DTE_15", "DTE_21"):
            iv_history.append((entry_d, atm_iv))

        vrp = round(atm_iv - rv20_cur, 2)
        year_int = int(entry_d[:4])
        exp_dt = date.fromisoformat(exp_iso)
        tier = "HIGH_PX" if spot >= 25.0 else "LOW_PX"

        for st in strats:
            sim = _simulate_otm_paths(st, entry_d, exp_iso, all_dates, spot_map, opt_lookup, atm_iv)
            if sim is None:
                continue
            rows_out.append(
                {
                    "symbol": sym,
                    "tier": tier,
                    "year": year_int,
                    "entry_date": entry_d,
                    "expiry": exp_iso,
                    "is_monthly": is_monthly_expiry(exp_dt),
                    "dte_bucket": bname,
                    "bdays": bdays,
                    "spot": round(spot, 2),
                    "strategy": st["strategy"],
                    "width": st["width"],
                    "net": st["net"],
                    "max_loss": st["max_loss"],
                    "max_profit": st["max_profit"],
                    "rr_ratio": st["rr_ratio"],
                    "otm_dist_pct": st["otm_dist_pct"],
                    "trend_bull": trend_bull,
                    "trend_bear": trend_bear,
                    "above_ema50": bool(px_adj > e50_cur),
                    "below_ema50": bool(px_adj < e50_cur),
                    "rsi14": round(r14_cur, 1),
                    "atm_iv": atm_iv,
                    "rv20": rv20_cur,
                    "vrp": vrp,
                    "iv_rank60": iv_rank60,
                    **sim,
                }
            )

    return rows_out


def calc_metrics(arr: np.ndarray) -> dict:
    n = int(len(arr))
    if n == 0:
        return {"trades": 0, "win_rate": 0.0, "pnl_1k": 0.0, "avg_ret_pct": 0.0, "pf": 0.0, "max_dd_1k": 0.0}
    wins = int(np.sum(arr > 0))
    pos = float(np.sum(arr[arr > 0]))
    neg = float(np.abs(np.sum(arr[arr < 0])))
    pf = round(pos / neg, 2) if neg > 0 else (99.0 if pos > 0 else 0.0)
    total = float(np.sum(arr))
    eq = np.cumsum(arr)
    peaks = np.maximum.accumulate(np.concatenate(([0.0], eq)))[1:]
    dd = float(np.min(np.concatenate(([0.0], eq - peaks))))
    return {
        "trades": n,
        "win_rate": round((wins / n) * 100.0, 1),
        "pnl_1k": round(total, 2),
        "avg_ret_pct": round((total / (n * 1000.0)) * 100.0, 2),
        "pf": pf,
        "max_dd_1k": round(dd, 2),
    }


def bootstrap_p_gt_zero(arr: np.ndarray, n_boot: int = 2000, seed: int = 42) -> float:
    if len(arr) < 10:
        return 1.0
    rng = np.random.default_rng(seed)
    n = len(arr)
    samples = rng.choice(arr, size=(n_boot, n), replace=True)
    means = samples.mean(axis=1)
    return round(float(np.mean(means <= 0.0)), 4)


def pattern_mask(df: pd.DataFrame, strat: str, pattern: str) -> pd.Series:
    is_bull = strat in BULL_STRATS
    if pattern == "ALL":
        return pd.Series(True, index=df.index)
    if pattern == "TREND_ALIGN":
        return df["trend_bull"] if is_bull else df["trend_bear"]
    if pattern == "MACRO_TREND":
        return df["above_ema50"] if is_bull else df["below_ema50"]
    if pattern == "PULLBACK_MACRO":
        return (df["above_ema50"] & (df["rsi14"] <= 52.0)) if is_bull else (df["below_ema50"] & (df["rsi14"] >= 48.0))
    if pattern == "LOW_IV_SQUEEZE":
        return (df["iv_rank60"] <= 35.0) & (df["vrp"] <= 0.0)
    if pattern == "HIGH_IV_VRP":
        return (df["vrp"] >= 3.0) & (df["iv_rank60"] >= 50.0)
    if pattern == "RR_GE_2":
        return df["rr_ratio"] >= 2.0
    if pattern == "RR_GE_3":
        return df["rr_ratio"] >= 3.0
    if pattern == "TREND_RR_GE_2":
        base = df["trend_bull"] if is_bull else df["trend_bear"]
        return base & (df["rr_ratio"] >= 2.0)
    if pattern == "TREND_LOW_IV":
        base = df["trend_bull"] if is_bull else df["trend_bear"]
        return base & ((df["iv_rank60"] <= 50.0) | (df["vrp"] <= 5.0))
    if pattern == "TREND_HIGH_IV":
        base = df["trend_bull"] if is_bull else df["trend_bear"]
        return base & ((df["iv_rank60"] >= 50.0) | (df["vrp"] >= 2.0))
    raise ValueError(pattern)


def evaluate_wf_grid(df: pd.DataFrame, regime: str = "NET_REAL") -> pd.DataFrame:
    patterns = [
        "ALL",
        "TREND_ALIGN",
        "MACRO_TREND",
        "PULLBACK_MACRO",
        "LOW_IV_SQUEEZE",
        "HIGH_IV_VRP",
        "RR_GE_2",
        "RR_GE_3",
        "TREND_RR_GE_2",
        "TREND_LOW_IV",
        "TREND_HIGH_IV",
    ]
    scopes = ["ALL_10", "HIGH_PX"]
    dtes = ["DTE_5", "DTE_10", "DTE_15", "DTE_21", "DTE_35", "DTE_15_21_35"]
    candidates: list[dict] = []

    for strat in OTM_STRATS:
        sub_s = df[df["strategy"] == strat]
        if sub_s.empty:
            continue
        for pat in patterns:
            sub_sp = sub_s[pattern_mask(sub_s, strat, pat)]
            if len(sub_sp) < 36:
                continue
            for scope in scopes:
                sub_spt = sub_sp if scope == "ALL_10" else sub_sp[sub_sp["tier"] == "HIGH_PX"]
                if len(sub_spt) < 36:
                    continue
                for dte in dtes:
                    if dte == "DTE_15_21_35":
                        sub_d = sub_spt[sub_spt["dte_bucket"].isin(["DTE_15", "DTE_21", "DTE_35"])]
                    else:
                        sub_d = sub_spt[sub_spt["dte_bucket"] == dte]
                    if len(sub_d) < 36:
                        continue

                    m_tr_mask = sub_d["year"].isin([2023, 2024])
                    m_va_mask = sub_d["year"] == 2025
                    m_oo_mask = sub_d["year"] == 2026
                    m_o2_mask = sub_d["year"].isin([2025, 2026])

                    for exit_r in EXIT_RULES:
                        if exit_r == "TIME_5DU" and dte in ("DTE_5", "DTE_10"):
                            continue
                        col_eval = f"{exit_r}_{regime}_1k"
                        col_stress = f"{exit_r}_NET_STRESS_1k"
                        col_gross = f"{exit_r}_GROSS_1k"

                        tr_arr = sub_d.loc[m_tr_mask, col_eval].to_numpy()
                        va_arr = sub_d.loc[m_va_mask, col_eval].to_numpy()
                        oo_arr = sub_d.loc[m_oo_mask, col_eval].to_numpy()
                        if len(tr_arr) < 20 or len(va_arr) < 8 or len(oo_arr) < 8:
                            continue

                        m_tr = calc_metrics(tr_arr)
                        m_va = calc_metrics(va_arr)
                        m_oo = calc_metrics(oo_arr)
                        o2_arr = sub_d.loc[m_o2_mask, col_eval].to_numpy()
                        m_o2 = calc_metrics(o2_arr)
                        m_all = calc_metrics(sub_d[col_eval].to_numpy())
                        m_str_o2 = calc_metrics(sub_d.loc[m_o2_mask, col_stress].to_numpy())
                        m_gr_all = calc_metrics(sub_d[col_gross].to_numpy())

                        yr_pnls = {
                            y: round(float(sub_d.loc[sub_d["year"] == y, col_eval].sum()), 2)
                            for y in (2023, 2024, 2025, 2026)
                        }
                        pos_years = sum(1 for v in yr_pnls.values() if v > 0)

                        # Só calcula bootstrap para quem chega perto dos gates
                        pre_ok = (m_tr["pf"] >= 1.15 and m_o2["pf"] >= 1.02)
                        p_boot = bootstrap_p_gt_zero(o2_arr) if pre_ok else 1.0

                        fails = []
                        if m_tr["pf"] < 1.20:
                            fails.append(f"TR_PF={m_tr['pf']}<1.20")
                        if m_va["pf"] < 1.05:
                            fails.append(f"VA25_PF={m_va['pf']}<1.05")
                        if m_oo["pf"] < 1.05:
                            fails.append(f"OOS26_PF={m_oo['pf']}<1.05")
                        if m_o2["pf"] < 1.10:
                            fails.append(f"OOS25_26_PF={m_o2['pf']}<1.10")
                        if regime == "NET_REAL" and m_str_o2["pf"] < 1.02:
                            fails.append(f"STRESS25_26_PF={m_str_o2['pf']}<1.02")
                        if p_boot >= 0.05:
                            fails.append(f"boot_p={p_boot}>=0.05")
                        if pos_years < 3:
                            fails.append(f"pos_years={pos_years}<3")

                        passed_wf = len(fails) == 0
                        candidates.append(
                            {
                                "regime": regime,
                                "strategy": strat,
                                "dte": dte,
                                "pattern": pat,
                                "scope": scope,
                                "exit": exit_r,
                                "passed_wf": passed_wf,
                                "fail_reasons": "; ".join(fails),
                                "pos_years": pos_years,
                                "avg_rr": round(float(sub_d["rr_ratio"].mean()), 2),
                                "tr_n": m_tr["trades"],
                                "tr_pf": m_tr["pf"],
                                "va_n": m_va["trades"],
                                "va_pf": m_va["pf"],
                                "oo_n": m_oo["trades"],
                                "oo_pf": m_oo["pf"],
                                "oos2y_n": m_o2["trades"],
                                "oos2y_pf": m_o2["pf"],
                                "oos2y_stress_pf": m_str_o2["pf"],
                                "oos2y_boot_p": p_boot,
                                "all_n": m_all["trades"],
                                "all_wr": m_all["win_rate"],
                                "all_pf": m_all["pf"],
                                "all_ret": m_all["avg_ret_pct"],
                                "all_pnl_1k": m_all["pnl_1k"],
                                "all_gross_pf": m_gr_all["pf"],
                                "y2023": yr_pnls[2023],
                                "y2024": yr_pnls[2024],
                                "y2025": yr_pnls[2025],
                                "y2026": yr_pnls[2026],
                            }
                        )

    df_c = pd.DataFrame(candidates)
    if not df_c.empty:
        df_c = df_c.sort_values(
            ["passed_wf", "pos_years", "oos2y_pf", "tr_pf", "all_pf"],
            ascending=[False, False, False, False, False],
        ).reset_index(drop=True)
    return df_c


def analyze_and_print(df: pd.DataFrame) -> dict:
    print("\n" + "=" * 96)
    print(f"BACKTEST 4 ANOS (2023–2026) — TRAVAS OTM A DÉBITO ({len(df)} trades simulados)")
    print("=" * 96)

    # 1. Mapa Strategy x DTE (TP100_DEB nos 4 regimes) para ALL_10 e HIGH_PX
    strat_dte_rows = []
    for scope in ("HIGH_PX", "ALL_10"):
        df_sc = df if scope == "ALL_10" else df[df["tier"] == "HIGH_PX"]
        print(f"\n--- 1) MAPA CONSOLIDADO 4 ANOS ({scope} | Saída TP100_DEB: dobra o capital ou sai D-1) ---")
        print(f"{'Estrutura':<20} {'DTE':<7} {'N':>5} {'R/R':>5} {'WR%':>6} | {'OPT(-10%)':>9} {'GROSS':>7} {'NET_REAL':>8} {'STRESS':>7} | {'PnL Net 1k':>11}")
        for strat in OTM_STRATS:
            for dte in ["DTE_5", "DTE_10", "DTE_15", "DTE_21", "DTE_35"]:
                sub = df_sc[(df_sc["strategy"] == strat) & (df_sc["dte_bucket"] == dte)]
                if sub.empty:
                    continue
                m_opt = calc_metrics(sub["TP100_DEB_MONTAGE_OPT_1k"].to_numpy())
                m_gr = calc_metrics(sub["TP100_DEB_GROSS_1k"].to_numpy())
                m_real = calc_metrics(sub["TP100_DEB_NET_REAL_1k"].to_numpy())
                m_str = calc_metrics(sub["TP100_DEB_NET_STRESS_1k"].to_numpy())
                avg_rr = round(float(sub["rr_ratio"].mean()), 2)
                print(
                    f"{strat:<20} {dte:<7} {m_real['trades']:>5d} {avg_rr:>5.2f} {m_real['win_rate']:>5.1f}% | "
                    f"{m_opt['pf']:>9.2f} {m_gr['pf']:>7.2f} {m_real['pf']:>8.2f} {m_str['pf']:>7.2f} | "
                    f"{m_real['pnl_1k']:>+11.1f}"
                )
                strat_dte_rows.append(
                    {
                        "scope": scope,
                        "strategy": strat,
                        "dte": dte,
                        "trades": m_real["trades"],
                        "avg_rr": avg_rr,
                        "wr_net_real": m_real["win_rate"],
                        "pf_opt10": m_opt["pf"],
                        "pf_gross": m_gr["pf"],
                        "pf_net_real": m_real["pf"],
                        "pf_net_stress": m_str["pf"],
                        "pnl_net_real_1k": m_real["pnl_1k"],
                    }
                )

    # 2. Comparativo das 5 regras de saída (HIGH_PX)
    print("\n--- 2) COMPARATIVO DAS 5 REGRAS DE SAÍDA (HIGH_PX · Ticket >= R$ 25, consolidado todos DTEs) ---")
    exit_comp = []
    df_hp = df[df["tier"] == "HIGH_PX"]
    for strat in OTM_STRATS:
        sub = df_hp[df_hp["strategy"] == strat]
        if sub.empty:
            continue
        row_e = {"strategy": strat, "trades": len(sub), "avg_rr": round(float(sub["rr_ratio"].mean()), 2)}
        parts = []
        for ex in EXIT_RULES:
            m = calc_metrics(sub[f"{ex}_NET_REAL_1k"].to_numpy())
            m_opt = calc_metrics(sub[f"{ex}_MONTAGE_OPT_1k"].to_numpy())
            row_e[f"{ex}_pf_real"] = m["pf"]
            row_e[f"{ex}_pf_opt"] = m_opt["pf"]
            row_e[f"{ex}_wr_real"] = m["win_rate"]
            parts.append(f"{ex}: PF {m['pf']:.2f} (OPT {m_opt['pf']:.2f}, WR {m['win_rate']:.0f}%)")
        exit_comp.append(row_e)
        print(f"{strat:<20} (n={len(sub):4d}, R/R={row_e['avg_rr']:.2f}): " + " | ".join(parts))

    # 3. Spotlight BOVA11 estilo EverHedge
    print("\n--- 3) SPOTLIGHT EVERHEDGE: BOVA11 (bear_put_otm_mid & bear_put_otm_near) ---")
    bova_rows = []
    df_bova = df[(df["symbol"] == "BOVA11") & (df["strategy"].isin(["bear_put_otm_mid", "bear_put_otm_near"]))]
    for strat in ["bear_put_otm_near", "bear_put_otm_mid"]:
        for dte in ["DTE_15", "DTE_21", "DTE_35"]:
            sub = df_bova[(df_bova["strategy"] == strat) & (df_bova["dte_bucket"] == dte)]
            if sub.empty:
                continue
            for ex in ["D1", "TP100_DEB", "TIME_5DU"]:
                m_real = calc_metrics(sub[f"{ex}_NET_REAL_1k"].to_numpy())
                m_opt = calc_metrics(sub[f"{ex}_MONTAGE_OPT_1k"].to_numpy())
                m_gr = calc_metrics(sub[f"{ex}_GROSS_1k"].to_numpy())
                yrs = {
                    y: round(float(sub.loc[sub["year"] == y, f"{ex}_NET_REAL_1k"].sum()), 1)
                    for y in (2023, 2024, 2025, 2026)
                }
                rec = {
                    "strategy": strat,
                    "dte": dte,
                    "exit": ex,
                    "trades": m_real["trades"],
                    "avg_rr": round(float(sub["rr_ratio"].mean()), 2),
                    "wr_real": m_real["win_rate"],
                    "pf_opt": m_opt["pf"],
                    "pf_gross": m_gr["pf"],
                    "pf_real": m_real["pf"],
                    "pnl_real_1k": m_real["pnl_1k"],
                    **{f"y{k}": v for k, v in yrs.items()},
                }
                bova_rows.append(rec)
                print(
                    f"BOVA11 {strat:<18} {dte:<6} {ex:<9} n={m_real['trades']:3d} R/R={rec['avg_rr']:.2f} "
                    f"WR={m_real['win_rate']:4.1f}% | OPT={m_opt['pf']:.2f} GR={m_gr['pf']:.2f} REAL={m_real['pf']:.2f} "
                    f"| PnL={m_real['pnl_1k']:>+8.1f} | 23:{yrs[2023]:+.0f} 24:{yrs[2024]:+.0f} 25:{yrs[2025]:+.0f} 26:{yrs[2026]:+.0f}"
                )

    # 4. Walk-Forward Grid Oficial (NET_REAL) e Diagnóstico (MONTAGE_OPT -10%)
    df_wf_real = evaluate_wf_grid(df, regime="NET_REAL")
    passed_real = df_wf_real[df_wf_real["passed_wf"]] if not df_wf_real.empty else pd.DataFrame()
    print(f"\n--- 4) WALK-FORWARD ESTRITO (NET_REAL): {len(passed_real)} APROVADOS / {len(df_wf_real)} testados ---")
    if not passed_real.empty:
        for _, r in passed_real.head(15).iterrows():
            print(
                f"  [PASS] {r['strategy']} | {r['dte']} | {r['pattern']} | {r['scope']} | {r['exit']} "
                f"| N={r['all_n']} WR={r['all_wr']}% R/R={r['avg_rr']} | TR={r['tr_pf']} VA25={r['va_pf']} "
                f"OO26={r['oo_pf']} OOS2Y={r['oos2y_pf']} (Stress={r['oos2y_stress_pf']}, p={r['oos2y_boot_p']}) | PosY={r['pos_years']}/4"
            )
    else:
        print("  Nenhum candidato OTM passou em TODOS os gates estritos em NET_REAL.")

    print("\n--- TOP 10 MAIS PRÓXIMOS EM NET_REAL (ordenados por OOS 25+26 PF) ---")
    if not df_wf_real.empty:
        top10_real = df_wf_real.sort_values(["oos2y_pf", "tr_pf", "all_pf"], ascending=False).head(10)
        for _, r in top10_real.iterrows():
            print(
                f"  {r['strategy']:<19} {r['dte']:<12} {r['pattern']:<14} {r['scope']:<7} {r['exit']:<10} "
                f"n={r['all_n']:3d} WR={r['all_wr']:4.1f}% TR={r['tr_pf']:.2f} VA25={r['va_pf']:.2f} OO26={r['oo_pf']:.2f} "
                f"OOS2Y={r['oos2y_pf']:.2f} (p={r['oos2y_boot_p']:.3f}) | FAILS: {r['fail_reasons'] or 'NONE'}"
            )

    df_wf_opt = evaluate_wf_grid(df, regime="MONTAGE_OPT")
    passed_opt = df_wf_opt[df_wf_opt["passed_wf"]] if not df_wf_opt.empty else pd.DataFrame()
    print(f"\n--- 5) DIAGNÓSTICO GANHAR NA MONTAGEM (MONTAGE_OPT -10% no débito): {len(passed_opt)} APROVADOS ---")
    if not passed_opt.empty:
        for _, r in passed_opt.head(10).iterrows():
            print(
                f"  [OPT-10 PASS] {r['strategy']} | {r['dte']} | {r['pattern']} | {r['scope']} | {r['exit']} "
                f"| N={r['all_n']} WR={r['all_wr']}% R/R={r['avg_rr']} | TR={r['tr_pf']} VA25={r['va_pf']} "
                f"OO26={r['oo_pf']} OOS2Y={r['oos2y_pf']} (p={r['oos2y_boot_p']}) | PosY={r['pos_years']}/4"
            )

    summary = {
        "total_trades": int(len(df)),
        "symbols": sorted(df["symbol"].unique().tolist()),
        "years": [int(y) for y in sorted(df["year"].unique().tolist())],
        "strat_dte_map": strat_dte_rows,
        "exit_comparison_high_px": exit_comp,
        "bova11_spotlight": bova_rows,
        "wf_net_real_passed_count": int(len(passed_real)),
        "wf_net_real_passed": passed_real.head(20).to_dict(orient="records"),
        "wf_net_real_top10_oos2y": (
            df_wf_real.sort_values(["oos2y_pf", "tr_pf", "all_pf"], ascending=False).head(10).to_dict(orient="records")
            if not df_wf_real.empty
            else []
        ),
        "wf_montage_opt_passed_count": int(len(passed_opt)),
        "wf_montage_opt_passed": passed_opt.head(15).to_dict(orient="records"),
    }
    return summary


def main():
    t0 = time.time()
    os.makedirs(REPORTS_DIR, exist_ok=True)
    all_rows: list[dict] = []
    symbols = list(ASSETS_META.keys())

    with ProcessPoolExecutor(max_workers=5) as ex:
        futs = {ex.submit(process_symbol, sym): sym for sym in symbols}
        for fut in as_completed(futs):
            sym = futs[fut]
            res = fut.result()
            all_rows.extend(res)
            print(f"[OTM-BT] {sym:6s}: {len(res):5d} trades simulados ({time.time()-t0:.1f}s)", flush=True)

    df = pd.DataFrame(all_rows).sort_values(["entry_date", "symbol", "dte_bucket", "strategy"]).reset_index(drop=True)
    df.to_pickle(TRADES_OUT_PKL)
    print(f"[OTM-BT] Salvo {len(df)} trades em {TRADES_OUT_PKL} ({time.time()-t0:.1f}s)", flush=True)

    summary = analyze_and_print(df)
    with open(SUMMARY_OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)
    print(f"\n[OTM-BT] Resumo JSON salvo em {SUMMARY_OUT_JSON}", flush=True)


if __name__ == "__main__":
    main()
