# -*- coding: utf-8 -*-
"""
research/bt_gradiente_iron_fly_4y.py
====================================
Backtest causal de 4 anos (2023–2026) no COTAHIST B3 avaliando o modelo
Gradiente Linear — "Estrutura de Opções / Renda Fixa Potencializada" (Long Iron Butterfly):
- Compra Call ATM + Compra Put ATM + Venda Call OTM + Venda Put OTM (4 pernas)
- Vencimento mensal (DTE_15, DTE_21, DTE_35), saída antes do vencimento (TIME_5DU e TP50/100)
- Comparação direta contra Long Straddle (2 pernas), análise de atrito de 4 pernas,
  simulação mensal Renda Fixa Potencializada (R$ 100k + CDI vs R$ 10k especulativo) e Walk-Forward estrito.
"""

from __future__ import annotations

import json
import math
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
TRADES_OUT_PKL = os.path.join(REPORTS_DIR, "bt_gradiente_iron_fly_4y_trades.pkl")
SUMMARY_OUT_JSON = os.path.join(REPORTS_DIR, "bt_gradiente_iron_fly_4y_summary.json")

DTE_BUCKETS = {
    "DTE_15": (13, 17, 15),
    "DTE_21": (19, 25, 21),
    "DTE_35": (30, 45, 35),
}

STRUCTS = [
    "iron_fly_1sigma",
    "iron_fly_7pct",
    "iron_fly_9pct",
    "iron_condor_2_8",
    "straddle_bench",
]
EXIT_RULES = ["D1", "TIME_5DU", "TP50_5DU", "TP100_5DU", "TP50_MAX"]
VIDEO_TRIO = {"PETR4", "VALE3", "ITUB4", "BBAS3"}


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


