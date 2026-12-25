# -*- coding: utf-8 -*-
"""
research/bt_terf_petr4_4y.py
============================
Backtest causal de 4 anos (2023-01-02 a 2026-12-11) do modelo TERF
(Trava Estruturada de Renda Fixa / Collar Calendário: +1 PETR4 + 1 Put Longa ~165d - 1 Call Curta ~35d)
sobre dados oficiais COTAHIST da B3, comparado contra CDI/Selic, Buy & Hold PETR4 (c/ dividendos)
e Lançamento Coberto puro (+5% OTM).

Saídas geradas:
  - data/reports/bt_terf_petr4_4y_cycles.csv
  - data/reports/bt_terf_petr4_4y_summary.json
  - data/reports/bt_terf_petr4_4y_equity.png
"""

from __future__ import annotations

import json
import math
import os
import sys
from bisect import bisect_right
from dataclasses import dataclass
from datetime import date
from typing import Optional

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
import numpy as np
import pandas as pd

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.b3_options_strategy_radar import (
    TRADING_DAYS_YEAR,
    bs_greeks,
    business_days_between,
    implied_vol_bs,
    is_monthly_expiry,
)

BATTERY_DIR = os.path.join(PROJECT_ROOT, "data", "cotahist", "battery_4y")
REPORTS_DIR = os.path.join(PROJECT_ROOT, "data", "reports")
OUT_CYCLES_CSV = os.path.join(REPORTS_DIR, "bt_terf_petr4_4y_cycles.csv")
OUT_SUMMARY_JSON = os.path.join(REPORTS_DIR, "bt_terf_petr4_4y_summary.json")
OUT_EQUITY_PNG = os.path.join(REPORTS_DIR, "bt_terf_petr4_4y_equity.png")

SELIC_SCHEDULE: list[tuple[str, float]] = [
    ("2000-01-01", 0.1365),
    ("2023-08-03", 0.1315),
    ("2023-09-21", 0.1265),
    ("2023-11-02", 0.1215),
    ("2023-12-14", 0.1165),
    ("2024-02-01", 0.1115),
    ("2024-03-21", 0.1065),
    ("2024-05-09", 0.1040),
    ("2024-09-19", 0.1065),
    ("2024-11-07", 0.1115),
    ("2024-12-12", 0.1215),
    ("2025-01-30", 0.1315),
    ("2025-03-20", 0.1415),
    ("2025-05-08", 0.1465),
    ("2025-06-19", 0.1475),
]
_SELIC_DATES = [x[0] for x in SELIC_SCHEDULE]


def selic_rate(d_str: str) -> float:
    idx = bisect_right(_SELIC_DATES, d_str) - 1
    return SELIC_SCHEDULE[max(0, idx)][1]


@dataclass
class OptionPos:
    ticker: str
    typ: str  # "CE" or "PE"
    expiry: str
    entry_date: str
    entry_strike: float
    entry_price: float
    iv_ratio: float


@dataclass
class MarketContext:
    dates: list[str]
    date_obj: dict[str, date]
    spot_map: dict[str, float]
    opts_by_date: dict[str, pd.DataFrame]
    ticker_day_lookup: dict[tuple[str, str], tuple[float, float]]  # (date, ticker) -> (close, strike)
    div_map: dict[str, float]
    div_dates_sorted: list[str]
    div_cum_prefix: list[float]
    monthly_exps: list[str]
    monthly_exp_set: set[str]
    roll_dates: list[str]
    roll_date_set: set[str]
    atm_iv_map: dict[str, float]


def _parse_date(s: str) -> date:
    y, m, d = s.split("-")
    return date(int(y), int(m), int(d))


def build_market_context() -> MarketContext:
    opts = pd.read_pickle(os.path.join(BATTERY_DIR, "PETR4_opts_4y.pkl"))
    spot = pd.read_pickle(os.path.join(BATTERY_DIR, "PETR4_spot_4y.pkl"))
    spot = spot.sort_values("date").reset_index(drop=True)

    dates = spot["date"].tolist()
    date_obj = {d: _parse_date(d) for d in dates}
    spot_map = dict(zip(dates, spot["close"].astype(float).tolist()))
    date_idx = {d: i for i, d in enumerate(dates)}

    # Reconstruct ex-dividend/JCP dates from consecutive-day strike drops on same option ticker
    opts_s = opts.sort_values(["ticker", "date"]).copy()
    opts_s["prev_strike"] = opts_s.groupby("ticker")["strike"].shift(1)
    opts_s["prev_date"] = opts_s.groupby("ticker")["date"].shift(1)
    opts_s["d_strike"] = opts_s["strike"] - opts_s["prev_strike"]
    opts_s["gap"] = opts_s["date"].map(date_idx) - opts_s["prev_date"].map(date_idx)
    adj_drops = opts_s[(opts_s["gap"] == 1) & (opts_s["d_strike"] < -0.005)]

    div_grp = adj_drops.groupby("date").agg(
        n_tickers=("ticker", "nunique"),
        med_div=("d_strike", lambda x: round(float(-np.median(x)), 4)),
    ).reset_index()
    div_grp = div_grp[div_grp["n_tickers"] >= 5].sort_values("date")
    div_map: dict[str, float] = dict(zip(div_grp["date"], div_grp["med_div"]))

    div_dates_sorted = sorted(div_map.keys())
    div_cum_prefix = [0.0]
    acc = 0.0
    for d in div_dates_sorted:
        acc += div_map[d]
        div_cum_prefix.append(acc)

    # Monthly expiries & entry roll dates (day 0 + 1st trading day after each monthly expiry)
    exps = sorted(opts["expiry"].unique())
    monthly_exps = [e for e in exps if is_monthly_expiry(_parse_date(e))]
    monthly_exp_set = set(monthly_exps)

    roll_dates = [dates[0]]
    for e in monthly_exps:
        idx = bisect_right(dates, e)
        if idx < len(dates) and dates[idx] not in roll_dates:
            roll_dates.append(dates[idx])
    roll_dates = sorted(roll_dates)
    roll_date_set = set(roll_dates)

    # Fast lookups per date and (date, ticker)
    opts_by_date: dict[str, pd.DataFrame] = {}
    for d, g in opts.groupby("date", sort=False):
        g = g.copy()
        d_dt = date_obj[d]
        exp_dt = pd.to_datetime(g["expiry"])
        g["dte_cal"] = (exp_dt - pd.Timestamp(d_dt)).dt.days
        opts_by_date[d] = g

    ticker_day_lookup: dict[tuple[str, str], tuple[float, float]] = {}
    for row in opts[["date", "ticker", "close", "strike"]].itertuples(index=False):
        ticker_day_lookup[(row.date, row.ticker)] = (float(row.close), float(row.strike))

    # Causal daily short-term ATM IV
    atm_iv_map: dict[str, float] = {}
    prev_iv = 35.0
    for d in dates:
        s = spot_map[d]
        r_d = selic_rate(d)
        df = opts_by_date.get(d)
        ivs: list[float] = []
        if df is not None:
            sub = df[
                df["dte_cal"].between(15, 48)
                & ((df["qty"] >= 1000) | (df["totneg"] >= 3))
                & (df["close"] > 0.05)
            ]
            if not sub.empty:
                for typ, is_c in (("CE", True), ("PE", False)):
                    sub_t = sub[sub["typ"] == typ]
                    if not sub_t.empty:
                        row = sub_t.iloc[(sub_t["strike"] - s).abs().argmin()]
                        t_y = max(business_days_between(date_obj[d], _parse_date(row["expiry"])), 1) / TRADING_DAYS_YEAR
                        iv = implied_vol_bs(float(row["close"]), s, float(row["strike"]), t_y, is_c, r=r_d)
                        if 10.0 <= iv <= 120.0:
                            ivs.append(iv)
        if ivs:
            prev_iv = float(np.mean(ivs))
        atm_iv_map[d] = prev_iv

    return MarketContext(
        dates=dates,
        date_obj=date_obj,
        spot_map=spot_map,
        opts_by_date=opts_by_date,
        ticker_day_lookup=ticker_day_lookup,
        div_map=div_map,
        div_dates_sorted=div_dates_sorted,
        div_cum_prefix=div_cum_prefix,
        monthly_exps=monthly_exps,
        monthly_exp_set=monthly_exp_set,
        roll_dates=roll_dates,
        roll_date_set=roll_date_set,
        atm_iv_map=atm_iv_map,
    )


