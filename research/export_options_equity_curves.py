# -*- coding: utf-8 -*-
"""
research/export_options_equity_curves.py
========================================
Exporta as curvas de capital diárias reais (2023–2026) dos 5 Setups Validados
e do Portfólio Completo com teto operacional Cap-6 (máx. 6 posições / 2 por ativo)
em Lote Fixo (R$ 1.000/op) e Juros Compostos (5%/op, banca base R$ 20.000).

Saída: `data/reports/b3_options_validated_equity_curves.json`
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from research.bt_battery_analyze import calc_metrics
from research.bt_battery_portfolio_sim import (
    SYMBOL_LIQUIDITY_ORDER,
    _compute_release_date,
    _load_validated_trades,
    _simulate_scenario,
)
from research.plot_battery_4y_equity_curves import REPORTS_DIR, TRADES_PKL, _daily_equity_series

OTM_TRADES_PKL = os.path.join(REPORTS_DIR, "bt_otm_spreads_4y_trades.pkl")
OUT_JSON = os.path.join(REPORTS_DIR, "b3_options_validated_equity_curves.json")
BRT = ZoneInfo("America/Sao_Paulo")

NEEDED_COLS = [
    "entry_date",
    "release_date",
    "expiry",
    "year",
    "symbol",
    "setup_id",
    "setup_label",
    "is_spread",
    "exit_rule",
    "pnl_gross_1k",
    "pnl_real_1k",
    "pnl_stress_1k",
    "setup_prio",
    "sym_prio",
]

SETUP_META = {
    "BT_BULL_CALL_ITM_15DU": {
        "priority": 1,
        "name": "Trava de Alta ITM · 15 du (VRP)",
        "short_label": "Trava Alta ITM 15du",
        "category": "Direcional Alta",
        "dte_window": "13–24 du",
        "exit_rule": "TP +50% do lucro máximo ou encerrar em D-1",
        "color": "#4cc38a",
        "summary_pt": "Compra Call ITM e vende Call ATM/OTM quando as opções estão caras frente à vol realizada (VRP >= +3 e IVR >= 50%), capturando continuidade ou queda de IV.",
        "criteria_rules": [
            "Ativos líquidos (todos os 10, qualquer preço)",
            "Prazo mensal 13–24 dias úteis",
            "VRP (IV ATM - RV20) >= +3,0 pts",
            "IV Rank 60d >= 50%",
        ],
    },
    "BT_LONG_STRADDLE_35DU": {
        "priority": 2,
        "name": "Long Straddle · 21–35 du (Tendência + Vol)",
        "short_label": "Straddle 21-35du",
        "category": "Volatilidade",
        "dte_window": "19–46 du",
        "exit_rule": "TP +50% do débito ou encerrar com 5 du restantes",
        "color": "#d4a259",
        "summary_pt": "Compra Call ATM + Put ATM em ativos >= R$ 25 com tendência alinhada (EMA 20/50) e volatilidade ativa. Estendido para 19–46 du, eleva o Sharpe Cap-6 e reduz drawdown.",
        "criteria_rules": [
            "Ticket >= R$ 25,00 (HIGH_PX)",
            "Prazo estendido 19–46 dias úteis (DTE 21 + 35)",
            "Tendência EMA 20/50 alinhada (alta ou baixa)",
            "IV Rank >= 50% ou VRP >= +2,0",
        ],
    },
    "BT_BEAR_PUT_ITM_5DU": {
        "priority": 3,
        "name": "Trava de Baixa ITM · 5 du (R/R >= 0,85)",
        "short_label": "Trava Baixa ITM 5du",
        "category": "Direcional Baixa",
        "dte_window": "3–9 du",
        "exit_rule": "TP +50% do lucro máximo ou encerrar em D-1",
        "color": "#e5484d",
        "summary_pt": "Trava de baixa semanal/curta com relação risco-retorno favorável (R/R >= 0,85), oferecendo proteção rápida em pernas de queda.",
        "criteria_rules": [
            "Ticket >= R$ 25,00 (HIGH_PX)",
            "Prazo curto 3–9 dias úteis",
            "Relação Risco/Retorno >= 0,85",
            "Largura mínima líquida de book",
        ],
    },
    "BT_BULL_CALL_ATM_5DU": {
        "priority": 4,
        "name": "Trava de Alta ATM · 5 du (Vol Baixa)",
        "short_label": "Trava Alta ATM 5du",
        "category": "Direcional Alta",
        "dte_window": "3–9 du",
        "exit_rule": "TP +50% ou Stop -50% (ou encerrar em D-1)",
        "color": "#38bdf8",
        "summary_pt": "Trava de alta curta quando a IV está barata (IVR <= 35% e VRP <= 0), aproveitando movimentos explosivos sem pagar caro por prêmio. Exclui BOVA11 por Walk-Forward.",
        "criteria_rules": [
            "Ticket >= R$ 25,00 e fora de BOVA11",
            "Prazo curto 3–9 dias úteis",
            "IV Rank 60d <= 35%",
            "VRP (IV - RV20) <= 0,0",
        ],
    },
    "BT_BULL_CALL_OTM_15_35DU": {
        "priority": 5,
        "name": "Trava de Alta OTM · 15–35 du (Assimetria + VRP)",
        "short_label": "Trava Alta OTM 15-35du",
        "category": "Trava OTM",
        "dte_window": "13–45 du",
        "exit_rule": "TP +100% do débito ou Stop -50% do débito (ou D-1)",
        "color": "#a78bfa",
        "summary_pt": "Trava assimétrica OTM (1 degrau acima do ATM) aprovada em backtest de 13.441 trades (2023–2026) com retorno/risco elevado quando IV e VRP estão altos.",
        "criteria_rules": [
            "Ticket >= R$ 25,00 (HIGH_PX)",
            "Prazo 13–45 dias úteis",
            "VRP (IV - RV20) >= +3,0 pts",
            "IV Rank 60d >= 50%",
        ],
    },
}


def _series_to_points(sub_df: pd.DataFrame, col: str, base_capital: float = 0.0) -> list[dict]:
    if sub_df.empty:
        return [{"d": "2023-03-01", "eq": round(base_capital, 2), "pnl": 0.0, "dd": 0.0, "dd_pct": 0.0}]
    eq_s, dd_s = _daily_equity_series(sub_df, col)
    pts = [{"d": "2023-03-01", "eq": round(base_capital, 2), "pnl": 0.0, "dd": 0.0, "dd_pct": 0.0}]
    if base_capital > 0:
        eq_arr = base_capital + eq_s.to_numpy()
        peaks_eq = np.maximum.accumulate(np.maximum(base_capital, eq_arr))
        dd_pct_arr = ((eq_arr - peaks_eq) / peaks_eq) * 100.0
        for dt_idx, pnl_val, eq_val, dd_val, ddp in zip(eq_s.index, eq_s.to_numpy(), eq_arr, dd_s.to_numpy(), dd_pct_arr):
            pts.append(
                {
                    "d": dt_idx.strftime("%Y-%m-%d"),
                    "eq": round(float(eq_val), 2),
                    "pnl": round(float(pnl_val), 2),
                    "dd": round(float(dd_val), 2),
                    "dd_pct": round(float(ddp), 2),
                }
            )
    else:
        for dt_idx, pnl_val, dd_val in zip(eq_s.index, eq_s.to_numpy(), dd_s.to_numpy()):
            pts.append(
                {
                    "d": dt_idx.strftime("%Y-%m-%d"),
                    "eq": round(float(pnl_val), 2),
                    "pnl": round(float(pnl_val), 2),
                    "dd": round(float(dd_val), 2),
                    "dd_pct": 0.0,
                }
            )
    return pts


def _assemble_candidates() -> pd.DataFrame:
    base4 = _load_validated_trades()[NEEDED_COLS].copy()
    base4 = base4[~((base4["symbol"] == "BOVA11") & (base4["setup_id"] == "BT_BULL_CALL_ATM_5DU"))].copy()

    otm_df = pd.read_pickle(OTM_TRADES_PKL)
    otm5 = otm_df[
        (otm_df["strategy"] == "bull_call_otm_near")
        & (otm_df["tier"] == "HIGH_PX")
        & (otm_df["dte_bucket"].isin(["DTE_15", "DTE_21", "DTE_35"]))
        & (otm_df["vrp"] >= 3.0)
        & (otm_df["iv_rank60"] >= 50.0)
    ].copy()
    otm5 = otm5.sort_values(["entry_date", "symbol", "bdays"]).drop_duplicates(["entry_date", "symbol"], keep="first")
    otm5["setup_id"] = "BT_BULL_CALL_OTM_15_35DU"
    otm5["setup_label"] = "BT_BULL_CALL_OTM_15_35DU"
    otm5["is_spread"] = True
    otm5["exit_rule"] = "TP100_SL50"
    otm5["pnl_gross_1k"] = otm5["TP100_SL50_GROSS_1k"]
    otm5["pnl_real_1k"] = otm5["TP100_SL50_NET_REAL_1k"]
    otm5["pnl_stress_1k"] = otm5["TP100_SL50_NET_STRESS_1k"]
    otm5["setup_prio"] = 5
    otm5["sym_prio"] = otm5["symbol"].map(lambda s: SYMBOL_LIQUIDITY_ORDER.get(s, 99))
    otm5["release_date"] = [_compute_release_date(e, ex, "TP100_SL50") for e, ex in zip(otm5["entry_date"], otm5["expiry"])]

    bat_df = pd.read_pickle(TRADES_PKL)
    strad_raw = bat_df[
        (bat_df["strategy"] == "long_straddle")
        & (bat_df["tier"] == "HIGH_PX")
        & (bat_df["dte_bucket"].isin(["DTE_21", "DTE_35"]))
        & (bat_df["trend_bull"] | bat_df["trend_bear"])
        & ((bat_df["iv_rank60"] >= 50.0) | (bat_df["vrp"] >= 2.0))
    ].copy()
    strad_raw["setup_id"] = "BT_LONG_STRADDLE_35DU"
    strad_raw["setup_label"] = "BT_LONG_STRADDLE_35DU"
    strad_raw["is_spread"] = False
    strad_raw["exit_rule"] = "TIME_5DU"
    strad_raw["pnl_gross_1k"] = strad_raw["TIME_5DU_GROSS_1k"]
    strad_raw["pnl_real_1k"] = strad_raw["TIME_5DU_NET_REAL_1k"]
    strad_raw["pnl_stress_1k"] = strad_raw["TIME_5DU_NET_STRESS_1k"]
    strad_raw["setup_prio"] = 2
    strad_raw["sym_prio"] = strad_raw["symbol"].map(lambda x: SYMBOL_LIQUIDITY_ORDER.get(x, 99))
    strad_raw["release_date"] = [
        _compute_release_date(e, ex, "TIME_5DU") for e, ex in zip(strad_raw["entry_date"], strad_raw["expiry"])
    ]

    non_strad = base4[base4["setup_id"] != "BT_LONG_STRADDLE_35DU"]
    full = pd.concat([non_strad, strad_raw[NEEDED_COLS], otm5[NEEDED_COLS]], ignore_index=True)
    return full.sort_values(["entry_date", "setup_prio", "sym_prio", "expiry"]).reset_index(drop=True)


def main() -> None:
    candidates = _assemble_candidates()
    ref_bankroll = 20000.0

    st_fixed, ex_fixed, _ = _simulate_scenario(
        candidates,
        name="CAP6_FIXED_1K",
        description="Portfólio Cap-6 (máx. 6 posições / 2 por ativo) · Lote fixo R$ 1.000/op",
        max_total=6,
        max_per_symbol=2,
        ref_bankroll=ref_bankroll,
        compound_pct=None,
    )
    st_comp, ex_comp, _ = _simulate_scenario(
        candidates,
        name="CAP6_COMP_5PCT",
        description="Portfólio Cap-6 (máx. 6 posições / 2 por ativo) · Juros Compostos 5%/op",
        max_total=6,
        max_per_symbol=2,
        ref_bankroll=ref_bankroll,
        compound_pct=0.05,
    )

    def _pack_portfolio(stats: dict, ex_df: pd.DataFrame) -> dict:
        by_strat = {}
        for sid, grp in ex_df.groupby("setup_id"):
            by_strat[sid] = {
                "trades_taken": int(len(grp)),
                "pnl_real_brl": round(float(grp["pnl_real"].sum()), 2),
                "pnl_stress_brl": round(float(grp["pnl_stress"].sum()), 2),
                "wr": round(float((grp["pnl_real"] > 0).mean() * 100.0), 1) if len(grp) else 0.0,
            }
        return {
            "trades_candidates": stats["trades_candidates"],
            "trades_taken": stats["trades_taken"],
            "trades_skipped": stats["trades_skipped"],
            "wr": stats["win_rate"],
            "pf_real": stats["pf_real"],
            "pf_stress": stats["pf_stress"],
            "pf_oos": stats["oos_25_26"]["pf_real"],
            "pnl_real_brl": stats["pnl_real_brl"],
            "pnl_stress_brl": stats["pnl_stress_brl"],
            "max_dd_brl": stats["max_dd_brl"],
            "max_dd_pct": stats["max_dd_pct_of_bankroll"],
            "ret_dd": stats["ret_dd_ratio"],
            "sharpe": stats["sharpe_annualized_monthly"],
            "cagr_pct": stats["cagr_pct"],
            "max_conc": stats["max_concurrent"],
            "peak_risk_brl": stats["peak_allocated_risk_brl"],
            "pos_months": stats["pos_months"],
            "total_months": stats["total_months"],
            "by_year": {k: v["pnl_real"] for k, v in stats["yearly"].items()},
            "by_strategy": by_strat,
            "curve": _series_to_points(ex_df, "pnl_real", base_capital=ref_bankroll),
        }

    strategies_out = []
    for sid in sorted(SETUP_META, key=lambda k: SETUP_META[k]["priority"]):
        meta = SETUP_META[sid]
        sub = candidates[candidates["setup_id"] == sid].copy()
        m_all = calc_metrics(sub["pnl_real_1k"].to_numpy())
        m_st = calc_metrics(sub["pnl_stress_1k"].to_numpy())
        m_tr = calc_metrics(sub[sub["year"].isin([2023, 2024])]["pnl_real_1k"].to_numpy())
        m_oos = calc_metrics(sub[sub["year"].isin([2025, 2026])]["pnl_real_1k"].to_numpy())
        by_yr = {str(y): round(float(sub[sub["year"] == y]["pnl_real_1k"].sum()), 2) for y in (2023, 2024, 2025, 2026)}

        cap_fx = ex_fixed[ex_fixed["setup_id"] == sid]
        cap_cp = ex_comp[ex_comp["setup_id"] == sid]

        strategies_out.append(
            {
                "id": sid,
                **meta,
                "trades": m_all["trades"],
                "wr": m_all["win_rate"],
                "pf_real": m_all["pf"],
                "pf_stress": m_st["pf"],
                "pf_train": m_tr["pf"],
                "pf_oos": m_oos["pf"],
                "pnl_real_brl": m_all["pnl_1k"],
                "max_dd_brl": m_all["max_dd_1k"],
                "ret_dd": round(m_all["pnl_1k"] / abs(m_all["max_dd_1k"]), 2) if m_all["max_dd_1k"] < 0 else 0.0,
                "by_year": by_yr,
                "cap6_share": {
                    "trades_taken": int(len(cap_fx)),
                    "pnl_fixed_1k": round(float(cap_fx["pnl_real"].sum()), 2),
                    "pnl_compound_5pct": round(float(cap_cp["pnl_real"].sum()), 2),
                },
                "curve_fixed_1k": _series_to_points(sub, "pnl_real_1k", base_capital=0.0),
                "curve_cap6_fixed_1k": _series_to_points(cap_fx, "pnl_real", base_capital=0.0),
                "curve_cap6_compound_5pct": _series_to_points(cap_cp, "pnl_real", base_capital=0.0),
            }
        )

    payload = {
        "generated_at": datetime.now(BRT).strftime("%Y-%m-%d %H:%M:%S BRT"),
        "period": "2023-03 a 2026-11 (Walk-Forward 4 Anos)",
        "ref_bankroll_brl": ref_bankroll,
        "portfolio": {
            "fixed_1k": _pack_portfolio(st_fixed, ex_fixed),
            "compound_5pct": _pack_portfolio(st_comp, ex_comp),
        },
        "strategies": strategies_out,
        "discarded_notes": [
            {
                "name": "Long Iron Butterfly 4 pernas (Gradiente Linear)",
                "reason": "Dominada pelo Long Straddle de 2 pernas em NET_REAL e NET_STRESS devido ao custo de slippage adicional nas duas asas OTM vendidas.",
            },
            {
                "name": "Bear Put OTM sistemática isolada (near/mid/deep)",
                "reason": "Expectativa negativa como sinal automático (PF NET_REAL 0,48–0,82 em HIGH_PX). Mantida apenas para simulação/hedge manual na Grade de Opções.",
            },
        ],
    }

    os.makedirs(os.path.dirname(OUT_JSON), exist_ok=True)
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False)

    print(
        f"[OK] {OUT_JSON} salvo | "
        f"FIXED: taken={st_fixed['trades_taken']} PF={st_fixed['pf_real']} Stress={st_fixed['pf_stress']} OOS={st_fixed['oos_25_26']['pf_real']} PnL=R${st_fixed['pnl_real_brl']:.0f} DD={st_fixed['max_dd_brl']:.0f} Sharpe={st_fixed['sharpe_annualized_monthly']} CAGR={st_fixed['cagr_pct']}% | "
        f"COMP5: PF={st_comp['pf_real']} Stress={st_comp['pf_stress']} PnL=R${st_comp['pnl_real_brl']:.0f} DD={st_comp['max_dd_brl']:.0f} Sharpe={st_comp['sharpe_annualized_monthly']} CAGR={st_comp['cagr_pct']}%"
    )


if __name__ == "__main__":
    main()
