# -*- coding: utf-8 -*-
"""
research/bt_battery_analyze.py
==============================
Análise Walk-Forward (2023-24 -> 2025 -> 2026), mapas Strategy x DTE, recorte por ativo,
teste incremental da camada OI 2026, bootstrap e carteira operável final.
"""

from __future__ import annotations

import json
import math
import os
import sys

import numpy as np
import pandas as pd

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

REPORTS_DIR = os.path.join(PROJECT_ROOT, "data", "reports")
TRADES_PKL = os.path.join(REPORTS_DIR, "bt_battery_4y_trades.pkl")
SUMMARY_JSON = os.path.join(REPORTS_DIR, "bt_battery_4y_summary.json")
CANDIDATES_CSV = os.path.join(REPORTS_DIR, "bt_battery_4y_candidates.csv")

BULL_STRATS = {"bull_call_atm", "bull_call_itm", "bull_call_otm", "bull_put_credit"}
BEAR_STRATS = {"bear_put_atm", "bear_put_itm", "bear_call_credit"}
EXIT_RULES = ["D1", "TP50", "TP50_SL50", "TIME_5DU"]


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
    means = np.empty(n_boot, dtype=float)
    n = len(arr)
    for i in range(n_boot):
        sample = rng.choice(arr, size=n, replace=True)
        means[i] = float(np.mean(sample))
    return round(float(np.mean(means <= 0.0)), 4)


def pattern_mask(df: pd.DataFrame, strat: str, pattern: str) -> pd.Series:
    is_bull = strat in BULL_STRATS
    is_bear = strat in BEAR_STRATS

    if pattern == "ALL":
        return pd.Series(True, index=df.index)
    if pattern == "TREND_ALIGN":
        if is_bull:
            return df["trend_bull"]
        if is_bear:
            return df["trend_bear"]
        return ~df["trend_bull"] & ~df["trend_bear"]
    if pattern == "MACRO_TREND":
        if is_bull:
            return df["above_ema50"]
        if is_bear:
            return df["below_ema50"]
        return pd.Series(True, index=df.index)
    if pattern == "PULLBACK_MACRO":
        if is_bull:
            return df["above_ema50"] & (df["rsi14"] <= 52.0)
        if is_bear:
            return df["below_ema50"] & (df["rsi14"] >= 48.0)
        return pd.Series(False, index=df.index)
    if pattern == "TREND_LOW_IV":
        base = df["trend_bull"] if is_bull else (df["trend_bear"] if is_bear else pd.Series(True, index=df.index))
        return base & ((df["iv_rank60"] <= 50.0) | (df["vrp"] <= 5.0))
    if pattern == "TREND_HIGH_IV":
        base = df["trend_bull"] if is_bull else (df["trend_bear"] if is_bear else pd.Series(True, index=df.index))
        return base & ((df["iv_rank60"] >= 50.0) | (df["vrp"] >= 2.0))
    if pattern == "HIGH_IV_VRP":
        return (df["vrp"] >= 3.0) & (df["iv_rank60"] >= 50.0)
    if pattern == "LOW_IV_SQUEEZE":
        return (df["iv_rank60"] <= 35.0) & (df["vrp"] <= 0.0)
    if pattern == "GOOD_RR":
        if strat in ("bull_put_credit", "bear_call_credit"):
            return df["credit_width"] >= 0.25
        return df["rr_ratio"] >= 0.85
    if pattern == "TREND_GOOD_RR":
        base = df["trend_bull"] if is_bull else (df["trend_bear"] if is_bear else pd.Series(True, index=df.index))
        rr = (df["credit_width"] >= 0.25) if strat in ("bull_put_credit", "bear_call_credit") else (df["rr_ratio"] >= 0.85)
        return base & rr
    if pattern == "NO_OVERBOUGHT":
        if is_bull:
            return df["above_ema50"] & (df["rsi14"] <= 68.0)
        if is_bear:
            return df["below_ema50"] & (df["rsi14"] >= 32.0)
        return pd.Series(True, index=df.index)
    raise ValueError(pattern)


