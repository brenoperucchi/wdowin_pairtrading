# -*- coding: utf-8 -*-
"""
research/bt_battery_4y_b3.py
============================
Motor paralelo da bateria de 4 anos (2023–2026) × 10 ativos B3 (apenas risco travado, 2 pernas).
Gera `data/reports/bt_battery_4y_trades.pkl` com todas as combinações simuladas dia a dia
no COTAHIST real, incluindo features causais, 4 regras de saída e 3 níveis de custo.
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
from research.bt_battery_data import ASSETS_META, BATTERY_DIR, prepare_4y_caches

REPORTS_DIR = os.path.join(PROJECT_ROOT, "data", "reports")
TRADES_OUT_PKL = os.path.join(REPORTS_DIR, "bt_battery_4y_trades.pkl")

DTE_BUCKETS = {
    "DTE_5": (4, 6, 5),
    "DTE_10": (9, 12, 10),
    "DTE_15": (13, 17, 15),
    "DTE_21": (19, 24, 21),
    "DTE_35": (30, 45, 35),
}


def _cost_per_opt(legs: list[dict], exit_prices: list[float], level: str) -> float:
    if level == "GROSS":
        return 0.0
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


def _construct_strategies(
    spot: float,
    day_df: pd.DataFrame,
    t_years: float,
) -> tuple[list[dict], float]:
    """Constrói as 8 estruturas de 2 pernas com filtro de liquidez e largura mínima."""
    sub = day_df[
        (day_df["close"] > 0.0)
        & ((day_df["qty"] >= 1000) | (day_df["totneg"] >= 3))
        & ((day_df["strike"] - spot).abs() / spot <= 0.25)
    ]
    if sub.empty:
        return [], 0.0

    # Dedup (strike, typ) por maior qty, depois totneg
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
    if len(calls) < 3 or len(puts) < 3:
        return [], 0.0

    # ATM IV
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
    step_target = max(min_w, round(spot * 0.04, 2))
    strats: list[dict] = []

    def _add_vertical(name: str, kind: str, leg1: dict | None, act1: str, leg2: dict | None, act2: str):
        if not leg1 or not leg2 or leg1["ticker"] == leg2["ticker"]:
            return
        w = abs(leg1["strike"] - leg2["strike"])
        if w < min_w * 0.85:
            return
        p1 = leg1["price"]
        p2 = leg2["price"]
        net_credit = (p1 if act1 == "SELL" else -p1) + (p2 if act2 == "SELL" else -p2)
        if kind == "DEBIT":
            debit = -net_credit
            if debit < 0.04 or debit > w - 0.02:
                return
            max_loss = debit
            max_profit = w - debit
            net = debit
        else:
            credit = net_credit
            if credit < 0.04 or credit > w - 0.04:
                return
            max_profit = credit
            max_loss = w - credit
            net = credit

        iv1 = implied_vol_bs(p1, spot, leg1["strike"], t_years, leg1["typ"] == "CE") or atm_iv
        iv2 = implied_vol_bs(p2, spot, leg2["strike"], t_years, leg2["typ"] == "CE") or atm_iv
        strats.append(
            {
                "strategy": name,
                "unit": kind,
                "width": round(w, 2),
                "net": round(net, 4),
                "max_loss": round(max_loss, 4),
                "max_profit": round(max_profit, 4),
                "rr_ratio": round(max_profit / max(max_loss, 0.01), 3),
                "credit_width": round(net / w, 3) if kind == "CREDIT" else 0.0,
                "legs": [
                    {**leg1, "action": act1, "iv": iv1},
                    {**leg2, "action": act2, "iv": iv2},
                ],
            }
        )

    # 1. bull_call_atm
    c_atm = _pick(calls, spot)
    if c_atm:
        c_otm = _pick(calls, c_atm["strike"] + step_target, min_k=c_atm["strike"] + min_w)
        _add_vertical("bull_call_atm", "DEBIT", c_atm, "BUY", c_otm, "SELL")

    # 2. bull_call_itm
    c_itm = _pick(calls, spot * 0.97, max_k=spot * 1.005)
    if c_itm:
        c_hi = _pick(calls, spot * 1.01, min_k=c_itm["strike"] + min_w)
        _add_vertical("bull_call_itm", "DEBIT", c_itm, "BUY", c_hi, "SELL")

    # 3. bull_call_otm
    c_o1 = _pick(calls, spot * 1.02, min_k=spot * 1.005)
    if c_o1:
        c_o2 = _pick(calls, c_o1["strike"] + step_target, min_k=c_o1["strike"] + min_w)
        _add_vertical("bull_call_otm", "DEBIT", c_o1, "BUY", c_o2, "SELL")

    # 4. bear_put_atm
    p_atm = _pick(puts, spot)
    if p_atm:
        p_otm = _pick(puts, p_atm["strike"] - step_target, max_k=p_atm["strike"] - min_w)
        _add_vertical("bear_put_atm", "DEBIT", p_atm, "BUY", p_otm, "SELL")

    # 5. bear_put_itm
    p_itm = _pick(puts, spot * 1.03, min_k=spot * 0.995)
    if p_itm:
        p_lo = _pick(puts, spot * 0.99, max_k=p_itm["strike"] - min_w)
        _add_vertical("bear_put_itm", "DEBIT", p_itm, "BUY", p_lo, "SELL")

    # 6. bull_put_credit
    p_short = _pick(puts, spot * 0.97, max_k=spot * 0.995)
    if p_short:
        p_long = _pick(puts, p_short["strike"] - step_target, max_k=p_short["strike"] - min_w)
        _add_vertical("bull_put_credit", "CREDIT", p_short, "SELL", p_long, "BUY")

    # 7. bear_call_credit
    c_short = _pick(calls, spot * 1.03, min_k=spot * 1.005)
    if c_short:
        c_long = _pick(calls, c_short["strike"] + step_target, min_k=c_short["strike"] + min_w)
        _add_vertical("bear_call_credit", "CREDIT", c_short, "SELL", c_long, "BUY")

    # 8. long_straddle (baseline)
    p_match = _pick(puts, atm_c["strike"])
    if atm_c and p_match:
        deb = atm_c["price"] + p_match["price"]
        if deb >= 0.08:
            strats.append(
                {
                    "strategy": "long_straddle",
                    "unit": "DEBIT",
                    "width": 0.0,
                    "net": round(deb, 4),
                    "max_loss": round(deb, 4),
                    "max_profit": None,
                    "rr_ratio": 1.0,
                    "credit_width": 0.0,
                    "legs": [
                        {**atm_c, "action": "BUY", "iv": iv_c or atm_iv},
                        {**p_match, "action": "BUY", "iv": iv_p or atm_iv},
                    ],
                }
            )

    return strats, atm_iv


def _simulate_strategy_paths(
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
    max_profit = st["max_profit"]

    tp_target = 0.50 * float(max_profit) if max_profit is not None else 0.50 * float(st["net"])
    sl_target = -0.50 * max_loss

    exits: dict[str, tuple[float, list[float]] | None] = {
        "D1": None,
        "TP50": None,
        "TP50_SL50": None,
        "TIME_5DU": None,
    }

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
        if exits["TP50"] is None and d <= d1_date and pnl_d >= tp_target:
            exits["TP50"] = (pnl_d, leg_pxs)
        if exits["TP50_SL50"] is None and d <= d1_date:
            if pnl_d >= tp_target or pnl_d <= sl_target:
                exits["TP50_SL50"] = (pnl_d, leg_pxs)
        if exits["TIME_5DU"] is None and d <= d1_date:
            if pnl_d >= tp_target or rem_bd <= 5:
                exits["TIME_5DU"] = (pnl_d, leg_pxs)

    if exits["D1"] is None:
        return None
    for k in ("TP50", "TP50_SL50", "TIME_5DU"):
        if exits[k] is None:
            exits[k] = exits["D1"]

    out: dict = {}
    scale = 1000.0 / max(max_loss, 0.05)
    for rname, res in exits.items():
        pnl_raw, exit_pxs = res
        for cname in ("GROSS", "NET_REAL", "NET_STRESS"):
            c = _cost_per_opt(legs, exit_pxs, cname)
            pnl_adj = pnl_raw - c
            # Limita perda máxima definida pelo risco travado + custo (não pode perder além da largura da trava)
            if st["strategy"] != "long_straddle":
                pnl_adj = max(pnl_adj, -(max_loss + c))
            out[f"{rname}_{cname}_1k"] = round(pnl_adj * scale, 2)
    return out


def process_symbol(sym: str) -> list[dict]:
    sp_df = pd.read_pickle(os.path.join(BATTERY_DIR, f"{sym}_spot_4y.pkl"))
    op_df = pd.read_pickle(os.path.join(BATTERY_DIR, f"{sym}_opts_4y.pkl"))
    with open(os.path.join(BATTERY_DIR, "splits_4y.json"), "r", encoding="utf-8") as f:
        split_dates = json.load(f).get(sym, [])

    oi_pkl = os.path.join(BATTERY_DIR, "oi_2026_top10.pkl")
    oi_df_all = pd.read_pickle(oi_pkl) if os.path.exists(oi_pkl) else pd.DataFrame()
    oi_ativo = ASSETS_META[sym]["oi_ativo"]
    oi_sym_df = oi_df_all[oi_df_all["ativo"] == oi_ativo] if not oi_df_all.empty else pd.DataFrame()

    oi_dates = sorted(oi_sym_df["date"].unique().tolist()) if not oi_sym_df.empty else []
    oi_by_date: dict[str, pd.DataFrame] = (
        {d: g for d, g in oi_sym_df.groupby("date", sort=False)} if not oi_sym_df.empty else {}
    )

    all_dates = sp_df["date"].tolist()
    spot_map = dict(zip(sp_df["date"], sp_df["close"].astype(float)))
    adj_closes = sp_df["adj_close"].astype(float).tolist()
    date_to_idx = {d: i for i, d in enumerate(all_dates)}

    opts_by_date = {d: g for d, g in op_df.groupby("date", sort=False)}
    opt_lookup = {
        (r.date, r.ticker): (float(r.close), float(r.strike))
        for r in op_df[["date", "ticker", "close", "strike"]].itertuples(index=False)
    }

    # Descobre vencimentos já expirados até 2026-12-11
    liq_opts = op_df[(op_df["qty"] >= 500) & (op_df["expiry"] <= "2026-12-11") & (op_df["expiry"] >= "2023-03-01")]
    all_exps = sorted(liq_opts["expiry"].unique().tolist())

    # Seleciona entradas não sobrepostas por bucket DTE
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

    # Mantém histórico causal de ATM IV para calcular IV Rank 60d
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
        hist_adj = adj_closes[max(0, idx - 120): idx + 1]
        if len(hist_adj) < 55:
            continue

        e20_series = []
        e20_cur = ema(hist_adj, 20)
        e20_5d = ema(hist_adj[:-5], 20) if len(hist_adj) >= 25 else None
        e50_cur = ema(hist_adj, 50)
        r14_cur = rsi(hist_adj, 14)
        rv20_cur = realized_vol_pct(hist_adj, 20)
        if e20_cur is None or e50_cur is None or r14_cur is None:
            continue

        px_adj = hist_adj[-1]
        slope5 = ((e20_cur / e20_5d) - 1.0) * 100.0 if (e20_5d and e20_5d > 0) else 0.0
        dist_ema20 = ((px_adj / e20_cur) - 1.0) * 100.0
        dist_ema50 = ((px_adj / e50_cur) - 1.0) * 100.0
        trend_bull = bool(px_adj > e20_cur > e50_cur and slope5 > 0)
        trend_bear = bool(px_adj < e20_cur < e50_cur and slope5 < 0)

        t_years = max(bdays, 1) / TRADING_DAYS_YEAR
        strats, atm_iv = _construct_strategies(spot, day_exp, t_years)
        if not strats or atm_iv <= 0:
            continue

        # IV Rank 60 obs causais (usando observações anteriores do próprio ativo)
        prior_ivs = [v for dt_iv, v in iv_history if dt_iv < entry_d][-60:]
        if len(prior_ivs) >= 10:
            iv_rank60 = round((sum(1 for v in prior_ivs if v <= atm_iv) / len(prior_ivs)) * 100.0, 1)
        else:
            iv_rank60 = 50.0
        if bname in ("DTE_15", "DTE_21"):
            iv_history.append((entry_d, atm_iv))

        vrp = round(atm_iv - rv20_cur, 2)

        # OI causal em 2026 (se disponível)
        pcr = pcr_uncov = spot_vs_pw = spot_vs_cw = None
        if entry_d >= "2026-01-05" and oi_dates:
            prev_oi = [d for d in oi_dates if d < entry_d]
            if prev_oi:
                odf = oi_by_date[prev_oi[-1]]
                tks_exp = set(day_exp["ticker"].astype(str).tolist())
                sub_oi = odf[odf["ticker"].isin(tks_exp)]
                if not sub_oi.empty:
                    ce_oi = sub_oi[sub_oi["typ"] == "CE"]["oi"].sum()
                    pe_oi = sub_oi[sub_oi["typ"] == "PE"]["oi"].sum()
                    ce_u = sub_oi[sub_oi["typ"] == "CE"]["uncov"].sum()
                    pe_u = sub_oi[sub_oi["typ"] == "PE"]["uncov"].sum()
                    pcr = round(pe_oi / ce_oi, 3) if ce_oi > 0 else None
                    pcr_uncov = round(pe_u / ce_u, 3) if ce_u > 0 else None

                    # Put Wall e Call Wall usando strikes do dia
                    k_map = dict(zip(day_exp["ticker"], day_exp["strike"]))
                    sub_oi = sub_oi.copy()
                    sub_oi["k"] = sub_oi["ticker"].map(k_map)
                    sub_oi = sub_oi.dropna(subset=["k"])
                    ce_k = sub_oi[sub_oi["typ"] == "CE"].groupby("k")["oi"].sum()
                    pe_k = sub_oi[sub_oi["typ"] == "PE"].groupby("k")["oi"].sum()
                    if not pe_k.empty and not ce_k.empty:
                        pw = float(pe_k.idxmax())
                        cw = float(ce_k.idxmax())
                        spot_vs_pw = round(((spot / pw) - 1.0) * 100.0, 2)
                        spot_vs_cw = round(((spot / cw) - 1.0) * 100.0, 2)

        year_int = int(entry_d[:4])
        exp_dt = date.fromisoformat(exp_iso)
        tier = "HIGH_PX" if spot >= 25.0 else "LOW_PX"

        for st in strats:
            sim = _simulate_strategy_paths(
                st, entry_d, exp_iso, all_dates, spot_map, opt_lookup, atm_iv
            )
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
                    "unit": st["unit"],
                    "width": st["width"],
                    "net": st["net"],
                    "max_loss": st["max_loss"],
                    "rr_ratio": st["rr_ratio"],
                    "credit_width": st["credit_width"],
                    "trend_bull": trend_bull,
                    "trend_bear": trend_bear,
                    "above_ema50": bool(px_adj > e50_cur),
                    "below_ema50": bool(px_adj < e50_cur),
                    "slope5": round(slope5, 2),
                    "dist_ema20": round(dist_ema20, 2),
                    "dist_ema50": round(dist_ema50, 2),
                    "rsi14": round(r14_cur, 1),
                    "atm_iv": atm_iv,
                    "rv20": rv20_cur,
                    "vrp": vrp,
                    "iv_rank60": iv_rank60,
                    "pcr": pcr,
                    "pcr_uncov": pcr_uncov,
                    "spot_vs_pw": spot_vs_pw,
                    "spot_vs_cw": spot_vs_cw,
                    **sim,
                }
            )

    return rows_out


def main():
    t0 = time.time()
    os.makedirs(REPORTS_DIR, exist_ok=True)
    prepare_4y_caches(force=False)

    all_rows: list[dict] = []
    symbols = list(ASSETS_META.keys())
    with ProcessPoolExecutor(max_workers=5) as ex:
        futs = {ex.submit(process_symbol, sym): sym for sym in symbols}
        for fut in as_completed(futs):
            sym = futs[fut]
            res = fut.result()
            all_rows.extend(res)
            print(f"[BT] {sym:6s}: {len(res):5d} trades simulados ({time.time()-t0:.1f}s)", flush=True)

    df = pd.DataFrame(all_rows).sort_values(["entry_date", "symbol", "dte_bucket", "strategy"]).reset_index(drop=True)
    df.to_pickle(TRADES_OUT_PKL)
    print(f"[BT] Concluído! Total = {len(df)} trades salvos em {TRADES_OUT_PKL} em {time.time()-t0:.1f}s", flush=True)


if __name__ == "__main__":
    main()