def cum_div_between(ctx: MarketContext, d_start: str, d_end: str) -> float:
    """Total dividends/JCP with ex-date strictly after d_start and <= d_end."""
    if d_end <= d_start or not ctx.div_dates_sorted:
        return 0.0
    i_start = bisect_right(ctx.div_dates_sorted, d_start)
    i_end = bisect_right(ctx.div_dates_sorted, d_end)
    return max(0.0, ctx.div_cum_prefix[i_end] - ctx.div_cum_prefix[i_start])


def effective_strike(ctx: MarketContext, pos: OptionPos, d: str) -> float:
    hit = ctx.ticker_day_lookup.get((d, pos.ticker))
    if hit is not None:
        return hit[1]
    return max(0.01, pos.entry_strike - cum_div_between(ctx, pos.entry_date, d))


def price_option_on_date(ctx: MarketContext, pos: OptionPos, d: str) -> tuple[float, float, str]:
    """Return (option_price, effective_strike, source) with source in {'INTRINSIC', 'REAL', 'BS_FALLBACK'}."""
    spot = ctx.spot_map[d]
    adj_k = effective_strike(ctx, pos, d)
    is_call = pos.typ == "CE"
    intrinsic = max(0.0, spot - adj_k) if is_call else max(0.0, adj_k - spot)

    if d >= pos.expiry:
        return intrinsic, adj_k, "INTRINSIC"

    hit = ctx.ticker_day_lookup.get((d, pos.ticker))
    if hit is not None and hit[0] > 0.0:
        return max(hit[0], intrinsic), adj_k, "REAL"

    t_rem = max(business_days_between(ctx.date_obj[d], _parse_date(pos.expiry)), 1) / TRADING_DAYS_YEAR
    iv_est = float(np.clip(ctx.atm_iv_map[d] * pos.iv_ratio, 15.0, 120.0))
    bs_p = bs_greeks(spot, adj_k, t_rem, iv_est, pos.typ, r=selic_rate(d))["bs_price"]
    return max(bs_p, intrinsic), adj_k, "BS_FALLBACK"


def pick_short_call(ctx: MarketContext, d: str, call_otm_pct: float = 0.05) -> Optional[OptionPos]:
    df = ctx.opts_by_date.get(d)
    if df is None:
        return None
    s = ctx.spot_map[d]
    sub = df[
        (df["typ"] == "CE")
        & df["expiry"].isin(ctx.monthly_exp_set)
        & df["dte_cal"].between(20, 48)
        & ((df["qty"] >= 1000) | (df["totneg"] >= 3))
        & (df["close"] > 0.01)
    ]
    if sub.empty:
        return None
    exps = sub["expiry"].unique().tolist()
    # Target expiry closest to 35 cal days
    exp_dte = {e: abs(int(sub.loc[sub["expiry"] == e, "dte_cal"].iloc[0]) - 35) for e in exps}
    best_exp = min(exps, key=lambda e: (exp_dte[e], e))
    pool = sub[sub["expiry"] == best_exp]
    target_k = s * (1.0 + call_otm_pct)
    row = pool.iloc[(pool["strike"] - target_k).abs().argmin()]

    t_y = max(business_days_between(ctx.date_obj[d], _parse_date(best_exp)), 1) / TRADING_DAYS_YEAR
    iv = implied_vol_bs(float(row["close"]), s, float(row["strike"]), t_y, True, r=selic_rate(d))
    atm = ctx.atm_iv_map[d]
    iv_ratio = float(np.clip(iv / atm, 0.70, 1.40)) if (iv > 0.0 and atm > 0.0) else 1.0
    return OptionPos(
        ticker=str(row["ticker"]),
        typ="CE",
        expiry=str(best_exp),
        entry_date=d,
        entry_strike=float(row["strike"]),
        entry_price=float(row["close"]),
        iv_ratio=iv_ratio,
    )