def _construct_gradiente_structures(
    spot: float,
    day_df: pd.DataFrame,
    t_years: float,
) -> tuple[list[dict], float]:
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
    atm_p = min(puts, key=lambda x: abs(x["strike"] - atm_c["strike"]))
    iv_c = implied_vol_bs(atm_c["price"], spot, atm_c["strike"], t_years, True)
    iv_p = implied_vol_bs(atm_p["price"], spot, atm_p["strike"], t_years, False)
    ivs = [v for v in (iv_c, iv_p) if v > 0]
    atm_iv = round(sum(ivs) / len(ivs), 2) if ivs else 0.0
    if atm_iv <= 0:
        return [], 0.0

    def _pick(pool: list[dict], target_k: float, min_k: float = -1e9, max_k: float = 1e9) -> dict | None:
        cands = [x for x in pool if min_k <= x["strike"] <= max_k]
        if not cands:
            return None
        return min(cands, key=lambda x: abs(x["strike"] - target_k))

    min_w = max(0.40, round(spot * 0.02, 2))
    out: list[dict] = []

    def _add_4leg(name: str, cb: dict | None, cs: dict | None, pb: dict | None, ps: dict | None):
        if not (cb and cs and pb and ps):
            return
        tks = {cb["ticker"], cs["ticker"], pb["ticker"], ps["ticker"]}
        if len(tks) < 4:
            return
        w_call = cs["strike"] - cb["strike"]
        w_put = pb["strike"] - ps["strike"]
        if w_call < min_w * 0.85 or w_put < min_w * 0.85:
            return
        debit = cb["price"] + pb["price"] - cs["price"] - ps["price"]
        if debit < 0.08 or (min(w_call, w_put) - debit) < 0.05:
            return
        max_profit = max(w_call, w_put) - debit
        wings_credit = cs["price"] + ps["price"]
        strad_cost = cb["price"] + pb["price"]
        legs = []
        for leg, act in ((cb, "BUY"), (pb, "BUY"), (cs, "SELL"), (ps, "SELL")):
            iv_l = implied_vol_bs(leg["price"], spot, leg["strike"], t_years, leg["typ"] == "CE") or atm_iv
            legs.append({**leg, "action": act, "iv": iv_l})
        out.append(
            {
                "strategy": name,
                "n_legs": 4,
                "debit": round(debit, 4),
                "max_loss": round(debit, 4),
                "max_profit": round(max_profit, 4),
                "width_call": round(w_call, 2),
                "width_put": round(w_put, 2),
                "wing_discount_pct": round((wings_credit / max(strad_cost, 0.01)) * 100.0, 1),
                "rr_ratio": round(max_profit / max(debit, 0.01), 2),
                "legs": legs,
            }
        )

    # 1. iron_fly_1sigma
    sigma_move = max(0.04, min(0.14, (atm_iv / 100.0) * math.sqrt(max(t_years, 1 / 252.0))))
    c_1s = _pick(calls, spot * (1.0 + sigma_move), min_k=atm_c["strike"] + min_w * 0.85)
    p_1s = _pick(puts, spot * (1.0 - sigma_move), max_k=atm_p["strike"] - min_w * 0.85)
    _add_4leg("iron_fly_1sigma", atm_c, c_1s, atm_p, p_1s)

    # 2. iron_fly_7pct
    c_7 = _pick(calls, spot * 1.07, min_k=atm_c["strike"] + min_w * 0.85)
    p_7 = _pick(puts, spot * 0.93, max_k=atm_p["strike"] - min_w * 0.85)
    _add_4leg("iron_fly_7pct", atm_c, c_7, atm_p, p_7)

    # 3. iron_fly_9pct (asa exata citada pelo Valério no vídeo)
    c_9 = _pick(calls, spot * 1.09, min_k=atm_c["strike"] + min_w * 0.85)
    p_9 = _pick(puts, spot * 0.91, max_k=atm_p["strike"] - min_w * 0.85)
    _add_4leg("iron_fly_9pct", atm_c, c_9, atm_p, p_9)

    # 4. iron_condor_2_8
    cb_ic = _pick(calls, spot * 1.02, min_k=spot * 1.005)
    pb_ic = _pick(puts, spot * 0.98, max_k=spot * 0.995)
    cs_ic = _pick(calls, spot * 1.08, min_k=(cb_ic["strike"] + min_w * 0.85)) if cb_ic else None
    ps_ic = _pick(puts, spot * 0.92, max_k=(pb_ic["strike"] - min_w * 0.85)) if pb_ic else None
    _add_4leg("iron_condor_2_8", cb_ic, cs_ic, pb_ic, ps_ic)

    # 5. straddle_bench (2 pernas ATM puras nas mesmas datas)
    s_deb = atm_c["price"] + atm_p["price"]
    if s_deb >= 0.08:
        out.append(
            {
                "strategy": "straddle_bench",
                "n_legs": 2,
                "debit": round(s_deb, 4),
                "max_loss": round(s_deb, 4),
                "max_profit": None,
                "width_call": 0.0,
                "width_put": 0.0,
                "wing_discount_pct": 0.0,
                "rr_ratio": 1.0,
                "legs": [
                    {**atm_c, "action": "BUY", "iv": iv_c or atm_iv},
                    {**atm_p, "action": "BUY", "iv": iv_p or atm_iv},
                ],
            }
        )

    return out, atm_iv