def main():
    df = pd.read_pickle(TRADES_PKL)
    print(f"[ANALYZE] Carregados {len(df)} trades | anos={sorted(df['year'].unique().tolist())} | ativos={sorted(df['symbol'].unique().tolist())}", flush=True)

    # 1. Mapa Strategy x DTE (4 anos consolidado, TP50 NET_REAL e GROSS)
    strat_dte_map = []
    for strat in sorted(df["strategy"].unique()):
        for dte in ["DTE_5", "DTE_10", "DTE_15", "DTE_21", "DTE_35"]:
            sub = df[(df["strategy"] == strat) & (df["dte_bucket"] == dte)]
            if sub.empty:
                continue
            m_real = calc_metrics(sub["TP50_NET_REAL_1k"].to_numpy())
            m_gross = calc_metrics(sub["TP50_GROSS_1k"].to_numpy())
            m_d1 = calc_metrics(sub["D1_NET_REAL_1k"].to_numpy())
            strat_dte_map.append(
                {
                    "strategy": strat,
                    "dte": dte,
                    "trades": m_real["trades"],
                    "tp50_gross_pf": m_gross["pf"],
                    "tp50_gross_ret": m_gross["avg_ret_pct"],
                    "tp50_net_pf": m_real["pf"],
                    "tp50_net_ret": m_real["avg_ret_pct"],
                    "tp50_net_pnl": m_real["pnl_1k"],
                    "tp50_net_wr": m_real["win_rate"],
                    "d1_net_pf": m_d1["pf"],
                    "d1_net_ret": m_d1["avg_ret_pct"],
                }
            )
    df_map = pd.DataFrame(strat_dte_map)

    # 2. Recorte por Ativo (4 anos consolidado, apenas travas direcionais TP50 NET_REAL + GROSS)
    asset_map = []
    for sym in sorted(df["symbol"].unique()):
        sub = df[(df["symbol"] == sym) & (df["strategy"] != "long_straddle")]
        m_real = calc_metrics(sub["TP50_NET_REAL_1k"].to_numpy())
        m_gross = calc_metrics(sub["TP50_GROSS_1k"].to_numpy())
        m_stress = calc_metrics(sub["TP50_NET_STRESS_1k"].to_numpy())
        asset_map.append(
            {
                "symbol": sym,
                "avg_spot": round(float(sub["spot"].mean()), 2),
                "avg_width": round(float(sub["width"].mean()), 2),
                "trades": m_real["trades"],
                "gross_pf": m_gross["pf"],
                "gross_ret": m_gross["avg_ret_pct"],
                "net_real_pf": m_real["pf"],
                "net_real_ret": m_real["avg_ret_pct"],
                "net_stress_pf": m_stress["pf"],
                "net_stress_ret": m_stress["avg_ret_pct"],
            }
        )
    df_assets = pd.DataFrame(asset_map).sort_values("net_real_pf", ascending=False)

    # 3. Grade Walk-Forward Completa
    patterns = [
        "ALL",
        "TREND_ALIGN",
        "MACRO_TREND",
        "PULLBACK_MACRO",
        "TREND_LOW_IV",
        "TREND_HIGH_IV",
        "HIGH_IV_VRP",
        "LOW_IV_SQUEEZE",
        "GOOD_RR",
        "TREND_GOOD_RR",
        "NO_OVERBOUGHT",
    ]
    tiers = ["ALL_10", "HIGH_PX", "LOW_PX"]
    dtes = ["DTE_5", "DTE_10", "DTE_15", "DTE_21", "DTE_35", "DTE_15_21_35"]

    candidates = []
    for strat in sorted(df["strategy"].unique()):
        sub_s = df[df["strategy"] == strat]
        for pat in patterns:
            pmask = pattern_mask(sub_s, strat, pat)
            sub_sp = sub_s[pmask]
            if len(sub_sp) < 40:
                continue
            for tier in tiers:
                sub_spt = sub_sp if tier == "ALL_10" else sub_sp[sub_sp["tier"] == tier]
                if len(sub_spt) < 40:
                    continue
                for dte in dtes:
                    if dte == "DTE_15_21_35":
                        sub_d = sub_spt[sub_spt["dte_bucket"].isin(["DTE_15", "DTE_21", "DTE_35"])]
                    else:
                        sub_d = sub_spt[sub_spt["dte_bucket"] == dte]
                    if len(sub_d) < 40:
                        continue

                    m_tr_mask = sub_d["year"].isin([2023, 2024])
                    m_va_mask = sub_d["year"] == 2025
                    m_oo_mask = sub_d["year"] == 2026
                    m_o2_mask = sub_d["year"].isin([2025, 2026])

                    for exit_r in EXIT_RULES:
                        if exit_r == "TIME_5DU" and dte in ("DTE_5", "DTE_10"):
                            continue
                        col_real = f"{exit_r}_NET_REAL_1k"
                        col_stress = f"{exit_r}_NET_STRESS_1k"
                        col_gross = f"{exit_r}_GROSS_1k"

                        tr_arr = sub_d.loc[m_tr_mask, col_real].to_numpy()
                        if len(tr_arr) < 30:
                            continue
                        m_tr = calc_metrics(tr_arr)
                        if m_tr["pf"] < 1.15 or m_tr["avg_ret_pct"] <= 0:
                            continue

                        va_arr = sub_d.loc[m_va_mask, col_real].to_numpy()
                        oo_arr = sub_d.loc[m_oo_mask, col_real].to_numpy()
                        o2_arr = sub_d.loc[m_o2_mask, col_real].to_numpy()
                        all_arr = sub_d[col_real].to_numpy()
                        stress_o2 = sub_d.loc[m_o2_mask, col_stress].to_numpy()
                        stress_all = sub_d[col_stress].to_numpy()
                        gross_all = sub_d[col_gross].to_numpy()

                        m_va = calc_metrics(va_arr)
                        m_oo = calc_metrics(oo_arr)
                        m_o2 = calc_metrics(o2_arr)
                        m_all = calc_metrics(all_arr)
                        m_str_o2 = calc_metrics(stress_o2)
                        m_str_all = calc_metrics(stress_all)
                        m_gr_all = calc_metrics(gross_all)

                        # Consistência anual
                        yr_pnls = {}
                        for y in (2023, 2024, 2025, 2026):
                            yr_pnls[y] = round(float(sub_d.loc[sub_d["year"] == y, col_real].sum()), 2)
                        pos_years = sum(1 for v in yr_pnls.values() if v > 0)

                        passed_wf = (
                            m_tr["pf"] >= 1.20
                            and m_va["pf"] >= 1.05
                            and m_oo["pf"] >= 1.05
                            and m_o2["pf"] >= 1.10
                        )
                        p_boot = bootstrap_p_gt_zero(o2_arr) if m_o2["pf"] >= 1.05 else 1.0

                        candidates.append(
                            {
                                "strategy": strat,
                                "dte": dte,
                                "pattern": pat,
                                "tier": tier,
                                "exit": exit_r,
                                "passed_wf": passed_wf,
                                "pos_years": pos_years,
                                "tr_trades": m_tr["trades"],
                                "tr_pf": m_tr["pf"],
                                "tr_ret": m_tr["avg_ret_pct"],
                                "va_trades": m_va["trades"],
                                "va_pf": m_va["pf"],
                                "va_ret": m_va["avg_ret_pct"],
                                "oo_trades": m_oo["trades"],
                                "oo_pf": m_oo["pf"],
                                "oo_ret": m_oo["avg_ret_pct"],
                                "oos2y_trades": m_o2["trades"],
                                "oos2y_pf": m_o2["pf"],
                                "oos2y_ret": m_o2["avg_ret_pct"],
                                "oos2y_dd": m_o2["max_dd_1k"],
                                "oos2y_stress_pf": m_str_o2["pf"],
                                "oos2y_boot_p": p_boot,
                                "all_trades": m_all["trades"],
                                "all_wr": m_all["win_rate"],
                                "all_pf": m_all["pf"],
                                "all_ret": m_all["avg_ret_pct"],
                                "all_pnl_1k": m_all["pnl_1k"],
                                "all_dd_1k": m_all["max_dd_1k"],
                                "all_stress_pf": m_str_all["pf"],
                                "all_gross_pf": m_gr_all["pf"],
                                "y2023": yr_pnls[2023],
                                "y2024": yr_pnls[2024],
                                "y2025": yr_pnls[2025],
                                "y2026": yr_pnls[2026],
                            }
                        )

    df_cand = pd.DataFrame(candidates)
    if not df_cand.empty:
        df_cand = df_cand.sort_values(
            ["passed_wf", "pos_years", "oos2y_pf", "all_pf"], ascending=[False, False, False, False]
        ).reset_index(drop=True)
        df_cand.to_csv(CANDIDATES_CSV, index=False)

    # 4. Teste incremental da camada OI 2026 sobre os finalistas WF (ou top OOS2Y)
    oi_tests = []
    if not df_cand.empty:
        top_for_oi = df_cand[df_cand["passed_wf"]].head(6)
        if top_for_oi.empty:
            top_for_oi = df_cand.head(6)
        for _, crow in top_for_oi.iterrows():
            st_name = crow["strategy"]
            sub = df[(df["strategy"] == st_name) & (df["year"] == 2026)]
            sub = sub[pattern_mask(sub, st_name, crow["pattern"])]
            if crow["tier"] != "ALL_10":
                sub = sub[sub["tier"] == crow["tier"]]
            if crow["dte"] == "DTE_15_21_35":
                sub = sub[sub["dte_bucket"].isin(["DTE_15", "DTE_21", "DTE_35"])]
            else:
                sub = sub[sub["dte_bucket"] == crow["dte"]]
            col_r = f"{crow['exit']}_NET_REAL_1k"
            sub_oi = sub.dropna(subset=["pcr", "spot_vs_pw", "spot_vs_cw"])
            if len(sub_oi) < 10:
                continue
            m_base = calc_metrics(sub_oi[col_r].to_numpy())
            if st_name in BULL_STRATS:
                f_aligned = sub_oi[(sub_oi["pcr"] >= 0.85) | (sub_oi["spot_vs_pw"] <= 8.0)]
                f_contra = sub_oi[~((sub_oi["pcr"] >= 0.85) | (sub_oi["spot_vs_pw"] <= 8.0))]
            elif st_name in BEAR_STRATS:
                f_aligned = sub_oi[(sub_oi["pcr"] <= 0.90) | (sub_oi["spot_vs_cw"] >= -8.0)]
                f_contra = sub_oi[~((sub_oi["pcr"] <= 0.90) | (sub_oi["spot_vs_cw"] >= -8.0))]
            else:
                continue
            oi_tests.append(
                {
                    "setup": f"{st_name} | {crow['dte']} | {crow['pattern']} | {crow['tier']} | {crow['exit']}",
                    "base_2026": m_base,
                    "oi_aligned": calc_metrics(f_aligned[col_r].to_numpy()),
                    "oi_unaligned": calc_metrics(f_contra[col_r].to_numpy()),
                }
            )

    # 5. Simulação da Carteira Operável Combinada (seleciona melhores setups distintos aprovados no WF)
    portfolio_summary = {}
    if not df_cand.empty:
        wf_ok = df_cand[df_cand["passed_wf"] & (df_cand["oos2y_stress_pf"] >= 1.02)]
        if wf_ok.empty:
            wf_ok = df_cand[df_cand["passed_wf"]]
        if not wf_ok.empty:
            # Escolhe o melhor setup por estratégia distinta (máx 3 estratégias ortogonais)
            chosen_rows = []
            seen_strat = set()
            for _, r in wf_ok.iterrows():
                if r["strategy"] in seen_strat:
                    continue
                chosen_rows.append(r)
                seen_strat.add(r["strategy"])
                if len(chosen_rows) >= 3:
                    break

            port_frames = []
            for r in chosen_rows:
                st_name = r["strategy"]
                sub = df[df["strategy"] == st_name]
                sub = sub[pattern_mask(sub, st_name, r["pattern"])]
                if r["tier"] != "ALL_10":
                    sub = sub[sub["tier"] == r["tier"]]
                if r["dte"] == "DTE_15_21_35":
                    sub = sub[sub["dte_bucket"].isin(["DTE_15", "DTE_21", "DTE_35"])]
                else:
                    sub = sub[sub["dte_bucket"] == r["dte"]]
                sub = sub.copy()
                sub["port_real"] = sub[f"{r['exit']}_NET_REAL_1k"]
                sub["port_stress"] = sub[f"{r['exit']}_NET_STRESS_1k"]
                sub["port_gross"] = sub[f"{r['exit']}_GROSS_1k"]
                sub["setup_tag"] = f"{st_name}|{r['dte']}|{r['pattern']}|{r['tier']}|{r['exit']}"
                port_frames.append(sub)

            df_port = pd.concat(port_frames, ignore_index=True).sort_values("entry_date").reset_index(drop=True)
            by_year = {}
            for y in (2023, 2024, 2025, 2026):
                sub_y = df_port[df_port["year"] == y]
                by_year[str(y)] = {
                    "net_real": calc_metrics(sub_y["port_real"].to_numpy()),
                    "net_stress": calc_metrics(sub_y["port_stress"].to_numpy()),
                }
            portfolio_summary = {
                "setups": [c.to_dict() for c in chosen_rows],
                "all_4y_gross": calc_metrics(df_port["port_gross"].to_numpy()),
                "all_4y_net_real": calc_metrics(df_port["port_real"].to_numpy()),
                "all_4y_net_stress": calc_metrics(df_port["port_stress"].to_numpy()),
                "oos_2025_2026_net_real": calc_metrics(df_port[df_port["year"].isin([2025, 2026])]["port_real"].to_numpy()),
                "oos_2025_2026_boot_p": bootstrap_p_gt_zero(df_port[df_port["year"].isin([2025, 2026])]["port_real"].to_numpy()),
                "by_year": by_year,
            }

    summary = {
        "total_trades_simulated": int(len(df)),
        "strat_dte_map": strat_dte_map,
        "asset_map": df_assets.to_dict("records"),
        "wf_passed_count": int(df_cand["passed_wf"].sum()) if not df_cand.empty else 0,
        "top_wf_candidates": df_cand.head(20).to_dict("records") if not df_cand.empty else [],
        "oi_2026_tests": oi_tests,
        "portfolio": portfolio_summary,
    }
    with open(SUMMARY_JSON, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    print("\n=== MAPA STRATEGY x DTE (TP50 NET_REAL 4 ANOS) ===")
    print(df_map.to_string(index=False))

    print("\n=== RECORTE POR ATIVO (TRAVAS DIRECIONAIS 4 ANOS) ===")
    print(df_assets.to_string(index=False))

    print(f"\n=== CANDIDATOS APROVADOS NO WALK-FORWARD (2023-24 -> 2025 -> 2026): {summary['wf_passed_count']} ===")
    if not df_cand.empty:
        cols = ["strategy", "dte", "pattern", "tier", "exit", "passed_wf", "pos_years", "tr_pf", "va_pf", "oo_pf", "oos2y_pf", "oos2y_stress_pf", "oos2y_boot_p", "all_trades", "all_wr", "all_pf", "all_pnl_1k", "all_dd_1k"]
        print(df_cand[cols].head(20).to_string(index=False))

    print("\n=== TESTE INCREMENTAL OI 2026 ===")
    for ot in oi_tests:
        print(f"  {ot['setup']}: base={ot['base_2026']} | aligned={ot['oi_aligned']} | unaligned={ot['oi_unaligned']}")

    if portfolio_summary:
        print("\n=== CARTEIRA OPERÁVEL COMBINADA (4 ANOS) ===")
        print("  All 4Y Gross     :", portfolio_summary["all_4y_gross"])
        print("  All 4Y Net Real  :", portfolio_summary["all_4y_net_real"])
        print("  All 4Y Net Stress:", portfolio_summary["all_4y_net_stress"])
        print("  OOS 25+26 Real   :", portfolio_summary["oos_2025_2026_net_real"], "boot_p=", portfolio_summary["oos_2025_2026_boot_p"])
        for y, yinfo in portfolio_summary["by_year"].items():
            print(f"    {y}: real={yinfo['net_real']} | stress={yinfo['net_stress']}")


if __name__ == "__main__":
    main()