def pick_long_put(ctx: MarketContext, d: str, put_itm_pct: float = 0.025) -> Optional[OptionPos]:
    df = ctx.opts_by_date.get(d)
    if df is None:
        return None
    s = ctx.spot_map[d]
    base = df[
        (df["typ"] == "PE")
        & df["expiry"].isin(ctx.monthly_exp_set)
        & df["dte_cal"].between(120, 220)
        & (df["close"] > 0.05)
    ]
    if base.empty:
        return None
    liq = base[((base["qty"] >= 1000) | (base["totneg"] >= 3)) & ((base["strike"] / s - 1.0).between(-0.04, 0.08))]
    sub = liq if not liq.empty else base

    exps = sub["expiry"].unique().tolist()
    exp_dte = {e: abs(int(sub.loc[sub["expiry"] == e, "dte_cal"].iloc[0]) - 165) for e in exps}
    best_exp = min(exps, key=lambda e: (exp_dte[e], e))
    pool = sub[sub["expiry"] == best_exp]
    target_k = s * (1.0 + put_itm_pct)
    row = pool.iloc[(pool["strike"] - target_k).abs().argmin()]

    t_y = max(business_days_between(ctx.date_obj[d], _parse_date(best_exp)), 1) / TRADING_DAYS_YEAR
    iv = implied_vol_bs(float(row["close"]), s, float(row["strike"]), t_y, False, r=selic_rate(d))
    atm = ctx.atm_iv_map[d]
    iv_ratio = float(np.clip(iv / atm, 0.70, 1.40)) if (iv > 0.0 and atm > 0.0) else 1.0
    return OptionPos(
        ticker=str(row["ticker"]),
        typ="PE",
        expiry=str(best_exp),
        entry_date=d,
        entry_strike=float(row["strike"]),
        entry_price=float(row["close"]),
        iv_ratio=iv_ratio,
    )


# ---------------------------------------------------------------------------
# Cost Model (GROSS / NET_REAL / NET_STRESS)
# ---------------------------------------------------------------------------

def stock_trade_cost(spot: float, cost_level: str) -> float:
    if cost_level == "GROSS":
        return 0.0
    if cost_level == "NET_REAL":
        return 0.0008 * spot
    return 0.0013 * spot


def call_trade_cost(px: float, cost_level: str) -> float:
    if cost_level == "GROSS":
        return 0.0
    if cost_level == "NET_REAL":
        return max(0.01, 0.015 * px) + 0.0006 * px
    return max(0.02, 0.025 * px) + 0.0006 * px


def call_expiry_cost(spot: float, adj_k: float, cost_level: str, is_roll_buyback: bool) -> float:
    if cost_level == "GROSS":
        return 0.0
    intr = max(0.0, spot - adj_k)
    if intr <= 0.0:
        return 0.0
    if is_roll_buyback:
        return call_trade_cost(intr, cost_level)
    return 0.0003 * adj_k


def put_entry_cost(px: float, cost_level: str) -> float:
    if cost_level == "GROSS":
        return 0.0
    if cost_level == "NET_REAL":
        return max(0.02, 0.025 * px) + 0.0006 * px
    return max(0.05, 0.040 * px) + 0.0006 * px


def put_exit_cost(px: float, adj_k: float, source: str, cost_level: str) -> float:
    if cost_level == "GROSS":
        return 0.0
    if source == "INTRINSIC":
        return (0.0003 * adj_k) if px > 0.0 else 0.0
    if source == "REAL":
        if cost_level == "NET_REAL":
            return max(0.03, 0.030 * px) + 0.0006 * px
        return max(0.08, 0.050 * px) + 0.0006 * px
    # BS_FALLBACK extra illiquidity haircut
    if cost_level == "NET_REAL":
        return max(0.05, 0.040 * px) + 0.0006 * px
    return max(0.10, 0.060 * px) + 0.0006 * px


# ---------------------------------------------------------------------------
# Simulation Engine (Daily Mark-to-Market, Compounded from Equity = 1.0)
# ---------------------------------------------------------------------------