def _simulate_paths(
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
    debit = float(st["debit"])
    max_profit = st["max_profit"]

    tp50_deb = 0.50 * debit
    tp100_deb = 1.00 * debit
    tp50_max = 0.50 * float(max_profit) if max_profit is not None else 0.50 * debit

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
        if exits["TIME_5DU"] is None and d <= d1_date and rem_bd <= 5:
            exits["TIME_5DU"] = (pnl_d, leg_pxs)
        if exits["TP50_5DU"] is None and d <= d1_date and (pnl_d >= tp50_deb or rem_bd <= 5):
            exits["TP50_5DU"] = (pnl_d, leg_pxs)
        if exits["TP100_5DU"] is None and d <= d1_date and (pnl_d >= tp100_deb or rem_bd <= 5):
            exits["TP100_5DU"] = (pnl_d, leg_pxs)
        if exits["TP50_MAX"] is None and d <= d1_date and pnl_d >= tp50_max:
            exits["TP50_MAX"] = (pnl_d, leg_pxs)

    if exits["D1"] is None:
        return None
    for k in EXIT_RULES:
        if exits[k] is None:
            exits[k] = exits["D1"]

    out: dict = {}
    scale_std = 1000.0 / max(debit, 0.05)
    disc_debit = max(debit * 0.90, 0.04)
    scale_opt = 1000.0 / disc_debit

    for rname, res in exits.items():
        pnl_raw, exit_pxs = res
        for cname in ("GROSS", "NET_REAL", "NET_STRESS"):
            c = _cost_per_opt(legs, exit_pxs, cname)
            pnl_adj = max(pnl_raw - c, -(debit + c))
            out[f"{rname}_{cname}_1k"] = round(pnl_adj * scale_std, 2)

        c_opt = _cost_per_opt(legs, exit_pxs, "MONTAGE_OPT")
        pnl_opt = max((pnl_raw + 0.10 * debit) - c_opt, -(disc_debit + c_opt))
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
    monthly_exps = [ex for ex in all_exps if is_monthly_expiry(date.fromisoformat(ex))]

    entries: list[tuple[str, str, str, int]] = []
    for exp_iso in monthly_exps:
        exp_dt = date.fromisoformat(exp_iso)
        for bname, (lo, hi, target) in DTE_BUCKETS.items():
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
        trend_aligned = bool((px_adj > e20_cur > e50_cur and slope5 > 0) or (px_adj < e20_cur < e50_cur and slope5 < 0))

        t_years = max(bdays, 1) / TRADING_DAYS_YEAR
        strats, atm_iv = _construct_gradiente_structures(spot, day_exp, t_years)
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
        tier = "HIGH_PX" if spot >= 25.0 else "LOW_PX"

        for st in strats:
            sim = _simulate_paths(st, entry_d, exp_iso, all_dates, spot_map, opt_lookup, atm_iv)
            if sim is None:
                continue
            rows_out.append(
                {
                    "symbol": sym,
                    "tier": tier,
                    "is_video_trio": sym in VIDEO_TRIO,
                    "year": year_int,
                    "entry_date": entry_d,
                    "expiry": exp_iso,
                    "exp_ym": exp_iso[:7],
                    "dte_bucket": bname,
                    "bdays": bdays,
                    "spot": round(spot, 2),
                    "strategy": st["strategy"],
                    "n_legs": st["n_legs"],
                    "debit": st["debit"],
                    "max_profit": st["max_profit"],
                    "wing_discount_pct": st["wing_discount_pct"],
                    "rr_ratio": st["rr_ratio"],
                    "trend_aligned": trend_aligned,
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
    samples = rng.choice(arr, size=(n_boot, len(arr)), replace=True)
    return round(float(np.mean(samples.mean(axis=1) <= 0.0)), 4)


def filter_mask(df: pd.DataFrame, flt: str) -> pd.Series:
    if flt == "ALL":
        return pd.Series(True, index=df.index)
    if flt == "IV_LE_35":
        return df["atm_iv"] <= 35.0
    if flt == "IV_LE_40":
        return df["atm_iv"] <= 40.0
    if flt == "LOW_IV_SQUEEZE":
        return (df["iv_rank60"] <= 35.0) & (df["vrp"] <= 0.0)
    if flt == "HIGH_IV_VRP":
        return (df["iv_rank60"] >= 50.0) & (df["vrp"] >= 3.0)
    if flt == "TREND_ALIGN":
        return df["trend_aligned"]
    raise ValueError(flt)


def _simulate_monthly_renda_fixa(df: pd.DataFrame, strat: str, exit_r: str, iv_cap: float | None = 35.0, alloc_mode: str = "FIXED_400") -> dict:
    """
    Simula a carteira mensal estilo Gradiente Linear:
    - Vencimentos mensais 2023-03 .. 2026-11
    - 3 setores (PETR4 energia, VALE3 minério, ITUB4 ou BBAS3 banco se IV <= iv_cap)
    - Prioriza DTE_21 (~21 du), senão DTE_15, senão DTE_35.
    """
    sub = df[df["strategy"] == strat].copy()
    if iv_cap is not None:
        sub = sub[sub["atm_iv"] <= iv_cap]

    dte_prio = {"DTE_21": 0, "DTE_15": 1, "DTE_35": 2}
    sub["dp"] = sub["dte_bucket"].map(dte_prio)
    sub = sub.sort_values(["exp_ym", "symbol", "dp"]).drop_duplicates(["exp_ym", "symbol"], keep="first")

    months = sorted(df["exp_ym"].unique().tolist())
    monthly_rows = []

    for ym in months:
        mdf = sub[sub["exp_ym"] == ym]
        picked = []
        for sym in ("PETR4", "VALE3"):
            r = mdf[mdf["symbol"] == sym]
            if not r.empty:
                picked.append(r.iloc[0])
        bank_r = mdf[mdf["symbol"] == "ITUB4"]
        if bank_r.empty:
            bank_r = mdf[mdf["symbol"] == "BBAS3"]
        if not bank_r.empty:
            picked.append(bank_r.iloc[0])

        if not picked:
            monthly_rows.append({"ym": ym, "year": int(ym[:4]), "n": 0, "opt": 0.0, "gross": 0.0, "real": 0.0, "stress": 0.0})
            continue

        stake = 400.0 if alloc_mode == "FIXED_400" else (1200.0 / len(picked))
        scale = stake / 1000.0
        monthly_rows.append(
            {
                "ym": ym,
                "year": int(ym[:4]),
                "n": len(picked),
                "opt": sum(float(r[f"{exit_r}_MONTAGE_OPT_1k"]) * scale for r in picked),
                "gross": sum(float(r[f"{exit_r}_GROSS_1k"]) * scale for r in picked),
                "real": sum(float(r[f"{exit_r}_NET_REAL_1k"]) * scale for r in picked),
                "stress": sum(float(r[f"{exit_r}_NET_STRESS_1k"]) * scale for r in picked),
            }
        )

    mdf_out = pd.DataFrame(monthly_rows)
    res: dict = {"months": len(mdf_out), "active_months": int((mdf_out["n"] > 0).sum()), "trades": int(mdf_out["n"].sum())}

    for reg in ("opt", "gross", "real", "stress"):
        arr = mdf_out[reg].to_numpy()
        active_arr = mdf_out.loc[mdf_out["n"] > 0, reg].to_numpy()
        eq = np.cumsum(arr)
        peaks = np.maximum.accumulate(np.concatenate(([0.0], eq)))[1:]
        dd = float(np.min(np.concatenate(([0.0], eq - peaks))))
        # Max consecutive negative months
        cur_s = max_s = 0
        for v in active_arr:
            if v < 0:
                cur_s += 1
                max_s = max(max_s, cur_s)
            else:
                cur_s = 0
        total = float(np.sum(arr))
        avg_m = float(np.mean(arr)) if len(arr) else 0.0
        yr_map = {str(y): round(float(mdf_out.loc[mdf_out["year"] == y, reg].sum()), 1) for y in (2023, 2024, 2025, 2026)}
        res[reg] = {
            "total_brl": round(total, 1),
            "avg_month_brl": round(avg_m, 1),
            "pct_100k_total": round(total / 1000.0, 2),
            "pct_100k_month": round(avg_m / 1000.0, 2),
            "pct_10k_total": round(total / 100.0, 1),
            "pct_10k_month": round(avg_m / 100.0, 2),
            "pos_months": int(np.sum(active_arr > 0)),
            "neg_months": int(np.sum(active_arr < 0)),
            "max_loss_streak": max_s,
            "max_dd_brl": round(dd, 1),
            "yearly_brl": yr_map,
        }
    return res


def evaluate_wf_grid(df: pd.DataFrame, regime: str = "NET_REAL") -> pd.DataFrame:
    filters = ["ALL", "IV_LE_35", "IV_LE_40", "LOW_IV_SQUEEZE", "HIGH_IV_VRP", "TREND_ALIGN"]
    scopes = ["VIDEO_TRIO", "HIGH_PX", "ALL_10"]
    dtes = ["DTE_15", "DTE_21", "DTE_35", "ALL_DTE"]
    candidates = []

    for strat in STRUCTS:
        sub_s = df[df["strategy"] == strat]
        for flt in filters:
            sub_sf = sub_s[filter_mask(sub_s, flt)]
            if len(sub_sf) < 30:
                continue
            for scope in scopes:
                if scope == "VIDEO_TRIO":
                    sub_sc = sub_sf[sub_sf["is_video_trio"]]
                elif scope == "HIGH_PX":
                    sub_sc = sub_sf[sub_sf["tier"] == "HIGH_PX"]
                else:
                    sub_sc = sub_sf
                if len(sub_sc) < 30:
                    continue
                for dte in dtes:
                    sub_d = sub_sc if dte == "ALL_DTE" else sub_sc[sub_sc["dte_bucket"] == dte]
                    if len(sub_d) < 30:
                        continue
                    m_tr_m = sub_d["year"].isin([2023, 2024])
                    m_va_m = sub_d["year"] == 2025
                    m_oo_m = sub_d["year"] == 2026
                    m_o2_m = sub_d["year"].isin([2025, 2026])

                    for ex in EXIT_RULES:
                        col = f"{ex}_{regime}_1k"
                        col_s = f"{ex}_NET_STRESS_1k"
                        col_g = f"{ex}_GROSS_1k"

                        tr_arr = sub_d.loc[m_tr_m, col].to_numpy()
                        va_arr = sub_d.loc[m_va_m, col].to_numpy()
                        oo_arr = sub_d.loc[m_oo_m, col].to_numpy()
                        if len(tr_arr) < 15 or len(va_arr) < 6 or len(oo_arr) < 6:
                            continue

                        m_tr = calc_metrics(tr_arr)
                        m_va = calc_metrics(va_arr)
                        m_oo = calc_metrics(oo_arr)
                        o2_arr = sub_d.loc[m_o2_m, col].to_numpy()
                        m_o2 = calc_metrics(o2_arr)
                        m_all = calc_metrics(sub_d[col].to_numpy())
                        m_str_o2 = calc_metrics(sub_d.loc[m_o2_m, col_s].to_numpy())
                        m_gr = calc_metrics(sub_d[col_g].to_numpy())

                        yrs = {y: round(float(sub_d.loc[sub_d["year"] == y, col].sum()), 1) for y in (2023, 2024, 2025, 2026)}
                        pos_years = sum(1 for v in yrs.values() if v > 0)
                        pre_ok = m_tr["pf"] >= 1.10 and m_o2["pf"] >= 1.00
                        p_boot = bootstrap_p_gt_zero(o2_arr) if pre_ok else 1.0

                        fails = []
                        if m_tr["pf"] < 1.20:
                            fails.append(f"TR={m_tr['pf']}<1.20")
                        if m_va["pf"] < 1.05:
                            fails.append(f"VA25={m_va['pf']}<1.05")
                        if m_oo["pf"] < 1.05:
                            fails.append(f"OO26={m_oo['pf']}<1.05")
                        if m_o2["pf"] < 1.10:
                            fails.append(f"OOS2Y={m_o2['pf']}<1.10")
                        if regime == "NET_REAL" and m_str_o2["pf"] < 1.02:
                            fails.append(f"STRESS={m_str_o2['pf']}<1.02")
                        if p_boot >= 0.05:
                            fails.append(f"p={p_boot}>=0.05")
                        if pos_years < 3:
                            fails.append(f"posY={pos_years}<3")

                        candidates.append(
                            {
                                "regime": regime,
                                "strategy": strat,
                                "dte": dte,
                                "filter": flt,
                                "scope": scope,
                                "exit": ex,
                                "passed_wf": len(fails) == 0,
                                "fails": "; ".join(fails),
                                "pos_years": pos_years,
                                "n_all": m_all["trades"],
                                "wr": m_all["win_rate"],
                                "gross_pf": m_gr["pf"],
                                "all_pf": m_all["pf"],
                                "pnl_1k": m_all["pnl_1k"],
                                "tr_pf": m_tr["pf"],
                                "va_pf": m_va["pf"],
                                "oo_pf": m_oo["pf"],
                                "oos2y_pf": m_o2["pf"],
                                "oos2y_stress_pf": m_str_o2["pf"],
                                "boot_p": p_boot,
                                **{f"y{y}": yrs[y] for y in (2023, 2024, 2025, 2026)},
                            }
                        )

    dfc = pd.DataFrame(candidates)
    if not dfc.empty:
        dfc = dfc.sort_values(["passed_wf", "pos_years", "oos2y_pf", "all_pf"], ascending=False).reset_index(drop=True)
    return dfc


def analyze_and_print(df: pd.DataFrame) -> dict:
    print("\n" + "=" * 102)
    print(f"BACKTEST 4 ANOS — MODELO GRADIENTE LINEAR (LONG IRON BUTTERFLY vs STRADDLE, {len(df)} trades)")
    print("=" * 102)

    # 1. Head-to-head em DTE_21 e consolidado 15-35du (HIGH_PX e VIDEO_TRIO, ALL vs IV<=35)
    head_rows = []
    for scope_name, mask_sc in [
        ("HIGH_PX · ALL_IV", df["tier"] == "HIGH_PX"),
        ("HIGH_PX · IV<=35%", (df["tier"] == "HIGH_PX") & (df["atm_iv"] <= 35.0)),
        ("VIDEO_TRIO · IV<=35%", df["is_video_trio"] & (df["atm_iv"] <= 35.0)),
    ]:
        print(f"\n--- 1) HEAD-TO-HEAD ({scope_name} | Saída TIME_5DU: fecha na semana antes do venc.) ---")
        print(f"{'Estrutura':<17} {'DTE':<7} {'N':>4} {'Desc%':>5} {'WR%':>5} | {'OPT(-10%)':>9} {'GROSS':>7} {'NET_REAL':>8} {'STRESS':>7} | {'PnL Net 1k':>11}")
        sub_base = df[mask_sc]
        for dte in ["DTE_21", "DTE_15", "DTE_35"]:
            for strat in STRUCTS:
                sub = sub_base[(sub_base["strategy"] == strat) & (sub_base["dte_bucket"] == dte)]
                if sub.empty:
                    continue
                m_opt = calc_metrics(sub["TIME_5DU_MONTAGE_OPT_1k"].to_numpy())
                m_gr = calc_metrics(sub["TIME_5DU_GROSS_1k"].to_numpy())
                m_real = calc_metrics(sub["TIME_5DU_NET_REAL_1k"].to_numpy())
                m_str = calc_metrics(sub["TIME_5DU_NET_STRESS_1k"].to_numpy())
                disc = round(float(sub["wing_discount_pct"].mean()), 1)
                print(
                    f"{strat:<17} {dte:<7} {m_real['trades']:>4d} {disc:>4.0f}% {m_real['win_rate']:>4.1f}% | "
                    f"{m_opt['pf']:>9.2f} {m_gr['pf']:>7.2f} {m_real['pf']:>8.2f} {m_str['pf']:>7.2f} | "
                    f"{m_real['pnl_1k']:>+11.1f}"
                )
                head_rows.append(
                    {
                        "scope": scope_name,
                        "dte": dte,
                        "strategy": strat,
                        "trades": m_real["trades"],
                        "wing_discount_pct": disc,
                        "wr_real": m_real["win_rate"],
                        "pf_opt": m_opt["pf"],
                        "pf_gross": m_gr["pf"],
                        "pf_real": m_real["pf"],
                        "pf_stress": m_str["pf"],
                        "pnl_real_1k": m_real["pnl_1k"],
                    }
                )

    # 2. Comparativo das 5 regras de saída (HIGH_PX, DTE_21 & IV<=35 vs ALL)
    print("\n--- 2) IMPACTO DA REGRA DE SAÍDA (HIGH_PX · DTE_21 · TODOS OS IVs) ---")
    df_d21 = df[(df["tier"] == "HIGH_PX") & (df["dte_bucket"] == "DTE_21")]
    for strat in STRUCTS:
        sub = df_d21[df_d21["strategy"] == strat]
        if sub.empty:
            continue
        parts = []
        for ex in EXIT_RULES:
            mr = calc_metrics(sub[f"{ex}_NET_REAL_1k"].to_numpy())
            mg = calc_metrics(sub[f"{ex}_GROSS_1k"].to_numpy())
            mo = calc_metrics(sub[f"{ex}_MONTAGE_OPT_1k"].to_numpy())
            parts.append(f"{ex}: REAL {mr['pf']:.2f} (GR {mg['pf']:.2f}, OPT {mo['pf']:.2f})")
        print(f"{strat:<16} (n={len(sub):3d}): " + " | ".join(parts))

    # 3. Simulação Mensal Renda Fixa Potencializada
    print("\n--- 3) SIMULAÇÃO MENSAL 'RENDA FIXA POTENCIALIZADA' (45 ciclos mensais 2023-2026 · PETR4/VALE3/ITUB4 ou BBAS3) ---")
    rf_sims = {}
    for label, strat, ex, iv_cap, amode in [
        ("IRON_FLY_9PCT_TIME5DU_IV35_FIX400", "iron_fly_9pct", "TIME_5DU", 35.0, "FIXED_400"),
        ("IRON_FLY_9PCT_TP50_5DU_IV35_FIX400", "iron_fly_9pct", "TP50_5DU", 35.0, "FIXED_400"),
        ("IRON_FLY_1SIG_TIME5DU_IV35_FIX400", "iron_fly_1sigma", "TIME_5DU", 35.0, "FIXED_400"),
        ("IRON_FLY_9PCT_TIME5DU_ALLIV_1200M", "iron_fly_9pct", "TIME_5DU", None, "BUDGET_1200"),
        ("STRADDLE_2LEGS_TIME5DU_IV35_FIX400", "straddle_bench", "TIME_5DU", 35.0, "FIXED_400"),
        ("STRADDLE_2LEGS_TP50_5DU_ALLIV_1200M", "straddle_bench", "TP50_5DU", None, "BUDGET_1200"),
    ]:
        sim_r = _simulate_monthly_renda_fixa(df, strat, ex, iv_cap=iv_cap, alloc_mode=amode)
        rf_sims[label] = sim_r
        r_real = sim_r["real"]
        r_gr = sim_r["gross"]
        r_opt = sim_r["opt"]
        r_str = sim_r["stress"]
        print(
            f"{label:<36} | meses={sim_r['active_months']}/{sim_r['months']} (trades={sim_r['trades']:3d})\n"
            f"   GROSS : Total R$ {r_gr['total_brl']:>+8.1f} ({r_gr['pct_100k_month']:>+.2f}%/m em 100k | {r_gr['pct_10k_month']:>+.2f}%/m em 10k) | Pos/Neg {r_gr['pos_months']}/{r_gr['neg_months']} | MaxSeqNeg={r_gr['max_loss_streak']} | DD=R${r_gr['max_dd_brl']:.0f}\n"
            f"   REAL  : Total R$ {r_real['total_brl']:>+8.1f} ({r_real['pct_100k_month']:>+.2f}%/m em 100k | {r_real['pct_10k_month']:>+.2f}%/m em 10k) | Pos/Neg {r_real['pos_months']}/{r_real['neg_months']} | MaxSeqNeg={r_real['max_loss_streak']} | DD=R${r_real['max_dd_brl']:.0f} | Anos={r_real['yearly_brl']}\n"
            f"   OPT10 : Total R$ {r_opt['total_brl']:>+8.1f} ({r_opt['pct_100k_month']:>+.2f}%/m em 100k) | STRESS: R$ {r_str['total_brl']:>+8.1f}"
        )

    # 4. Walk-Forward Estrito
    df_wf_real = evaluate_wf_grid(df, regime="NET_REAL")
    passed_real = df_wf_real[df_wf_real["passed_wf"]] if not df_wf_real.empty else pd.DataFrame()
    print(f"\n--- 4) WALK-FORWARD ESTRITO (NET_REAL): {len(passed_real)} APROVADOS / {len(df_wf_real)} testados ---")
    if not passed_real.empty:
        for _, r in passed_real.head(15).iterrows():
            print(
                f"  [PASS] {r['strategy']} | {r['dte']} | {r['filter']} | {r['scope']} | {r['exit']} "
                f"| N={r['n_all']} WR={r['wr']}% GR={r['gross_pf']} REAL={r['all_pf']} | TR={r['tr_pf']} VA25={r['va_pf']} "
                f"OO26={r['oo_pf']} OOS2Y={r['oos2y_pf']} (Stress={r['oos2y_stress_pf']}, p={r['boot_p']}) | PosY={r['pos_years']}/4"
            )
    else:
        print("  Nenhum candidato passou em TODOS os gates estritos em NET_REAL.")

    print("\n--- TOP 10 MAIS PRÓXIMOS EM NET_REAL (ordenados por OOS 25+26 PF) ---")
    if not df_wf_real.empty:
        for _, r in df_wf_real.sort_values(["oos2y_pf", "all_pf"], ascending=False).head(10).iterrows():
            print(
                f"  {r['strategy']:<15} {r['dte']:<7} {r['filter']:<14} {r['scope']:<10} {r['exit']:<9} "
                f"n={r['n_all']:3d} WR={r['wr']:4.1f}% GR={r['gross_pf']:.2f} TR={r['tr_pf']:.2f} VA25={r['va_pf']:.2f} "
                f"OO26={r['oo_pf']:.2f} OOS2Y={r['oos2y_pf']:.2f} | FAILS: {r['fails'] or 'NONE'}"
            )

    df_wf_opt = evaluate_wf_grid(df, regime="MONTAGE_OPT")
    passed_opt = df_wf_opt[df_wf_opt["passed_wf"]] if not df_wf_opt.empty else pd.DataFrame()
    print(f"\n--- 5) DIAGNÓSTICO MONTAGE_OPT (-10% no débito): {len(passed_opt)} APROVADOS ---")
    if not passed_opt.empty:
        for _, r in passed_opt.head(10).iterrows():
            print(
                f"  [OPT PASS] {r['strategy']} | {r['dte']} | {r['filter']} | {r['scope']} | {r['exit']} "
                f"| N={r['n_all']} WR={r['wr']}% | TR={r['tr_pf']} VA25={r['va_pf']} OO26={r['oo_pf']} OOS2Y={r['oos2y_pf']} (p={r['boot_p']}) | PosY={r['pos_years']}/4"
            )

    return {
        "total_trades": int(len(df)),
        "head_to_head": head_rows,
        "renda_fixa_sims": rf_sims,
        "wf_net_real_passed_count": int(len(passed_real)),
        "wf_net_real_passed": passed_real.head(15).to_dict(orient="records"),
        "wf_net_real_top10": (
            df_wf_real.sort_values(["oos2y_pf", "all_pf"], ascending=False).head(10).to_dict(orient="records")
            if not df_wf_real.empty
            else []
        ),
        "wf_montage_opt_passed_count": int(len(passed_opt)),
        "wf_montage_opt_passed": passed_opt.head(10).to_dict(orient="records"),
    }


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
            print(f"[GRADIENTE-BT] {sym:6s}: {len(res):4d} trades ({time.time()-t0:.1f}s)", flush=True)

    df = pd.DataFrame(all_rows).sort_values(["entry_date", "symbol", "dte_bucket", "strategy"]).reset_index(drop=True)
    df.to_pickle(TRADES_OUT_PKL)
    print(f"[GRADIENTE-BT] Salvo {len(df)} trades em {TRADES_OUT_PKL} ({time.time()-t0:.1f}s)", flush=True)

    summary = analyze_and_print(df)
    with open(SUMMARY_OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)
    print(f"\n[GRADIENTE-BT] Resumo salvo em {SUMMARY_OUT_JSON}", flush=True)


if __name__ == "__main__":
    main()
