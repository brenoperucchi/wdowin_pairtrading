# -*- coding: utf-8 -*-
"""
research/gex_dashboard_validation/bt_options_bluechips_filter_win_2026.py
=========================================================================
Estudo Causal 1 (Zero Look-Ahead):
Cruza os sinais D-1 das opções de BOVA11 + 5 Blue Chips (VALE3, PETR4, ITUB4, BBDC4, BBAS3)
contra:
  - Bloco A: 230 sessões diárias do WIN em 2026 (`daily_regime_2026.csv`)
  - Bloco B: Quebra trade-a-trade (`COMPRA` vs `VENDA`) em `portfolio_div_trades.csv` e `oos_trades.csv`
  - Bloco C: Backtest Walk-Forward (`IS Jan–Jun` vs `OOS Cego Jul–Nov 06`) de 12 filtros/sizers.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import sys
import time
from datetime import date

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy import stats

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.b3_options_strategy_radar import (
    TRADING_DAYS_YEAR,
    business_days_between,
    ema,
    implied_vol_bs,
    realized_vol_pct,
)

OUT_DIR = os.path.dirname(os.path.abspath(__file__))
BATTERY_DIR = os.path.join(PROJECT_ROOT, "data", "cotahist", "battery_4y")
ARTIFACT_DIR = r"C:\Users\ryzen\.gemini\antigravity\brain\e2411bdc-9ae6-43b1-bd76-6473cc3fa5db"

DAILY_REGIME_CSV = os.path.join(OUT_DIR, "daily_regime_2026.csv")
PORT_DIV_CSV = os.path.join(PROJECT_ROOT, "research", "div_gate", "results", "portfolio_div_trades.csv")
OOS_TRADES_CSV = os.path.join(PROJECT_ROOT, "research", "div_gate", "results", "oos_trades.csv")

OUT_JSON = os.path.join(OUT_DIR, "bt_options_bluechips_win_summary_2026.json")
OUT_MD = os.path.join(OUT_DIR, "BT_OPTIONS_BLUECHIPS_WIN_REPORT_2026.md")

BLUECHIP_WEIGHTS = {
    "VALE3": 0.25,
    "PETR4": 0.25,
    "ITUB4": 0.22,
    "BBDC4": 0.14,
    "BBAS3": 0.14,
}
STUDY_SYMS = ["BOVA11", "VALE3", "PETR4", "ITUB4", "BBDC4", "BBAS3"]
OI_ATIVO_MAP = {
    "BOVA11": "BOVA",
    "VALE3": "VALE",
    "PETR4": "PETR",
    "ITUB4": "ITUB",
    "BBDC4": "BBDC",
    "BBAS3": "BBAS",
}

PERIODS = (
    ("FULL", "Ano 2026 (Jan–Nov 06)"),
    ("IS_H1", "In-Sample (Jan–Jun)"),
    ("OOS_H2", "Out-of-Sample (Jul–Nov 06)"),
    ("OCT_NOV", "Recente (Out–Nov 06)"),
)

VARIANTS = (
    ("W0_BASELINE", "Baseline Painel WIN (1.0x em tudo)"),
    ("F1_BC_TREND_BLOCK", "Bloquear trades contra tendência forte das Blue Chips (|score|>=0.45)"),
    ("F1B_BC_TREND_HALF", "Reduzir 0.5x contra tendência forte das Blue Chips (|score|>=0.45)"),
    ("F2_SKEW_HIGH_NO_BUY", "Reduzir 0.5x em COMPRA com Skew BOVA11 >= P75"),
    ("F3_PCR_OI_ALIGN_HALF", "Reduzir 0.5x contra PCR_OI de BOVA11 (>1.15 alta / <0.85 baixa)"),
    ("F4_PANIC_NO_BUY", "Bloquear COMPRA após queda com expansão de IV (pânico D-1)"),
    ("F4B_PANIC_HALF_BUY", "Reduzir 0.5x COMPRA após queda com expansão de IV (pânico D-1)"),
    ("V1_HIGH_IV_BOOST", "1.25x com IV Rank60 BOVA11 >= 50%, 0.75x abaixo"),
    ("V2_LOW_IV_HALF", "0.5x com IV Rank60 BOVA11 <= 25% (vol comprimida)"),
    ("V3_HIGH_IMP_RANGE_BOOST", "1.25x com Range Implícito Diário >= 1.25%, 0.75x abaixo"),
    ("V4_VRP_POS_BOOST", "1.25x com VRP BOVA11 > 0, 0.75x se <= 0"),
    ("V5_VRP_NEG_BOOST", "1.25x com VRP BOVA11 <= 0, 0.75x se > 0"),
    ("V6_IV_EXPANDING_BOOST", "1.25x com IV das Blue Chips subindo (ΔIV1d > 0), 0.75x se <= 0"),
)

MW_BG = "#0e1118"
MW_CARD = "#131720"
MW_CHROME = "#0a0c12"
MW_GRID = "#232836"
MW_TXT1 = "#eef0f5"
MW_TXT2 = "#a3a9b8"
MW_TXT3 = "#848da2"
MW_BLUE = "#38bdf8"
MW_GREEN = "#4cc38a"
MW_RED = "#e5484d"
MW_GOLD = "#d4a259"
MW_PURPLE = "#a78bfa"


def max_drawdown(arr: np.ndarray) -> float:
    if len(arr) == 0:
        return 0.0
    eq = np.cumsum(arr)
    peaks = np.maximum.accumulate(np.maximum(0.0, eq))
    dd = eq - peaks
    return float(abs(np.min(dd)))


def _compute_symbol_daily_series(sym: str, oi_df_sym: pd.DataFrame) -> dict[str, dict]:
    sp_df = pd.read_pickle(os.path.join(BATTERY_DIR, f"{sym}_spot_4y.pkl"))
    op_df = pd.read_pickle(os.path.join(BATTERY_DIR, f"{sym}_opts_4y.pkl"))

    sp_df = sp_df[sp_df["date"] >= "2025-07-01"].sort_values("date").reset_index(drop=True)
    op_df = op_df[op_df["date"] >= "2025-07-01"].copy()

    dates = sp_df["date"].astype(str).tolist()
    closes = sp_df["close"].astype(float).tolist()
    adj_closes = sp_df["adj_close"].astype(float).tolist()

    # Pré-indexação rápida de opções por data
    opts_by_date: dict[str, pd.DataFrame] = {str(d): g for d, g in op_df.groupby("date", sort=False)}
    # Mapa ticker -> strike para OI (atualizado progressivamente até d)
    ticker_strike: dict[str, float] = {}

    iv_hist: list[float] = []
    skew_hist: list[float] = []
    prev_iv: float | None = None
    iv_tail_5: list[float] = []

    daily_metrics: dict[str, dict] = {}
    for i, d_str in enumerate(dates):
        spot = closes[i]
        hist_adj = adj_closes[max(0, i - 120) : i + 1]
        ret1d = ((hist_adj[-1] / hist_adj[-2]) - 1.0) * 100.0 if len(hist_adj) >= 2 and hist_adj[-2] > 0 else 0.0
        rv20 = realized_vol_pct(hist_adj, 20) if len(hist_adj) >= 21 else None
        e20 = ema(hist_adj, 20) if len(hist_adj) >= 20 else None
        e50 = ema(hist_adj, 50) if len(hist_adj) >= 50 else None
        px_adj = hist_adj[-1]
        if e20 and e50:
            if px_adj > e20 > e50:
                trend_dir = 1
            elif px_adj < e20 < e50:
                trend_dir = -1
            else:
                trend_dir = 0
        else:
            trend_dir = 0

        day_opt = opts_by_date.get(d_str)
        atm_iv = None
        skew_5 = None
        pcr_vol = None

        if day_opt is not None and not day_opt.empty and spot > 0:
            # Atualiza lookup causal ticker -> strike
            for r in day_opt[["ticker", "strike"]].itertuples(index=False):
                ticker_strike[str(r.ticker)] = float(r.strike)

            liq = day_opt[
                (day_opt["close"] > 0.0)
                & ((day_opt["qty"] >= 500) | (day_opt["totneg"] >= 2))
                & ((day_opt["strike"] - spot).abs() / spot <= 0.25)
            ]
            if not liq.empty:
                # PCR volume de todas as líquidas do dia
                ce_q = float(liq[liq["typ"] == "CE"]["qty"].sum())
                pe_q = float(liq[liq["typ"] == "PE"]["qty"].sum())
                if ce_q > 0:
                    pcr_vol = pe_q / ce_q

                d_dt = date.fromisoformat(d_str)
                exps = sorted(liq["expiry"].astype(str).unique().tolist())
                exp_cands = []
                for ex in exps:
                    bd = business_days_between(d_dt, date.fromisoformat(ex))
                    if 10 <= bd <= 45:
                        exp_cands.append((abs(bd - 21), bd, ex))
                if not exp_cands:
                    for ex in exps:
                        bd = business_days_between(d_dt, date.fromisoformat(ex))
                        if 5 <= bd <= 60:
                            exp_cands.append((abs(bd - 21), bd, ex))

                if exp_cands:
                    exp_cands.sort()
                    _, bdays, chosen_exp = exp_cands[0]
                    t_yr = max(bdays, 1) / TRADING_DAYS_YEAR
                    sub_e = liq[liq["expiry"] == chosen_exp]
                    calls = sub_e[sub_e["typ"] == "CE"]
                    puts = sub_e[sub_e["typ"] == "PE"]
                    if not calls.empty and not puts.empty:
                        c_idx = (calls["strike"] - spot).abs().idxmin()
                        p_idx = (puts["strike"] - spot).abs().idxmin()
                        c_row = calls.loc[c_idx]
                        p_row = puts.loc[p_idx]
                        iv_c = implied_vol_bs(float(c_row["close"]), spot, float(c_row["strike"]), t_yr, True)
                        iv_p = implied_vol_bs(float(p_row["close"]), spot, float(p_row["strike"]), t_yr, False)
                        ivs = [v for v in (iv_c, iv_p) if 3.0 <= v <= 150.0]
                        if ivs:
                            atm_iv = float(sum(ivs) / len(ivs))

                        # Skew 5%: Put ~0.95*spot minus Call ~1.05*spot
                        p_otm_pool = puts[puts["strike"] <= spot * 1.005]
                        c_otm_pool = calls[calls["strike"] >= spot * 0.995]
                        if not p_otm_pool.empty and not c_otm_pool.empty:
                            p_o = p_otm_pool.loc[(p_otm_pool["strike"] - spot * 0.95).abs().idxmin()]
                            c_o = c_otm_pool.loc[(c_otm_pool["strike"] - spot * 1.05).abs().idxmin()]
                            iv_po = implied_vol_bs(float(p_o["close"]), spot, float(p_o["strike"]), t_yr, False)
                            iv_co = implied_vol_bs(float(c_o["close"]), spot, float(c_o["strike"]), t_yr, True)
                            if 3.0 <= iv_po <= 150.0 and 3.0 <= iv_co <= 150.0:
                                skew_5 = iv_po - iv_co

        ivr60 = 50.0
        if atm_iv is not None and len(iv_hist) >= 15:
            prior_60 = iv_hist[-60:]
            ivr60 = (sum(1 for v in prior_60 if v <= atm_iv) / len(prior_60)) * 100.0
        iv_chg1d = (atm_iv - prev_iv) if (atm_iv is not None and prev_iv is not None) else None
        iv_chg5d = (atm_iv - iv_tail_5[-5]) if (atm_iv is not None and len(iv_tail_5) >= 5) else None

        skew_pct60 = 50.0
        if skew_5 is not None and len(skew_hist) >= 15:
            prior_sk = skew_hist[-60:]
            skew_pct60 = (sum(1 for v in prior_sk if v <= skew_5) / len(prior_sk)) * 100.0

        vrp = (atm_iv - rv20) if (atm_iv is not None and rv20 is not None) else None

        daily_metrics[d_str] = {
            "spot": spot,
            "ret1d": ret1d,
            "trend_dir": trend_dir,
            "rv20": rv20,
            "atm_iv": atm_iv,
            "vrp": vrp,
            "ivr60": ivr60,
            "iv_chg1d": iv_chg1d,
            "iv_chg5d": iv_chg5d,
            "skew_5": skew_5,
            "skew_pct60": skew_pct60,
            "pcr_vol": pcr_vol,
        }

        if atm_iv is not None:
            iv_hist.append(atm_iv)
            prev_iv = atm_iv
            iv_tail_5.append(atm_iv)
            if len(iv_tail_5) > 5:
                iv_tail_5 = iv_tail_5[-5:]
        if skew_5 is not None:
            skew_hist.append(skew_5)

    # Anexa OI causal (por d_oi)
    oi_by_date: dict[str, dict] = {}
    if not oi_df_sym.empty:
        # Constrói série acumulada de strikes conhecidos até o fim para mapear Put/Call Wall com segurança
        for oi_d, grp in oi_df_sym.groupby("date", sort=True):
            ce_oi = float(grp[grp["typ"] == "CE"]["oi"].sum())
            pe_oi = float(grp[grp["typ"] == "PE"]["oi"].sum())
            pcr_oi = (pe_oi / ce_oi) if ce_oi > 0 else None

            # Put Wall / Call Wall por strike
            grp = grp.copy()
            grp["k"] = grp["ticker"].map(ticker_strike)
            grp = grp.dropna(subset=["k"])
            ce_k = grp[grp["typ"] == "CE"].groupby("k")["oi"].sum()
            pe_k = grp[grp["typ"] == "PE"].groupby("k")["oi"].sum()
            pw = float(pe_k.idxmax()) if not pe_k.empty else None
            cw = float(ce_k.idxmax()) if not ce_k.empty else None
            oi_by_date[str(oi_d)] = {"pcr_oi": pcr_oi, "pw": pw, "cw": cw}

    oi_sorted_dates = sorted(oi_by_date.keys())
    return {
        "dates": dates,
        "daily": daily_metrics,
        "oi_dates": oi_sorted_dates,
        "oi_by_date": oi_by_date,
    }


def build_causal_win_options_features(win_dates: list[str]) -> dict[str, dict]:
    """Para cada pregão `d` de WIN em 2026, agrega sinais estritamente de `d_prev < d` e `d_oi < d`."""
    oi_all = pd.read_pickle(os.path.join(BATTERY_DIR, "oi_2026_top10.pkl"))
    sym_data: dict[str, dict] = {}
    for sym in STUDY_SYMS:
        oi_sub = oi_all[oi_all["ativo"] == OI_ATIVO_MAP[sym]].copy()
        sym_data[sym] = _compute_symbol_daily_series(sym, oi_sub)

    out: dict[str, dict] = {}
    for d in win_dates:
        sym_prev: dict[str, dict] = {}
        for sym in STUDY_SYMS:
            sd = sym_data[sym]
            prev_ds = [x for x in sd["dates"] if x < d]
            if not prev_ds:
                continue
            d_prev = prev_ds[-1]
            rec = dict(sd["daily"][d_prev])

            prev_ois = [x for x in sd["oi_dates"] if x < d]
            if prev_ois:
                oi_rec = sd["oi_by_date"][prev_ois[-1]]
                rec["pcr_oi"] = oi_rec["pcr_oi"]
                pw, cw = oi_rec["pw"], oi_rec["cw"]
                sp = rec["spot"]
                if pw is not None and cw is not None and cw > pw and sp > 0:
                    rec["wall_pos"] = float(np.clip((sp - pw) / (cw - pw), 0.0, 1.0))
                else:
                    rec["wall_pos"] = None
            else:
                rec["pcr_oi"] = None
                rec["wall_pos"] = None
            sym_prev[sym] = rec

        bova = sym_prev.get("BOVA11", {})
        if not bova:
            continue

        def _w_avg(field: str) -> float | None:
            num = 0.0
            den = 0.0
            for bc, w in BLUECHIP_WEIGHTS.items():
                v = sym_prev.get(bc, {}).get(field)
                if v is not None and not np.isnan(float(v)):
                    num += w * float(v)
                    den += w
            return (num / den) if den > 0 else None

        bova_iv = bova.get("atm_iv")
        imp_daily_range = (bova_iv / math.sqrt(TRADING_DAYS_YEAR)) if bova_iv is not None else None
        bc_iv_chg1d = _w_avg("iv_chg1d")
        bova_ret1d = float(bova.get("ret1d") or 0.0)

        panic_drop_prev = bool(
            bova_ret1d <= -0.5 and (bc_iv_chg1d is not None and bc_iv_chg1d >= 0.5)
        )
        calm_drop_prev = bool(
            bova_ret1d <= -0.5 and (bc_iv_chg1d is not None and bc_iv_chg1d <= 0.0)
        )

        out[d] = {
            "bova_iv_atm": bova_iv,
            "bova_rv20": bova.get("rv20"),
            "bova_vrp": bova.get("vrp"),
            "bova_ivr60": bova.get("ivr60"),
            "bova_iv_chg1d": bova.get("iv_chg1d"),
            "bova_iv_chg5d": bova.get("iv_chg5d"),
            "bova_implied_daily_range_pct": imp_daily_range,
            "bova_skew": bova.get("skew_5"),
            "bova_skew_pct60": bova.get("skew_pct60"),
            "bova_pcr_vol": bova.get("pcr_vol"),
            "bova_pcr_oi": bova.get("pcr_oi"),
            "bova_wall_pos": bova.get("wall_pos"),
            "bova_ret1d": bova_ret1d,
            "bc_iv_avg": _w_avg("atm_iv"),
            "bc_vrp_avg": _w_avg("vrp"),
            "bc_ivr60_avg": _w_avg("ivr60"),
            "bc_iv_chg1d_avg": bc_iv_chg1d,
            "bc_skew_avg": _w_avg("skew_5"),
            "bc_pcr_oi_avg": _w_avg("pcr_oi"),
            "bc_pcr_vol_avg": _w_avg("pcr_vol"),
            "bc_trend_score": _w_avg("trend_dir") or 0.0,
            "bc_wall_pos_avg": _w_avg("wall_pos"),
            "panic_drop_prev": panic_drop_prev,
            "calm_drop_prev": calm_drop_prev,
        }
    return out


def analyze_block_a(dr_win: pd.DataFrame) -> dict:
    """Bloco A: poder preditivo dos sinais D-1 na sessão seguinte do WIN (230 sessões)."""
    df = dr_win.copy()
    df["win_up"] = (df["close_eod"] > df["open_0900"]).astype(int)
    df["clean_up"] = (df["clean_leg_dir"] == "UP").astype(int)
    df["strong_int"] = df["is_strong_trend"].astype(int)

    dir_cols = [
        ("bc_trend_score", "Tendência Ponderada 5 Blue Chips"),
        ("bova_skew_pct60", "Skew 5% Percentil 60d (BOVA11)"),
        ("bova_pcr_oi", "PCR OI D-1 (BOVA11)"),
        ("bova_pcr_vol", "PCR Volume D-1 (BOVA11)"),
        ("bc_pcr_oi_avg", "PCR OI Médio 5 Blue Chips"),
        ("bc_wall_pos_avg", "Posição Spot vs Walls 5 Blue Chips"),
        ("bova_iv_chg1d", "Variação IV ATM 1d (BOVA11)"),
    ]
    dir_results = []
    for col, label in dir_cols:
        sub = df.dropna(subset=[col])
        if len(sub) < 30:
            continue
        rho, pval = stats.spearmanr(sub[col], (sub["close_eod"] / sub["open_0900"]) - 1.0)
        q_lo, q_hi = np.nanpercentile(sub[col], [33.3, 66.7])
        bot = sub[sub[col] <= q_lo]
        top = sub[sub[col] >= q_hi]
        dir_results.append(
            {
                "feature": col,
                "label": label,
                "n": int(len(sub)),
                "spearman_ret": round(float(rho), 3) if np.isfinite(rho) else 0.0,
                "p_value": round(float(pval), 4) if np.isfinite(pval) else 1.0,
                "bot_tercile_up_pct": round(float(bot["win_up"].mean() * 100.0), 1) if len(bot) else 0.0,
                "top_tercile_up_pct": round(float(top["win_up"].mean() * 100.0), 1) if len(top) else 0.0,
                "spread_up_pp": round(float((top["win_up"].mean() - bot["win_up"].mean()) * 100.0), 1) if (len(top) and len(bot)) else 0.0,
            }
        )

    vol_cols = [
        ("bova_implied_daily_range_pct", "Range Implícito Diário BOVA11 (IV/sqrt(252))"),
        ("bova_iv_atm", "IV ATM BOVA11 (%)"),
        ("bc_iv_avg", "IV ATM Média 5 Blue Chips (%)"),
        ("bova_ivr60", "IV Rank 60d BOVA11"),
        ("bova_vrp", "VRP BOVA11 (IV - RV20)"),
        ("bc_iv_chg1d_avg", "Variação IV 1d Média 5 Blue Chips"),
    ]
    vol_results = []
    for col, label in vol_cols:
        sub = df.dropna(subset=[col]).copy()
        if len(sub) < 30:
            continue
        pr, p_pr = stats.pearsonr(sub[col], sub["day_range_pct"])
        sr, p_sr = stats.spearmanr(sub[col], sub["day_range_pct"])
        try:
            sub["terc"] = pd.qcut(sub[col], 3, labels=["LOW", "MID", "HIGH"], duplicates="drop")
        except ValueError:
            continue
        terc_stats = {}
        for t in ("LOW", "MID", "HIGH"):
            st = sub[sub["terc"] == t]
            if not st.empty:
                terc_stats[t] = {
                    "n": int(len(st)),
                    "avg_range_pct": round(float(st["day_range_pct"].mean()), 2),
                    "strong_trend_pct": round(float(st["strong_int"].mean() * 100.0), 1),
                    "clean_trend_pct": round(float(st["is_clean_trend"].astype(int).mean() * 100.0), 1),
                }
        vol_results.append(
            {
                "feature": col,
                "label": label,
                "n": int(len(sub)),
                "pearson_range": round(float(pr), 3),
                "pearson_p": round(float(p_pr), 4),
                "spearman_range": round(float(sr), 3),
                "spearman_p": round(float(p_sr), 4),
                "terciles": terc_stats,
            }
        )

    return {"directional": dir_results, "volatility": vol_results}


def _simple_trade_stats(sub: pd.DataFrame) -> dict:
    if sub.empty:
        return {"n": 0, "wr": 0.0, "pf": 0.0, "exp": 0.0, "pnl": 0.0}
    arr = sub["brl_1c"].to_numpy(dtype=np.float64)
    w = float(np.sum(arr[arr > 0]))
    l = float(abs(np.sum(arr[arr < 0])))
    return {
        "n": int(len(arr)),
        "wr": round(float(np.mean(arr > 0) * 100.0), 1),
        "pf": round(w / l if l > 0 else (99.0 if w > 0 else 0.0), 2),
        "exp": round(float(np.mean(arr)), 2),
        "pnl": round(float(np.sum(arr)), 1),
    }


def analyze_block_b(df_trades: pd.DataFrame) -> list[dict]:
    """Bloco B: quebra IS vs OOS de trades WIN alinhados vs contra os sinais de opções."""
    is_df = df_trades[df_trades["date"] <= "2026-06-30"]
    oos_df = df_trades[df_trades["date"] >= "2026-07-01"]

    def _run_split(name: str, fn_cond):
        rows = {}
        for p_lbl, sub in (("IS", is_df), ("OOS", oos_df), ("FULL", df_trades)):
            cat = fn_cond(sub)
            rows[p_lbl] = {k: _simple_trade_stats(sub[cat == k]) for k in cat.dropna().unique()}
        return {"signal": name, "periods": rows}

    def _bc_trend_cat(sub):
        is_buy = sub["direction"] == "COMPRA"
        s = sub["bc_trend_score"]
        return pd.Series(
            np.where(
                ((is_buy & (s >= 0.45)) | (~is_buy & (s <= -0.45))),
                "A_FAVOR",
                np.where(((is_buy & (s <= -0.45)) | (~is_buy & (s >= 0.45))), "CONTRA", "NEUTRO"),
            ),
            index=sub.index,
        )

    def _skew_cat(sub):
        is_buy = sub["direction"] == "COMPRA"
        sk = sub["bova_skew_pct60"]
        return pd.Series(
            np.where(
                sk >= 75.0,
                np.where(is_buy, "COMPRA_SKEW_ALTO", "VENDA_SKEW_ALTO"),
                "SKEW_NORMAL_BAIXO",
            ),
            index=sub.index,
        )

    def _pcr_oi_cat(sub):
        is_buy = sub["direction"] == "COMPRA"
        p = sub["bova_pcr_oi"]
        return pd.Series(
            np.where(
                p.isna(),
                None,
                np.where(
                    ((is_buy & (p >= 1.15)) | (~is_buy & (p <= 0.85))),
                    "A_FAVOR_PCR",
                    np.where(((is_buy & (p <= 0.85)) | (~is_buy & (p >= 1.15))), "CONTRA_PCR", "NEUTRO_PCR"),
                ),
            ),
            index=sub.index,
        )

    def _vrp_cat(sub):
        return pd.Series(np.where(sub["bova_vrp"] > 0, "VRP_POS", "VRP_NEG"), index=sub.index)

    def _iv_lvl_cat(sub):
        ivr = sub["bova_ivr60"]
        return pd.Series(
            np.where(ivr >= 60.0, "IV_ALTA", np.where(ivr <= 30.0, "IV_BAIXA", "IV_MEDIA")),
            index=sub.index,
        )

    def _panic_cat(sub):
        is_buy = sub["direction"] == "COMPRA"
        return pd.Series(
            np.where(
                sub["panic_drop_prev"] & is_buy,
                "COMPRA_POS_PANICO",
                np.where(sub["calm_drop_prev"] & is_buy, "COMPRA_QUEDA_CALMA", "DEMAIS"),
            ),
            index=sub.index,
        )

    def _iv_chg_cat(sub):
        return pd.Series(np.where(sub["bc_iv_chg1d_avg"] > 0, "IV_SUBINDO", "IV_CAINDO"), index=sub.index)

    return [
        _run_split("BC_TREND (Tendência 5 Blue Chips)", _bc_trend_cat),
        _run_split("BOVA_SKEW (Percentil 60d >= 75)", _skew_cat),
        _run_split("PCR_OI (BOVA11 >= 1.15 vs <= 0.85)", _pcr_oi_cat),
        _run_split("IV_RANK_60D (Alta >=60 vs Baixa <=30)", _iv_lvl_cat),
        _run_split("VRP (IV - RV20 > 0 vs <= 0)", _vrp_cat),
        _run_split("IV_CHG_1D (Blue Chips subindo vs caindo)", _iv_chg_cat),
        _run_split("PANIC_VS_CALM_DROP (Compra após queda D-1)", _panic_cat),
    ]


def compute_variant_mult(df: pd.DataFrame, variant: str) -> np.ndarray:
    n = len(df)
    m = np.ones(n, dtype=np.float64)
    is_buy = (df["direction"] == "COMPRA").to_numpy()
    is_sell = ~is_buy

    if variant == "W0_BASELINE":
        return m
    if variant in ("F1_BC_TREND_BLOCK", "F1B_BC_TREND_HALF"):
        sc = df["bc_trend_score"].to_numpy(dtype=np.float64)
        contra = (is_buy & (sc <= -0.45)) | (is_sell & (sc >= 0.45))
        m[contra] = 0.0 if variant == "F1_BC_TREND_BLOCK" else 0.5
        return m
    if variant == "F2_SKEW_HIGH_NO_BUY":
        sk = df["bova_skew_pct60"].fillna(50.0).to_numpy(dtype=np.float64)
        m[is_buy & (sk >= 75.0)] = 0.5
        return m
    if variant == "F3_PCR_OI_ALIGN_HALF":
        pcr = df["bova_pcr_oi"].fillna(1.0).to_numpy(dtype=np.float64)
        contra = (is_buy & (pcr <= 0.85)) | (is_sell & (pcr >= 1.15))
        m[contra] = 0.5
        return m
    if variant in ("F4_PANIC_NO_BUY", "F4B_PANIC_HALF_BUY"):
        pan = df["panic_drop_prev"].fillna(False).to_numpy(dtype=bool)
        m[is_buy & pan] = 0.0 if variant == "F4_PANIC_NO_BUY" else 0.5
        return m
    if variant == "V1_HIGH_IV_BOOST":
        ivr = df["bova_ivr60"].fillna(50.0).to_numpy(dtype=np.float64)
        m = np.where(ivr >= 50.0, 1.25, 0.75)
        return m
    if variant == "V2_LOW_IV_HALF":
        ivr = df["bova_ivr60"].fillna(50.0).to_numpy(dtype=np.float64)
        m[ivr <= 25.0] = 0.5
        return m
    if variant == "V3_HIGH_IMP_RANGE_BOOST":
        irng = df["bova_implied_daily_range_pct"].fillna(1.20).to_numpy(dtype=np.float64)
        return np.where(irng >= 1.25, 1.25, 0.75)
    if variant == "V4_VRP_POS_BOOST":
        vrp = df["bova_vrp"].fillna(0.0).to_numpy(dtype=np.float64)
        return np.where(vrp > 0.0, 1.25, 0.75)
    if variant == "V5_VRP_NEG_BOOST":
        vrp = df["bova_vrp"].fillna(0.0).to_numpy(dtype=np.float64)
        return np.where(vrp <= 0.0, 1.25, 0.75)
    if variant == "V6_IV_EXPANDING_BOOST":
        chg = df["bc_iv_chg1d_avg"].fillna(0.0).to_numpy(dtype=np.float64)
        return np.where(chg > 0.0, 1.25, 0.75)
    raise ValueError(variant)


def summarize_variant(df_p: pd.DataFrame, mult: np.ndarray, all_dates: list[str], b0_ref: dict | None) -> dict:
    active = mult > 0.0
    df_act = df_p[active]
    m_act = mult[active]
    avg_exp = float(np.mean(mult)) if len(mult) else 0.0

    if df_act.empty:
        return {
            "trades": 0, "avg_exp": 0.0, "wr": 0.0, "pf": 0.0, "exp": 0.0,
            "pnl": 0.0, "dd_trade": 0.0, "dd_daily": 0.0, "sharpe": 0.0, "pnl_dd": 0.0,
            "d_sharpe": 0.0, "d_pnl_dd": 0.0,
        }

    pnl = df_act["brl_1c"].to_numpy(dtype=np.float64) * m_act
    wr = float(np.mean(pnl > 0.0) * 100.0)
    w = float(np.sum(pnl[pnl > 0.0]))
    l = float(abs(np.sum(pnl[pnl < 0.0])))
    pf = w / l if l > 0 else 99.0
    tot = float(np.sum(pnl))
    exp = float(np.mean(pnl))
    dd_tr = max_drawdown(pnl)

    daily_s = pd.Series(pnl, index=df_act["date"].to_numpy()).groupby(level=0).sum()
    daily_full = daily_s.reindex(all_dates, fill_value=0.0).to_numpy(dtype=np.float64)
    dd_da = max_drawdown(daily_full)
    std_d = float(np.std(daily_full, ddof=1)) if len(daily_full) > 1 else 0.0
    sharpe = float((np.mean(daily_full) / std_d) * math.sqrt(252.0)) if std_d > 1e-9 else 0.0
    pnl_dd = (tot / dd_tr) if dd_tr > 0 else 99.0

    res = {
        "trades": int(len(df_act)),
        "avg_exp": round(avg_exp, 2),
        "wr": round(wr, 1),
        "pf": round(pf, 2),
        "exp": round(exp, 2),
        "pnl": round(tot, 1),
        "dd_trade": round(dd_tr, 1),
        "dd_daily": round(dd_da, 1),
        "sharpe": round(sharpe, 2),
        "pnl_dd": round(pnl_dd, 2),
        "d_sharpe": 0.0,
        "d_pnl_dd": 0.0,
    }
    if b0_ref is not None:
        res["d_sharpe"] = round(res["sharpe"] - b0_ref["sharpe"], 2)
        res["d_pnl_dd"] = round(res["pnl_dd"] - b0_ref["pnl_dd"], 2)
    return res


def eval_block_c(df_port: pd.DataFrame, df_oos24: pd.DataFrame) -> dict:
    def _eval_one(df_in: pd.DataFrame) -> dict:
        p_dfs = {
            "FULL": df_in,
            "IS_H1": df_in[df_in["date"] <= "2026-06-30"],
            "OOS_H2": df_in[df_in["date"] >= "2026-07-01"],
            "OCT_NOV": df_in[df_in["date"] >= "2026-10-01"],
        }
        p_dates = {k: sorted(v["date"].unique().tolist()) for k, v in p_dfs.items()}
        b0 = {k: summarize_variant(p_dfs[k], compute_variant_mult(p_dfs[k], "W0_BASELINE"), p_dates[k], None) for k in p_dfs}

        out = {}
        for v_name, v_desc in VARIANTS:
            per = {}
            for k, sp in p_dfs.items():
                mv = compute_variant_mult(sp, v_name)
                per[k] = summarize_variant(sp, mv, p_dates[k], b0[k])
            out[v_name] = {"description": v_desc, "periods": per}
        return out

    res_port = _eval_one(df_port)
    res_oos = _eval_one(df_oos24)

    verdicts = {}
    for v_name, _ in VARIANTS:
        if v_name == "W0_BASELINE":
            verdicts[v_name] = "BASE"
            continue
        pp = res_port[v_name]["periods"]
        po = res_oos[v_name]["periods"]
        p_is_ok = pp["IS_H1"]["d_sharpe"] > 0 and pp["IS_H1"]["d_pnl_dd"] > 0 and pp["IS_H1"]["avg_exp"] >= 0.60
        p_oo_ok = pp["OOS_H2"]["d_sharpe"] > 0 and pp["OOS_H2"]["d_pnl_dd"] > 0 and pp["OOS_H2"]["avg_exp"] >= 0.60
        o_oo_ok = po["OOS_H2"]["d_sharpe"] >= 0 and po["OOS_H2"]["d_pnl_dd"] >= 0
        if p_is_ok and p_oo_ok and o_oo_ok:
            verdicts[v_name] = "APROVADO"
        elif p_oo_ok or (pp["FULL"]["d_sharpe"] > 0 and pp["FULL"]["d_pnl_dd"] > 0):
            verdicts[v_name] = "PARCIAL"
        else:
            verdicts[v_name] = "REPROVADO"

    return {"portfolio": res_port, "oos_trades": res_oos, "verdicts": verdicts}


def main():
    t0 = time.time()
    dr = pd.read_csv(DAILY_REGIME_CSV)
    dr_win = dr[dr["asset"] == "WIN"].sort_values("date").reset_index(drop=True)
    win_dates = dr_win["date"].astype(str).tolist()

    feat_map = build_causal_win_options_features(win_dates)
    feat_df = pd.DataFrame.from_dict(feat_map, orient="index").reset_index().rename(columns={"index": "date"})
    dr_merged = dr_win.merge(feat_df, on="date", how="inner")
    print(f"[STUDY] WIN sessões casadas: {len(dr_merged)}/{len(dr_win)} ({time.time()-t0:.1f}s)")

    port_all = pd.read_csv(PORT_DIV_CSV)
    port_win = (
        port_all[port_all["asset"] == "WIN"]
        .sort_values(["date", "exit_time", "time", "strategy_id"], kind="mergesort")
        .reset_index(drop=True)
        .merge(feat_df, on="date", how="left")
    )

    oos_all = pd.read_csv(OOS_TRADES_CSV)
    oos_win = (
        oos_all[oos_all["asset"] == "WIN"]
        .sort_values(["date", "exit_time", "time", "strategy_id"], kind="mergesort")
        .reset_index(drop=True)
        .merge(feat_df, on="date", how="left")
    )
    print(f"[STUDY] portfolio_div WIN={len(port_win)} | oos_trades WIN={len(oos_win)}")

    block_a = analyze_block_a(dr_merged)
    block_b_port = analyze_block_b(port_win)
    block_b_oos = analyze_block_b(oos_win)
    block_c = eval_block_c(port_win, oos_win)

    # ── GRÁFICO INK AZUL (3 painéis) ─────────────────────────────────────────
    plt.rcParams["font.family"] = "DejaVu Sans"
    plt.rcParams["font.weight"] = "normal"
    plt.rcParams["text.parse_math"] = False

    fig, (ax1, ax2, ax3) = plt.subplots(
        3, 1, figsize=(13.5, 12.2), gridspec_kw={"height_ratios": [1.0, 1.0, 1.3], "hspace": 0.42}
    )
    fig.patch.set_facecolor(MW_BG)
    for ax in (ax1, ax2, ax3):
        ax.set_facecolor(MW_CARD)
        ax.tick_params(colors=MW_TXT2, labelsize=9)
        for sp in ax.spines.values():
            sp.set_color(MW_GRID)
            sp.set_linewidth(0.8)
        ax.grid(True, color=MW_GRID, linestyle="-", linewidth=0.6, alpha=0.75)

    # Painel 1: Range realizado & Trend Forte por tercil de Range Implícito BOVA11
    imp_row = next((v for v in block_a["volatility"] if v["feature"] == "bova_implied_daily_range_pct"), None)
    if imp_row and imp_row.get("terciles"):
        keys_t = [k for k in ("LOW", "MID", "HIGH") if k in imp_row["terciles"]]
        lbls_t = [{"LOW": "Tercil Baixo\n(Vol Comprimida)", "MID": "Tercil Médio", "HIGH": "Tercil Alto\n(Vol Precificada)"}[k] for k in keys_t]
        rng_vals = [imp_row["terciles"][k]["avg_range_pct"] for k in keys_t]
        str_vals = [imp_row["terciles"][k]["strong_trend_pct"] for k in keys_t]
        x = np.arange(len(keys_t))
        w = 0.34
        b1 = ax1.bar(x - w / 2, rng_vals, width=w, color=MW_BLUE, label="Range Diário Médio WIN (%)")
        ax1_r = ax1.twinx()
        ax1_r.tick_params(colors=MW_GOLD, labelsize=9)
        b2 = ax1_r.bar(x + w / 2, str_vals, width=w, color=MW_GOLD, alpha=0.88, label="Freq. Trend Day Forte (%)")
        ax1.set_xticks(x)
        ax1.set_xticklabels(lbls_t, color=MW_TXT1)
        ax1.set_ylabel("Range WIN (%)", color=MW_BLUE)
        ax1_r.set_ylabel("Trend Forte (%)", color=MW_GOLD)
        ax1.set_title(
            f"Bloco A — Range Implícito BOVA11 D-1 vs Volatilidade Realizada WIN D0 (r={imp_row['pearson_range']:+.2f}, p={imp_row['pearson_p']:.4f})",
            color=MW_TXT1, fontsize=11.5, loc="left", pad=8,
        )
        for bar in b1:
            ax1.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 0.04, f"{bar.get_height():.2f}%", ha="center", va="bottom", color=MW_TXT1, fontsize=8.5)
        for bar in b2:
            ax1_r.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 0.8, f"{bar.get_height():.1f}%", ha="center", va="bottom", color=MW_GOLD, fontsize=8.5)
        ax1.set_ylim(0, max(rng_vals) * 1.28)
        ax1_r.set_ylim(0, max(str_vals) * 1.32)

    # Painel 2: Bloco B — Expectativa OOS vs IS de Alinhados vs Contra
    cat_pairs = []
    for rec in block_b_port:
        sname = rec["signal"].split(" ")[0]
        is_m = rec["periods"]["IS"]
        oo_m = rec["periods"]["OOS"]
        if "A_FAVOR" in is_m and "CONTRA" in is_m:
            cat_pairs.append((f"{sname}\nA FAVOR", is_m["A_FAVOR"]["exp"], oo_m.get("A_FAVOR", {}).get("exp", 0.0)))
            cat_pairs.append((f"{sname}\nCONTRA", is_m["CONTRA"]["exp"], oo_m.get("CONTRA", {}).get("exp", 0.0)))
        elif "VRP_POS" in is_m and "VRP_NEG" in is_m:
            cat_pairs.append(("VRP > 0", is_m["VRP_POS"]["exp"], oo_m.get("VRP_POS", {}).get("exp", 0.0)))
            cat_pairs.append(("VRP <= 0", is_m["VRP_NEG"]["exp"], oo_m.get("VRP_NEG", {}).get("exp", 0.0)))
        elif "IV_ALTA" in is_m and "IV_BAIXA" in is_m:
            cat_pairs.append(("IV Alta", is_m["IV_ALTA"]["exp"], oo_m.get("IV_ALTA", {}).get("exp", 0.0)))
            cat_pairs.append(("IV Baixa", is_m["IV_BAIXA"]["exp"], oo_m.get("IV_BAIXA", {}).get("exp", 0.0)))

    if cat_pairs:
        xp = np.arange(len(cat_pairs))
        w2 = 0.36
        ax2.bar(xp - w2 / 2, [c[1] for c in cat_pairs], width=w2, color=MW_BLUE, label="In-Sample (Jan–Jun)")
        ax2.bar(xp + w2 / 2, [c[2] for c in cat_pairs], width=w2, color=MW_GREEN, label="Out-of-Sample (Jul–Nov)")
        ax2.axhline(0, color=MW_TXT3, linewidth=0.8)
        ax2.set_xticks(xp)
        ax2.set_xticklabels([c[0] for c in cat_pairs], color=MW_TXT1, fontsize=8.5)
        ax2.set_ylabel("Expectativa (R$/1c)", color=MW_TXT2)
        ax2.set_title("Bloco B — Expectativa por Regime de Opções (IS vs OOS no Portfólio Oficial WIN)", color=MW_TXT1, fontsize=11.5, loc="left", pad=8)
        ax2.legend(loc="upper right", facecolor=MW_CHROME, edgecolor=MW_GRID, labelcolor=MW_TXT1, fontsize=8.5)

    # Painel 3: Curva acumulada W0_BASELINE vs melhores variantes no OOS (ou top FULL)
    ranked_vars = sorted(
        [v for v, _ in VARIANTS if v != "W0_BASELINE"],
        key=lambda vn: (block_c["portfolio"][vn]["periods"]["OOS_H2"]["sharpe"], block_c["portfolio"][vn]["periods"]["FULL"]["sharpe"]),
        reverse=True,
    )
    plot_list = [("W0_BASELINE", MW_TXT1, "-", 2.3)] + [
        (vn, col, ls, 1.8)
        for vn, col, ls in zip(ranked_vars[:3], [MW_GREEN, MW_BLUE, MW_GOLD], ["-", "--", "-."])
    ]
    all_win_dates_sorted = sorted(port_win["date"].unique().tolist())
    dt_idx = pd.to_datetime(all_win_dates_sorted)
    for vn, col, ls, lw in plot_list:
        mv = compute_variant_mult(port_win, vn)
        pnl_v = port_win["brl_1c"].to_numpy(dtype=np.float64) * mv
        ds = pd.Series(pnl_v, index=port_win["date"].to_numpy()).groupby(level=0).sum().reindex(all_win_dates_sorted, fill_value=0.0)
        eq = ds.cumsum()
        sh_oo = block_c["portfolio"][vn]["periods"]["OOS_H2"]["sharpe"]
        ax3.plot(dt_idx, eq.values, label=f"{vn} (PnL R$ {eq.iloc[-1]:,.0f} · OOS Sh {sh_oo:.2f})", color=col, linestyle=ls, linewidth=lw)

    ax3.axvline(pd.to_datetime("2026-07-01"), color=MW_TXT3, linestyle=":", linewidth=1.2)
    ax3.text(pd.to_datetime("2026-07-01"), ax3.get_ylim()[1] * 0.92, "  OOS Cego (Jul–Nov)", color=MW_TXT2, fontsize=8.5, va="top")
    ax3.set_title("Bloco C — Curva de Capital WIN 2026 (Baseline vs Top 3 Filtros/Sizers de Opções)", color=MW_TXT1, fontsize=11.5, loc="left", pad=8)
    ax3.set_ylabel("PnL Acumulado (R$ / 1c)", color=MW_TXT2)
    ax3.legend(loc="upper left", facecolor=MW_CHROME, edgecolor=MW_GRID, labelcolor=MW_TXT1, fontsize=8.5)
    ax3.xaxis.set_major_formatter(mdates.DateFormatter("%b/%y"))
    ax3.xaxis.set_major_locator(mdates.MonthLocator(interval=1))

    os.makedirs(ARTIFACT_DIR, exist_ok=True)
    art_png = os.path.join(ARTIFACT_DIR, "options_bluechips_win_study_2026.png")
    rep_png = os.path.join(OUT_DIR, "options_bluechips_win_study_2026.png")
    fig.savefig(art_png, dpi=160, facecolor=MW_BG, bbox_inches="tight")
    shutil.copy2(art_png, rep_png)
    plt.close(fig)

    summary = {
        "win_sessions_matched": int(len(dr_merged)),
        "portfolio_win_trades": int(len(port_win)),
        "oos_win_trades": int(len(oos_win)),
        "block_a": block_a,
        "block_b_portfolio": block_b_port,
        "block_b_oos": block_b_oos,
        "block_c": block_c,
        "chart": art_png,
    }
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    # Gera Relatório Markdown no Workspace
    lines = [
        "# Estudo Causal 1 — Direcional e Filtros via Opções (BOVA11 + 5 Blue Chips) no Painel WIN (2026)",
        "",
        f"- **Base:** `{len(dr_merged)}/230` sessões do WIN (`daily_regime_2026.csv`), `{len(port_win)}` trades do portfólio oficial (`portfolio_div_trades.csv`) e `{len(oos_win)}` trades do universo OOS (`oos_trades.csv`).",
        "- **Zero Look-Ahead:** todos os indicadores de opções atribuídos à sessão `D` vêm estritamente de `D-1 < D` (`COTAHIST_A2026.ZIP`) e `D_oi < D` (`oi_2026_top10.pkl`).",
        "",
        "## Bloco A — Poder Preditivo Diário na Sessão WIN (`D-1 → D`)",
        "",
        "### Sinais Direcionais (Retorno Abertura → Fechamento WIN)",
        "| Indicador de Opções (D-1) | n | Spearman ρ | p-valor | % Alta Tercil Inf | % Alta Tercil Sup | Spread (p.p.) |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for r in block_a["directional"]:
        lines.append(f"| {r['label']} | {r['n']} | {r['spearman_ret']:+.3f} | {r['p_value']:.4f} | {r['bot_tercile_up_pct']}% | {r['top_tercile_up_pct']}% | {r['spread_up_pp']:+.1f} |")

    lines += [
        "",
        "### Sinais de Volatilidade / Amplitude (Range Diário e Trend Day Forte)",
        "| Indicador de Opções (D-1) | n | Pearson r (Range) | p-valor | Range Tercil Baixo | Range Tercil Alto | Trend Forte Baixo → Alto |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for r in block_a["volatility"]:
        tl = r["terciles"].get("LOW", {})
        th = r["terciles"].get("HIGH", {})
        lines.append(
            f"| {r['label']} | {r['n']} | {r['pearson_range']:+.3f} | {r['pearson_p']:.4f} | "
            f"{tl.get('avg_range_pct', 0):.2f}% | {th.get('avg_range_pct', 0):.2f}% | "
            f"{tl.get('strong_trend_pct', 0):.1f}% → {th.get('strong_trend_pct', 0):.1f}% |"
        )

    lines += [
        "",
        "## Bloco C — Backtest Walk-Forward de Filtros/Sizers no Portfólio WIN (`portfolio_div_trades.csv`)",
        "",
        "| Variante | Veredito | Exp. Média | FULL Sharpe (Δ) | FULL PnL/DD (Δ) | IS Sharpe (Δ) | OOS Sharpe (Δ) | OOS PnL/DD (Δ) | Out–Nov PnL | OOS24k Sharpe (Δ) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for vn, _ in VARIANTS:
        pp = block_c["portfolio"][vn]["periods"]
        po = block_c["oos_trades"][vn]["periods"]
        v = block_c["verdicts"][vn]
        lines.append(
            f"| **{vn}** | **{v}** | {pp['FULL']['avg_exp']:.2f}x | "
            f"{pp['FULL']['sharpe']:.2f} ({pp['FULL']['d_sharpe']:+.2f}) | {pp['FULL']['pnl_dd']:.2f} ({pp['FULL']['d_pnl_dd']:+.2f}) | "
            f"{pp['IS_H1']['sharpe']:.2f} ({pp['IS_H1']['d_sharpe']:+.2f}) | "
            f"{pp['OOS_H2']['sharpe']:.2f} ({pp['OOS_H2']['d_sharpe']:+.2f}) | {pp['OOS_H2']['pnl_dd']:.2f} ({pp['OOS_H2']['d_pnl_dd']:+.2f}) | "
            f"R$ {pp['OCT_NOV']['pnl']:+,.0f} | "
            f"{po['OOS_H2']['sharpe']:.2f} ({po['OOS_H2']['d_sharpe']:+.2f}) |"
        )

    with open(OUT_MD, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    print("\n=== BLOCO A (DIRECIONAL WIN) ===")
    print(pd.DataFrame(block_a["directional"]).to_string(index=False))
    print("\n=== BLOCO A (VOLATILIDADE WIN) ===")
    for v in block_a["volatility"]:
        print(f"  {v['feature']}: r={v['pearson_range']:+.3f} (p={v['pearson_p']:.4f}) | terc={v['terciles']}")
    print("\n=== BLOCO C (PORTFOLIO WIN) ===")
    rows_c = []
    for vn, _ in VARIANTS:
        pp = block_c["portfolio"][vn]["periods"]
        po = block_c["oos_trades"][vn]["periods"]
        rows_c.append({
            "variant": vn,
            "verdict": block_c["verdicts"][vn],
            "exp": pp["FULL"]["avg_exp"],
            "full_sh": pp["FULL"]["sharpe"],
            "full_dd": pp["FULL"]["pnl_dd"],
            "is_d_sh": pp["IS_H1"]["d_sharpe"],
            "oos_d_sh": pp["OOS_H2"]["d_sharpe"],
            "oos_d_dd": pp["OOS_H2"]["d_pnl_dd"],
            "oct_nov_pnl": pp["OCT_NOV"]["pnl"],
            "oos24_d_sh": po["OOS_H2"]["d_sharpe"],
        })
    print(pd.DataFrame(rows_c).to_string(index=False))
    print(f"\nRelatorio: {OUT_MD}\nGrafico: {art_png}")


if __name__ == "__main__":
    main()