def simulate_strategy(
    ctx: MarketContext,
    strategy: str,
    cost_level: str = "NET_REAL",
    put_itm_pct: float = 0.025,
    call_otm_pct: float = 0.050,
    div_tax_drag: float = 0.0,
) -> tuple[pd.Series, pd.DataFrame]:
    """
    Simulate one strategy across all 985 trading days starting at equity = 1.0.
    Returns (daily_equity_series, cycles_dataframe).
    """
    dates = ctx.dates
    last_date = dates[-1]
    equities: list[float] = []
    cycles: list[dict] = []

    if strategy == "CDI_SELIC":
        eq = 1.0
        for i, d in enumerate(dates):
            if i > 0:
                eq *= (1.0 + selic_rate(dates[i - 1])) ** (1.0 / TRADING_DAYS_YEAR)
            equities.append(eq)
        return pd.Series(equities, index=dates, name=strategy), pd.DataFrame()

    if strategy == "BH_PETR4":
        s0 = ctx.spot_map[dates[0]]
        n_shares = 1.0 / (s0 + stock_trade_cost(s0, cost_level))
        for i, d in enumerate(dates):
            s = ctx.spot_map[d]
            if i > 0 and d in ctx.div_map:
                div_cash = n_shares * ctx.div_map[d] * (1.0 - div_tax_drag)
                n_shares += div_cash / (s + stock_trade_cost(s, cost_level))
            eq = n_shares * s - n_shares * stock_trade_cost(s, cost_level) if d == last_date else n_shares * s
            equities.append(eq)
        return pd.Series(equities, index=dates, name=strategy), pd.DataFrame()

    # Portfolio state for CC_PETR4 and all TERF modes
    cash = 1.0
    n_units = 0.0
    long_put: Optional[OptionPos] = None
    short_call: Optional[OptionPos] = None

    cycle_meta: dict = {}
    cycle_divs_per_share = 0.0
    cycle_call_rolls = 0
    cycle_start_eq = 1.0

    def _mtm_equity(d: str) -> float:
        eq = cash
        if n_units > 0.0:
            s = ctx.spot_map[d]
            val = n_units * s
            if long_put is not None:
                p_put, _, _ = price_option_on_date(ctx, long_put, d)
                val += n_units * p_put
            if short_call is not None:
                p_call, _, _ = price_option_on_date(ctx, short_call, d)
                val -= n_units * p_call
            eq += val
        return eq

    def _net_liquidation_equity(d: str) -> tuple[float, str, float, str]:
        """Compute exact equity if closing all open legs at close of date d."""
        s = ctx.spot_map[d]
        c_stk = stock_trade_cost(s, cost_level)
        unit_net = s - c_stk
        put_src = "NONE"
        put_px = 0.0
        call_src = "NONE"
        if long_put is not None:
            p_put, adj_pk, put_src = price_option_on_date(ctx, long_put, d)
            c_put = put_exit_cost(p_put, adj_pk, put_src, cost_level)
            unit_net += (p_put - c_put)
            put_px = p_put
        if short_call is not None:
            p_call, adj_ck, call_src = price_option_on_date(ctx, short_call, d)
            if d >= short_call.expiry:
                c_call = call_expiry_cost(s, adj_ck, cost_level, is_roll_buyback=False)
            else:
                c_call = call_trade_cost(p_call, cost_level)
            unit_net -= (p_call + c_call)
        return cash + n_units * unit_net, put_src, put_px, call_src

    def _open_cycle(d: str) -> None:
        nonlocal cash, n_units, long_put, short_call, cycle_meta, cycle_divs_per_share, cycle_call_rolls, cycle_start_eq
        s = ctx.spot_map[d]
        sc = pick_short_call(ctx, d, call_otm_pct=call_otm_pct)
        assert sc is not None, f"Missing short call on {d}"
        lp = None if strategy == "CC_PETR4" else pick_long_put(ctx, d, put_itm_pct=put_itm_pct)
        if strategy != "CC_PETR4":
            assert lp is not None, f"Missing long put on {d}"

        c_stk = stock_trade_cost(s, cost_level)
        c_call = call_trade_cost(sc.entry_price, cost_level)
        unit_out = s + c_stk - sc.entry_price + c_call
        if lp is not None:
            c_put = put_entry_cost(lp.entry_price, cost_level)
            unit_out += lp.entry_price + c_put

        cycle_start_eq = cash
        n_units = cash / unit_out
        cash = 0.0
        long_put = lp
        short_call = sc
        cycle_divs_per_share = 0.0
        cycle_call_rolls = 0
        cycle_meta = {
            "strategy": strategy,
            "cost_level": cost_level,
            "put_itm_pct": put_itm_pct,
            "call_otm_pct": call_otm_pct,
            "entry_date": d,
            "entry_spot": round(s, 4),
            "put_ticker": lp.ticker if lp else "",
            "put_strike_entry": round(lp.entry_strike, 4) if lp else np.nan,
            "put_price_entry": round(lp.entry_price, 4) if lp else np.nan,
            "put_expiry": lp.expiry if lp else "",
            "call_ticker_entry": sc.ticker,
            "call_strike_entry": round(sc.entry_strike, 4),
            "call_price_entry": round(sc.entry_price, 4),
            "call_expiry_first": sc.expiry,
            "start_equity": round(cycle_start_eq, 6),
        }

    def _close_cycle(d: str, reason: str, deliver_call_itm: bool = False) -> None:
        nonlocal cash, n_units, long_put, short_call, cycle_meta
        s = ctx.spot_map[d]
        put_src = "NONE"
        put_exit_px = np.nan
        put_adj_k = np.nan
        call_exit_px = np.nan
        call_adj_k = np.nan

        if deliver_call_itm and short_call is not None:
            # Exercised: deliver shares at adj_call_k, no double stock exit fee
            adj_ck = effective_strike(ctx, short_call, d)
            call_adj_k = adj_ck
            call_exit_px = max(0.0, s - adj_ck)
            ex_fee = 0.0003 * adj_ck if cost_level != "GROSS" else 0.0
            cash += n_units * (adj_ck - ex_fee)
            if long_put is not None:
                p_put, adj_pk, put_src = price_option_on_date(ctx, long_put, d)
                c_put = put_exit_cost(p_put, adj_pk, put_src, cost_level)
                cash += n_units * (p_put - c_put)
                put_exit_px = p_put
                put_adj_k = adj_pk
        else:
            liq_eq, put_src, p_px, _ = _net_liquidation_equity(d)
            if long_put is not None:
                put_exit_px = p_px
                put_adj_k = effective_strike(ctx, long_put, d)
            if short_call is not None:
                p_c, adj_ck, _ = price_option_on_date(ctx, short_call, d)
                call_exit_px = p_c
                call_adj_k = adj_ck
            cash = liq_eq

        end_eq = cash
        cyc_ret = (end_eq / cycle_start_eq - 1.0) * 100.0
        rec = dict(cycle_meta)
        rec.update(
            {
                "exit_date": d,
                "exit_spot": round(s, 4),
                "exit_reason": reason,
                "is_complete": reason != "END_OF_SAMPLE",
                "put_exit_source": put_src,
                "put_strike_exit": round(put_adj_k, 4) if not np.isnan(put_adj_k) else np.nan,
                "put_price_exit": round(put_exit_px, 4) if not np.isnan(put_exit_px) else np.nan,
                "call_strike_exit": round(call_adj_k, 4) if not np.isnan(call_adj_k) else np.nan,
                "call_price_exit": round(call_exit_px, 4) if not np.isnan(call_exit_px) else np.nan,
                "divs_per_share": round(cycle_divs_per_share, 4),
                "call_rolls": cycle_call_rolls,
                "end_equity": round(end_eq, 6),
                "cycle_ret_pct": round(cyc_ret, 4),
                "holding_bdays": business_days_between(ctx.date_obj[cycle_meta["entry_date"]], ctx.date_obj[d]),
            }
        )
        cycles.append(rec)
        n_units = 0.0
        long_put = None
        short_call = None
        cycle_meta = {}

    def _roll_short_call(d: str) -> None:
        nonlocal cash, n_units, short_call, cycle_call_rolls
        assert short_call is not None
        s = ctx.spot_map[d]
        adj_ck = effective_strike(ctx, short_call, d)
        intr = max(0.0, s - adj_ck)
        settle_cost = call_expiry_cost(s, adj_ck, cost_level, is_roll_buyback=True)

        new_sc = pick_short_call(ctx, d, call_otm_pct=call_otm_pct)
        assert new_sc is not None, f"Missing roll short call on {d}"
        new_call_net = new_sc.entry_price - call_trade_cost(new_sc.entry_price, cost_level)

        # Cash flow if keeping n_units intact
        projected_cash = cash - n_units * (intr + settle_cost) + n_units * new_call_net
        if projected_cash >= 0.0:
            cash = projected_cash
        else:
            # Self-financing proportional trim of (Stock + Long Put) + matching fewer new calls
            c_stk = stock_trade_cost(s, cost_level)
            unit_liq_ex_call = s - c_stk
            if long_put is not None:
                p_put, adj_pk, put_src = price_option_on_date(ctx, long_put, d)
                c_put = put_exit_cost(p_put, adj_pk, put_src, cost_level)
                unit_liq_ex_call += (p_put - c_put)
            raise_per_unit = unit_liq_ex_call - new_call_net
            dx = (-projected_cash) / max(raise_per_unit, 1e-6)
            dx = min(dx, n_units * 0.999)
            n_units -= dx
            cash = 0.0

        short_call = new_sc
        cycle_call_rolls += 1

    # Main daily loop
    for i, d in enumerate(dates):
        if i > 0:
            if cash > 0.0:
                cash *= (1.0 + selic_rate(dates[i - 1])) ** (1.0 / TRADING_DAYS_YEAR)
            if n_units > 0.0 and d in ctx.div_map:
                div_ps = ctx.div_map[d] * (1.0 - div_tax_drag)
                cash += n_units * div_ps
                cycle_divs_per_share += div_ps

        s = ctx.spot_map[d]

        if n_units > 0.0:
            if strategy in ("TERF_M1_EXP", "TERF_M1_TP4"):
                assert short_call is not None
                if d == last_date:
                    _close_cycle(d, "END_OF_SAMPLE")
                elif d >= short_call.expiry:
                    adj_ck = effective_strike(ctx, short_call, d)
                    _close_cycle(d, "CALL_EXPIRY_ITM" if s > adj_ck else "CALL_EXPIRY_OTM")
                elif strategy == "TERF_M1_TP4":
                    liq_eq, _, _, _ = _net_liquidation_equity(d)
                    if (liq_eq / cycle_start_eq - 1.0) >= 0.04:
                        _close_cycle(d, "TP_4PCT")

            elif strategy == "TERF_M2_ROLL":
                assert long_put is not None and short_call is not None
                if d == last_date:
                    _close_cycle(d, "END_OF_SAMPLE")
                elif d >= long_put.expiry:
                    _close_cycle(d, "PUT_EXPIRY")
                elif d >= short_call.expiry:
                    _roll_short_call(d)

            elif strategy == "TERF_M2_EXER_RESET":
                assert long_put is not None and short_call is not None
                if d == last_date:
                    _close_cycle(d, "END_OF_SAMPLE")
                elif d >= long_put.expiry:
                    _close_cycle(d, "PUT_EXPIRY")
                elif d >= short_call.expiry:
                    adj_ck = effective_strike(ctx, short_call, d)
                    if s > adj_ck:
                        _close_cycle(d, "EXER_RESET", deliver_call_itm=True)
                    else:
                        _roll_short_call(d)

            elif strategy == "CC_PETR4":
                assert short_call is not None
                if d == last_date:
                    _close_cycle(d, "END_OF_SAMPLE")
                elif d >= short_call.expiry:
                    _roll_short_call(d)
                    # Reinvest excess dividend/premium cash into more shares on roll
                    if cash > 1e-6:
                        c_stk = stock_trade_cost(s, cost_level)
                        # Also sell matching calls? Reinvesting cash cleanly into whole CC units:
                        sc_now = short_call
                        c_call = call_trade_cost(sc_now.entry_price, cost_level)
                        unit_add = s + c_stk - sc_now.entry_price + c_call
                        if unit_add > 0:
                            n_units += cash / unit_add
                            cash = 0.0

        # Entry check (never enter on very last day of sample)
        if n_units == 0.0 and d != last_date:
            if strategy == "CC_PETR4" and d == dates[0]:
                _open_cycle(d)
            elif strategy != "CC_PETR4" and d in ctx.roll_date_set:
                _open_cycle(d)

        # Record EOD mark-to-market equity
        eq_today = cash if (d == last_date and n_units == 0.0) else _mtm_equity(d)
        equities.append(eq_today)

    return pd.Series(equities, index=dates, name=strategy), pd.DataFrame(cycles)


# ---------------------------------------------------------------------------
# Performance & Walk-Forward Metrics
# ---------------------------------------------------------------------------

def compute_window_metrics(
    eq: pd.Series,
    cdi_eq: pd.Series,
    start_d: str,
    end_d: str,
) -> dict:
    sub = eq.loc[(eq.index >= start_d) & (eq.index <= end_d)]
    cdi_sub = cdi_eq.loc[sub.index]
    if len(sub) < 2:
        return {}
    # Normalize relative to day BEFORE start_d (or initial capital 1.0 on Day 0) so year returns chain seamlessly
    prev_idx = eq.index.get_loc(sub.index[0]) - 1
    base_eq = float(eq.iloc[prev_idx]) if prev_idx >= 0 else 1.0
    base_cdi = float(cdi_eq.iloc[prev_idx]) if prev_idx >= 0 else 1.0

    rel = pd.concat([pd.Series([base_eq]), sub.reset_index(drop=True)], ignore_index=True) / base_eq
    cdi_rel = pd.concat([pd.Series([base_cdi]), cdi_sub.reset_index(drop=True)], ignore_index=True) / base_cdi

    tot_ret = (float(rel.iloc[-1]) - 1.0) * 100.0
    cdi_ret = (float(cdi_rel.iloc[-1]) - 1.0) * 100.0
    n_days = len(rel) - 1
    years = n_days / TRADING_DAYS_YEAR
    cagr = ((float(rel.iloc[-1]) ** (1.0 / years)) - 1.0) * 100.0 if years > 0 else 0.0

    daily_r = rel.pct_change().dropna()
    cdi_r = cdi_rel.pct_change().dropna()
    excess_r = daily_r - cdi_r
    ann_vol = float(daily_r.std(ddof=1) * math.sqrt(TRADING_DAYS_YEAR) * 100.0) if len(daily_r) > 1 else 0.0
    ex_std = float(excess_r.std(ddof=1))
    sharpe_cdi = float(excess_r.mean() / ex_std * math.sqrt(TRADING_DAYS_YEAR)) if ex_std > 1e-12 else 0.0

    dd = (rel / rel.cummax() - 1.0) * 100.0
    max_dd = float(dd.min())
    calmar = (cagr / abs(max_dd)) if max_dd < -1e-6 else 0.0

    return {
        "total_ret_pct": round(tot_ret, 2),
        "cdi_ret_pct": round(cdi_ret, 2),
        "excess_vs_cdi_pp": round(tot_ret - cdi_ret, 2),
        "cagr_pct": round(cagr, 2),
        "max_dd_pct": round(max_dd, 2),
        "ann_vol_pct": round(ann_vol, 2),
        "sharpe_vs_cdi": round(sharpe_cdi, 2),
        "calmar": round(calmar, 2),
    }


def compute_cycle_stats(cdf: pd.DataFrame) -> dict:
    if cdf.empty:
        return {}
    comp = cdf[cdf["is_complete"]] if "is_complete" in cdf.columns else cdf
    rets = cdf["cycle_ret_pct"].astype(float)
    pos = rets[rets > 0].sum()
    neg = -rets[rets < 0].sum()
    pf = float(pos / neg) if neg > 1e-9 else (99.0 if pos > 0 else 0.0)

    def _src_share(df: pd.DataFrame) -> dict:
        if df.empty:
            return {"REAL": 0.0, "BS_FALLBACK": 0.0, "INTRINSIC": 0.0}
        vc = df["put_exit_source"].value_counts(normalize=True) * 100.0
        return {k: round(float(vc.get(k, 0.0)), 1) for k in ("REAL", "BS_FALLBACK", "INTRINSIC")}

    all_src = _src_share(cdf)
    comp_src = _src_share(comp)
    return {
        "n_cycles": int(len(cdf)),
        "n_completed": int(len(comp)),
        "win_rate_pct": round(float((rets > 0).mean() * 100.0), 1),
        "avg_cycle_ret_pct": round(float(rets.mean()), 2),
        "med_cycle_ret_pct": round(float(rets.median()), 2),
        "min_cycle_ret_pct": round(float(rets.min()), 2),
        "max_cycle_ret_pct": round(float(rets.max()), 2),
        "pf_cycles": round(pf, 2),
        "total_divs_credited_ps": round(float(cdf["divs_per_share"].sum()), 2),
        "pct_put_exits_real": all_src["REAL"],
        "pct_put_exits_bs": all_src["BS_FALLBACK"],
        "pct_put_exits_intrinsic": all_src["INTRINSIC"],
        "completed_pct_put_intrinsic": comp_src["INTRINSIC"],
        "completed_pct_put_real": comp_src["REAL"],
        "completed_pct_put_bs": comp_src["BS_FALLBACK"],
    }


def compute_crash_window(curves: dict[str, pd.Series], start_w: str = "2024-01-01", end_w: str = "2025-12-31") -> dict:
    bh = curves["BH_PETR4"]
    sub = bh.loc[(bh.index >= start_w) & (bh.index <= end_w)]
    roll_max = sub.cummax()
    dd = sub / roll_max - 1.0
    trough_d = str(dd.idxmin())
    peak_d = str(sub.loc[:trough_d].idxmax())
    out = {"peak_date": peak_d, "trough_date": trough_d, "strategies": {}}
    for name, s in curves.items():
        r = (float(s.loc[trough_d]) / float(s.loc[peak_d]) - 1.0) * 100.0
        out["strategies"][name] = round(r, 2)
    return out


# ---------------------------------------------------------------------------
# Plotting (3-Panel Institutional Chart)
# ---------------------------------------------------------------------------

def plot_equity_chart(
    curves_net_real: dict[str, pd.Series],
    yearly_table: dict[str, dict[str, float]],
    out_path: str,
) -> None:
    plt.style.use("dark_background")
    fig = plt.figure(figsize=(14, 10.5), facecolor="#0d131a")
    gs = fig.add_gridspec(3, 1, height_ratios=[2.2, 1.1, 1.2], hspace=0.30)

    palette = {
        "TERF_M2_ROLL": ("#38bdf8", "-", 2.3, "TERF M2 Roll (~6m, Put Intrínseca)"),
        "TERF_M1_EXP": ("#2dd4bf", "-", 1.9, "TERF M1 Exp (~35d)"),
        "TERF_M1_TP4": ("#a78bfa", "--", 1.7, "TERF M1 TP +4%"),
        "CC_PETR4": ("#f59e0b", "-.", 1.7, "Covered Call +5% (s/ Put)"),
        "BH_PETR4": ("#fb7185", "-", 1.6, "Buy & Hold PETR4 (c/ Div)"),
        "CDI_SELIC": ("#94a3b8", ":", 1.8, "CDI / Selic"),
    }
    order = ["TERF_M2_ROLL", "TERF_M1_EXP", "TERF_M1_TP4", "CC_PETR4", "BH_PETR4", "CDI_SELIC"]
    dt_idx = pd.to_datetime(curves_net_real["CDI_SELIC"].index)

    # Panel 1: Equity Curves (Base 100)
    ax1 = fig.add_subplot(gs[0])
    ax1.set_facecolor("#111923")
    for k in order:
        c, ls, lw, lbl = palette[k]
        vals = curves_net_real[k].values * 100.0
        ax1.plot(dt_idx, vals, color=c, linestyle=ls, linewidth=lw, label=f"{lbl} ({vals[-1]-100:+.1f}%)")
    ax1.set_title("PETR4 TERF (EverHedge) vs Benchmarks — Base 100 (NET_REAL, 2023–2026)", fontsize=13, fontweight="bold", color="#e2e8f0", pad=10)
    ax1.set_ylabel("Patrimônio (Base 100)", color="#cbd5e1")
    ax1.grid(color="#1e293b", linestyle="--", linewidth=0.6)
    ax1.legend(loc="upper left", frameon=True, facecolor="#0d131a", edgecolor="#334155", fontsize=9, ncol=2)
    ax1.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))

    # Panel 2: Drawdowns (%)
    ax2 = fig.add_subplot(gs[1], sharex=ax1)
    ax2.set_facecolor("#111923")
    for k in order:
        if k == "CDI_SELIC":
            continue
        c, ls, lw, lbl = palette[k]
        s = curves_net_real[k]
        dd = (s / s.cummax() - 1.0).values * 100.0
        ax2.plot(dt_idx, dd, color=c, linestyle=ls, linewidth=lw * 0.9, label=f"{k} (Min {dd.min():.1f}%)")
    ax2.set_title("Drawdown Diário Mark-to-Market (%)", fontsize=11, fontweight="bold", color="#e2e8f0", pad=6)
    ax2.set_ylabel("Drawdown (%)", color="#cbd5e1")
    ax2.grid(color="#1e293b", linestyle="--", linewidth=0.6)
    ax2.legend(loc="lower left", frameon=True, facecolor="#0d131a", edgecolor="#334155", fontsize=8.5, ncol=3)
    ax2.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))

    # Panel 3: Yearly Returns Bar Chart
    ax3 = fig.add_subplot(gs[2])
    ax3.set_facecolor("#111923")
    years = ["2023", "2024", "2025", "2026"]
    x = np.arange(len(years))
    w = 0.13
    for j, k in enumerate(order):
        c, _, _, _ = palette[k]
        vals = [yearly_table[k][y] for y in years]
        bars = ax3.bar(x + (j - (len(order) - 1) / 2.0) * w, vals, width=w, color=c, alpha=0.9, label=k)
        for b, v in zip(bars, vals):
            va = "bottom" if v >= 0 else "top"
            offset = 1.0 if v >= 0 else -1.5
            ax3.text(b.get_x() + b.get_width() / 2.0, v + offset, f"{v:.0f}%", ha="center", va=va, fontsize=7.2, color="#e2e8f0")
    ax3.axhline(0, color="#475569", linewidth=0.9)
    ax3.set_xticks(x)
    ax3.set_xticklabels(years, fontsize=10, color="#e2e8f0")
    ax3.set_title("Retorno Anual Composto (%) — NET_REAL", fontsize=11, fontweight="bold", color="#e2e8f0", pad=6)
    ax3.set_ylabel("Retorno (%)", color="#cbd5e1")
    ax3.grid(axis="y", color="#1e293b", linestyle="--", linewidth=0.6)
    ax3.legend(loc="upper right", frameon=True, facecolor="#0d131a", edgecolor="#334155", fontsize=8.5, ncol=3)

    fig.savefig(out_path, dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)


# ---------------------------------------------------------------------------
# Main Runner
# ---------------------------------------------------------------------------

def main() -> None:
    os.makedirs(REPORTS_DIR, exist_ok=True)
    ctx = build_market_context()

    print(f"PETR4 Spot Dates: {ctx.dates[0]} -> {ctx.dates[-1]} ({len(ctx.dates)} pregoes)")
    print(f"Reconstructed Ex-Div Events: {len(ctx.div_map)}, Total Div/Share: R$ {sum(ctx.div_map.values()):.4f}")
    assert len(ctx.div_map) == 18, f"Expected 18 ex-div events, got {len(ctx.div_map)}"
    assert abs(sum(ctx.div_map.values()) - 21.11) < 0.05, f"Unexpected dividend sum: {sum(ctx.div_map.values())}"

    core_strategies = [
        "CDI_SELIC",
        "BH_PETR4",
        "CC_PETR4",
        "TERF_M1_EXP",
        "TERF_M1_TP4",
        "TERF_M2_ROLL",
        "TERF_M2_EXER_RESET",
    ]
    cost_levels = ["GROSS", "NET_REAL", "NET_STRESS"]
    windows = {
        "FULL_4Y": ("2023-01-02", "2026-12-11"),
        "WF_TRAIN_23_24": ("2023-01-02", "2024-12-31"),
        "WF_VAL_2025": ("2025-01-01", "2025-12-31"),
        "WF_OOS_2026": ("2026-01-01", "2026-12-11"),
        "2023": ("2023-01-02", "2023-12-31"),
        "2024": ("2024-01-01", "2024-12-31"),
        "2025": ("2025-01-01", "2025-12-31"),
        "2026": ("2026-01-01", "2026-12-11"),
    }

    cdi_eq, _ = simulate_strategy(ctx, "CDI_SELIC", "GROSS")

    all_curves: dict[str, dict[str, pd.Series]] = {cl: {} for cl in cost_levels}
    all_cycle_dfs: list[pd.DataFrame] = []
    summary: dict = {
        "data_range": {"start": ctx.dates[0], "end": ctx.dates[-1], "n_days": len(ctx.dates)},
        "dividends": {"n_events": len(ctx.div_map), "total_per_share": round(sum(ctx.div_map.values()), 4), "events": ctx.div_map},
        "strategies": {},
        "strike_sensitivity_net_real": {},
        "div_tax_15pct_net_real": {},
    }

    for cl in cost_levels:
        summary["strategies"][cl] = {}
        for strat in core_strategies:
            if strat == "CDI_SELIC":
                eq, cdf = cdi_eq, pd.DataFrame()
            else:
                eq, cdf = simulate_strategy(ctx, strat, cost_level=cl, put_itm_pct=0.025, call_otm_pct=0.050, div_tax_drag=0.0)
            assert not eq.isna().any() and np.isfinite(eq.values).all(), f"NaN/Inf in {strat}/{cl}"
            all_curves[cl][strat] = eq
            if not cdf.empty:
                cdf["tag"] = f"CORE_{strat}_{cl}"
                all_cycle_dfs.append(cdf)
                # Sanity check against catastrophic data glitches
                if strat.startswith("TERF_M1"):
                    max_abs = float(cdf["cycle_ret_pct"].abs().max())
                    assert max_abs < 40.0, f"Anomalous M1 cycle return {max_abs}% in {strat}/{cl}"

            strat_res = {w_name: compute_window_metrics(eq, cdi_eq, w0, w1) for w_name, (w0, w1) in windows.items()}
            strat_res["cycles"] = compute_cycle_stats(cdf)
            summary["strategies"][cl][strat] = strat_res

    # 2024-2025 and 2026 BH Drawdown Stress Windows (NET_REAL)
    crash_info_2025 = compute_crash_window(all_curves["NET_REAL"], "2024-01-01", "2025-12-31")
    crash_info_2026 = compute_crash_window(all_curves["NET_REAL"], "2026-01-01", "2026-12-11")
    summary["crash_window_2024_2025_net_real"] = crash_info_2025
    summary["crash_window_2026_net_real"] = crash_info_2026

    # Strike sensitivity grid (NET_REAL for TERF_M1_EXP and TERF_M2_ROLL)
    strike_grid = [
        ("P+2.5_C+5.0", 0.025, 0.050),
        ("P+0.0_C+5.0", 0.000, 0.050),
        ("P+2.5_C+2.5", 0.025, 0.025),
        ("P-2.5_C+5.0", -0.025, 0.050),
    ]
    for label, p_itm, c_otm in strike_grid:
        summary["strike_sensitivity_net_real"][label] = {}
        for strat in ("TERF_M1_EXP", "TERF_M2_ROLL"):
            eq, cdf = simulate_strategy(ctx, strat, cost_level="NET_REAL", put_itm_pct=p_itm, call_otm_pct=c_otm, div_tax_drag=0.0)
            res = {w_name: compute_window_metrics(eq, cdi_eq, w0, w1) for w_name, (w0, w1) in windows.items()}
            res["cycles"] = compute_cycle_stats(cdf)
            summary["strike_sensitivity_net_real"][label][strat] = res

    # Conservative 15% Dividend/JCP Tax Drag check under NET_REAL
    for strat in ("BH_PETR4", "CC_PETR4", "TERF_M1_EXP", "TERF_M1_TP4", "TERF_M2_ROLL", "TERF_M2_EXER_RESET"):
        eq, cdf = simulate_strategy(ctx, strat, cost_level="NET_REAL", put_itm_pct=0.025, call_otm_pct=0.050, div_tax_drag=0.15)
        res = {w_name: compute_window_metrics(eq, cdi_eq, w0, w1) for w_name, (w0, w1) in windows.items()}
        res["cycles"] = compute_cycle_stats(cdf)
        summary["div_tax_15pct_net_real"][strat] = res

    # Save CSV, JSON, PNG
    cycles_all = pd.concat(all_cycle_dfs, ignore_index=True)
    cycles_all.to_csv(OUT_CYCLES_CSV, index=False)

    with open(OUT_SUMMARY_JSON, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)

    yearly_tbl = {
        s: {y: summary["strategies"]["NET_REAL"][s][y]["total_ret_pct"] for y in ("2023", "2024", "2025", "2026")}
        for s in ("TERF_M2_ROLL", "TERF_M1_EXP", "TERF_M1_TP4", "CC_PETR4", "BH_PETR4", "CDI_SELIC")
    }
    plot_equity_chart(all_curves["NET_REAL"], yearly_tbl, OUT_EQUITY_PNG)

    # Console Summary Report
    print("\n=== RESUMO 4 ANOS (2023-2026) — NET_REAL (Video Spec: Put +2.5% / Call +5.0%) ===")
    hdr = f"{'Estrategia':20s} | {'Ret 4A':>8s} | {'CAGR':>7s} | {'vs CDI':>8s} | {'MaxDD':>7s} | {'Vol':>6s} | {'Sharpe':>6s} | {'Calmar':>6s} | {'Ciclos/WR':>11s}"
    print(hdr)
    print("-" * len(hdr))
    for s in core_strategies:
        m = summary["strategies"]["NET_REAL"][s]["FULL_4Y"]
        c = summary["strategies"]["NET_REAL"][s]["cycles"]
        c_str = f"{c['n_cycles']}/{c['win_rate_pct']:.0f}%" if c else "-"
        print(
            f"{s:20s} | {m['total_ret_pct']:+7.2f}% | {m['cagr_pct']:+6.2f}% | {m['excess_vs_cdi_pp']:+7.2f}pp | "
            f"{m['max_dd_pct']:6.2f}% | {m['ann_vol_pct']:5.1f}% | {m['sharpe_vs_cdi']:6.2f} | {m['calmar']:6.2f} | {c_str:>11s}"
        )

    print("\n=== COMPARATIVO DE CUSTOS (RET 4A % / CAGR % / MAX DD %) ===")
    for s in ("BH_PETR4", "CC_PETR4", "TERF_M1_EXP", "TERF_M1_TP4", "TERF_M2_ROLL", "TERF_M2_EXER_RESET"):
        row_parts = []
        for cl in cost_levels:
            m = summary["strategies"][cl][s]["FULL_4Y"]
            row_parts.append(f"{cl}: {m['total_ret_pct']:+.1f}% ({m['cagr_pct']:.1f}% / DD {m['max_dd_pct']:.1f}%)")
        print(f"  {s:19s} -> " + " | ".join(row_parts))

    print("\n=== WALK-FORWARD (NET_REAL: Treino 23-24 | Val 2025 | OOS 2026) ===")
    for s in core_strategies:
        tr = summary["strategies"]["NET_REAL"][s]["WF_TRAIN_23_24"]
        v25 = summary["strategies"]["NET_REAL"][s]["WF_VAL_2025"]
        o26 = summary["strategies"]["NET_REAL"][s]["WF_OOS_2026"]
        print(
            f"  {s:19s} -> 23-24: {tr['total_ret_pct']:+6.2f}% (ex {tr['excess_vs_cdi_pp']:+6.1f}pp, Sh {tr['sharpe_vs_cdi']:+.2f}) | "
            f"2025: {v25['total_ret_pct']:+6.2f}% (ex {v25['excess_vs_cdi_pp']:+6.1f}pp) | "
            f"2026: {o26['total_ret_pct']:+6.2f}% (ex {o26['excess_vs_cdi_pp']:+6.1f}pp)"
        )

    print(f"\n=== PROTECAO NO TOMBO PETR4 2025 ({crash_info_2025['peak_date']} -> {crash_info_2025['trough_date']}) ===")
    for k, v in crash_info_2025["strategies"].items():
        print(f"  {k:20s}: {v:+.2f}%")

    print(f"\n=== PROTECAO NO TOMBO PETR4 2026 ({crash_info_2026['peak_date']} -> {crash_info_2026['trough_date']}) ===")
    for k, v in crash_info_2026["strategies"].items():
        print(f"  {k:20s}: {v:+.2f}%")

    print("\n=== FONTE DE SAIDA DA PUT LONGA (NET_REAL) ===")
    for s in ("TERF_M1_EXP", "TERF_M1_TP4", "TERF_M2_ROLL", "TERF_M2_EXER_RESET"):
        c = summary["strategies"]["NET_REAL"][s]["cycles"]
        print(
            f"  {s:19s}: all(REAL={c['pct_put_exits_real']}%, BS={c['pct_put_exits_bs']}%, INTR={c['pct_put_exits_intrinsic']}%) | "
            f"completed(REAL={c['completed_pct_put_real']}%, BS={c['completed_pct_put_bs']}%, INTR={c['completed_pct_put_intrinsic']}%)"
        )

    print("\n=== SENSIBILIDADE DE STRIKES (NET_REAL, 4A) ===")
    for lbl, d_res in summary["strike_sensitivity_net_real"].items():
        for s in ("TERF_M1_EXP", "TERF_M2_ROLL"):
            m = d_res[s]["FULL_4Y"]
            print(f"  {lbl:12s} | {s:12s}: Ret {m['total_ret_pct']:+6.2f}% | CAGR {m['cagr_pct']:5.2f}% | vsCDI {m['excess_vs_cdi_pp']:+6.2f}pp | DD {m['max_dd_pct']:6.2f}% | Sh {m['sharpe_vs_cdi']:+.2f}")

    print("\n=== SENSIBILIDADE IR 15% SOBRE DIVIDENDOS/JCP (NET_REAL, 4A) ===")
    for s, d_res in summary["div_tax_15pct_net_real"].items():
        m0 = summary["strategies"]["NET_REAL"][s]["FULL_4Y"]
        m15 = d_res["FULL_4Y"]
        print(f"  {s:19s}: Sem IR {m0['total_ret_pct']:+6.2f}% ({m0['cagr_pct']:.2f}%) -> Com IR 15% {m15['total_ret_pct']:+6.2f}% ({m15['cagr_pct']:.2f}%)")

    print(f"\nSaved:\n  {OUT_CYCLES_CSV}\n  {OUT_SUMMARY_JSON}\n  {OUT_EQUITY_PNG}")


if __name__ == "__main__":
    main()
