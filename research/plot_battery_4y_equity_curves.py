# -*- coding: utf-8 -*-
"""
research/plot_battery_4y_equity_curves.py
==========================================
Gera curvas de capital acumuladas, drawdown e matriz Ativo x Estratégia (2023–2026)
para os 4 Setups Validados no Walk-Forward, em padrão visual Magic Walls Ink Azul.
"""

from __future__ import annotations

import json
import os
import shutil
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from research.bt_battery_analyze import calc_metrics, pattern_mask

TRADES_PKL = os.path.join(PROJECT_ROOT, "data", "reports", "bt_battery_4y_trades.pkl")
REPORTS_DIR = os.path.join(PROJECT_ROOT, "data", "reports")
ARTIFACT_DIR = r"C:\Users\ryzen\.gemini\antigravity\brain\e2411bdc-9ae6-43b1-bd76-6473cc3fa5db"
OUT_JSON = os.path.join(REPORTS_DIR, "bt_battery_4y_equity_breakdown.json")

# Paleta Magic Walls Ink Azul (foscas, sem neon)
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

SETUPS_DEF = [
    {
        "id": "BT_BULL_CALL_ITM_15DU",
        "label": "Trava Alta ITM 15du (VRP)",
        "strategy": "bull_call_itm",
        "dte": "DTE_15",
        "pattern": "HIGH_IV_VRP",
        "tier": "ALL_10",
        "exit": "TP50",
        "color": MW_GREEN,
        "is_spread": True,
    },
    {
        "id": "BT_BULL_CALL_ATM_5DU",
        "label": "Trava Alta ATM 5du (Vol Baixa)",
        "strategy": "bull_call_atm",
        "dte": "DTE_5",
        "pattern": "LOW_IV_SQUEEZE",
        "tier": "HIGH_PX",
        "exit": "TP50_SL50",
        "color": MW_BLUE,
        "is_spread": True,
    },
    {
        "id": "BT_BEAR_PUT_ITM_5DU",
        "label": "Trava Baixa ITM 5du (R/R >= 0,85)",
        "strategy": "bear_put_itm",
        "dte": "DTE_5",
        "pattern": "GOOD_RR",
        "tier": "HIGH_PX",
        "exit": "TP50",
        "color": MW_RED,
        "is_spread": True,
    },
    {
        "id": "BT_LONG_STRADDLE_35DU",
        "label": "Long Straddle 35du (Tendência+IV)",
        "strategy": "long_straddle",
        "dte": "DTE_35",
        "pattern": "TREND_HIGH_IV",
        "tier": "HIGH_PX",
        "exit": "TIME_5DU",
        "color": MW_GOLD,
        "is_spread": False,
    },
]


def _style_ax(ax):
    ax.set_facecolor(MW_CARD)
    ax.tick_params(colors=MW_TXT2, labelsize=9)
    for spine in ax.spines.values():
        spine.set_color(MW_GRID)
        spine.set_linewidth(0.8)
    ax.grid(True, color=MW_GRID, linestyle="-", linewidth=0.6, alpha=0.75)


def _daily_equity_series(sub_df: pd.DataFrame, col: str) -> tuple[pd.Series, pd.Series]:
    """Agrega PnL por entry_date em ordem cronológica e devolve (equity_s, drawdown_s)."""
    if sub_df.empty:
        return pd.Series(dtype=float), pd.Series(dtype=float)
    daily = sub_df.groupby("entry_date", as_index=True)[col].sum().sort_index()
    daily.index = pd.to_datetime(daily.index)
    eq = daily.cumsum()
    peaks = np.maximum.accumulate(np.maximum(0.0, eq.to_numpy()))
    dd = pd.Series(eq.to_numpy() - peaks, index=eq.index)
    return eq, dd


def _save_both(fig, filename: str) -> str:
    os.makedirs(ARTIFACT_DIR, exist_ok=True)
    os.makedirs(REPORTS_DIR, exist_ok=True)
    art_path = os.path.join(ARTIFACT_DIR, filename)
    rep_path = os.path.join(REPORTS_DIR, filename)
    fig.savefig(art_path, dpi=160, facecolor=MW_BG, bbox_inches="tight")
    shutil.copy2(art_path, rep_path)
    plt.close(fig)
    return art_path


def main():
    df = pd.read_pickle(TRADES_PKL)
    plt.rcParams["font.family"] = "DejaVu Sans"
    plt.rcParams["font.weight"] = "normal"

    setup_frames: dict[str, pd.DataFrame] = {}
    strategy_stats: list[dict] = []

    for sdef in SETUPS_DEF:
        sub = df[df["strategy"] == sdef["strategy"]]
        sub = sub[pattern_mask(sub, sdef["strategy"], sdef["pattern"])]
        if sdef["tier"] != "ALL_10":
            sub = sub[sub["tier"] == sdef["tier"]]
        sub = sub[sub["dte_bucket"] == sdef["dte"]].copy()
        sub["setup_id"] = sdef["id"]
        sub["setup_label"] = sdef["label"]
        sub["pnl_gross"] = sub[f"{sdef['exit']}_GROSS_1k"]
        sub["pnl_real"] = sub[f"{sdef['exit']}_NET_REAL_1k"]
        sub["pnl_stress"] = sub[f"{sdef['exit']}_NET_STRESS_1k"]
        sub = sub.sort_values("entry_date").reset_index(drop=True)
        setup_frames[sdef["id"]] = sub

        m_real = calc_metrics(sub["pnl_real"].to_numpy())
        m_stress = calc_metrics(sub["pnl_stress"].to_numpy())
        m_oos = calc_metrics(sub[sub["year"].isin([2025, 2026])]["pnl_real"].to_numpy())
        strategy_stats.append(
            {
                "id": sdef["id"],
                "label": sdef["label"],
                "trades": m_real["trades"],
                "win_rate": m_real["win_rate"],
                "pnl_real": m_real["pnl_1k"],
                "pf_real": m_real["pf"],
                "max_dd_real": m_real["max_dd_1k"],
                "pnl_stress": m_stress["pnl_1k"],
                "pf_stress": m_stress["pf"],
                "oos_trades": m_oos["trades"],
                "oos_pnl": m_oos["pnl_1k"],
                "oos_pf": m_oos["pf"],
            }
        )

    df_spreads = pd.concat(
        [setup_frames[s["id"]] for s in SETUPS_DEF if s["is_spread"]], ignore_index=True
    ).sort_values("entry_date")
    df_all4 = pd.concat(list(setup_frames.values()), ignore_index=True).sort_values("entry_date")

    # ── GRÁFICO 1: Curvas de Capital por Estratégia + Carteira & Drawdown ────
    fig, (ax1, ax2) = plt.subplots(
        2, 1, figsize=(13.5, 8.2), gridspec_kw={"height_ratios": [2.4, 1.0]}, sharex=True
    )
    fig.patch.set_facecolor(MW_BG)
    _style_ax(ax1)
    _style_ax(ax2)

    for sdef in SETUPS_DEF:
        eq, _ = _daily_equity_series(setup_frames[sdef["id"]], "pnl_real")
        ax1.plot(eq.index, eq.values, label=f"{sdef['label']} (R$ {eq.iloc[-1]:,.0f})", color=sdef["color"], linewidth=1.9, alpha=0.92)

    eq_spr, dd_spr = _daily_equity_series(df_spreads, "pnl_real")
    _, dd_spr_stress = _daily_equity_series(df_spreads, "pnl_stress")
    eq_all4, _ = _daily_equity_series(df_all4, "pnl_real")

    ax1.plot(eq_spr.index, eq_spr.values, label=f"Carteira Pura Travas 3 Setups (R$ {eq_spr.iloc[-1]:,.0f})", color=MW_TXT1, linewidth=2.5)
    ax1.plot(eq_all4.index, eq_all4.values, label=f"Carteira Completa 4 Setups (R$ {eq_all4.iloc[-1]:,.0f})", color=MW_PURPLE, linewidth=2.0, linestyle="--")

    # Separadores Walk-Forward
    for dt_split, txt in [("2025-01-01", "Validação 2025"), ("2026-01-01", "OOS Cego 2026")]:
        xdt = pd.to_datetime(dt_split)
        ax1.axvline(xdt, color=MW_TXT3, linestyle=":", linewidth=1.1)
        ax2.axvline(xdt, color=MW_TXT3, linestyle=":", linewidth=1.1)
        ax1.text(xdt, ax1.get_ylim()[1] * 0.94, f"  {txt}", color=MW_TXT2, fontsize=8.5, va="top")

    ax1.axhline(0, color=MW_TXT3, linewidth=0.8, alpha=0.5)
    ax1.set_title("Curvas de Capital por Estratégia (2023–2026 · Líquido Real · Risco Fixo R$ 1.000/op)", color=MW_TXT1, fontsize=12.5, loc="left", pad=10)
    ax1.set_ylabel("Capital Acumulado (R$)", color=MW_TXT2, fontsize=10)
    ax1.legend(loc="upper left", facecolor=MW_CHROME, edgecolor=MW_GRID, labelcolor=MW_TXT1, fontsize=8.8)

    ax2.fill_between(dd_spr.index, dd_spr.values, 0, color=MW_BLUE, alpha=0.22, label=f"Drawdown Net Real (Máx R$ {dd_spr.min():,.0f})")
    ax2.plot(dd_spr.index, dd_spr.values, color=MW_BLUE, linewidth=1.3)
    ax2.plot(dd_spr_stress.index, dd_spr_stress.values, color=MW_RED, linewidth=1.2, linestyle="--", label=f"Drawdown Net Stress (Máx R$ {dd_spr_stress.min():,.0f})")
    ax2.set_ylabel("Drawdown (R$)", color=MW_TXT2, fontsize=10)
    ax2.legend(loc="lower left", facecolor=MW_CHROME, edgecolor=MW_GRID, labelcolor=MW_TXT1, fontsize=8.5)
    ax2.xaxis.set_major_formatter(mdates.DateFormatter("%b/%y"))
    ax2.xaxis.set_major_locator(mdates.MonthLocator(interval=3))

    p_strat = _save_both(fig, "equity_by_strategy_4y.png")

    # ── GRÁFICO 2: Curvas por Ativo HIGH_PX + Ranking dos 10 Ativos ──────────
    asset_stats: list[dict] = []
    for sym in sorted(df["symbol"].unique()):
        sub_a = df_all4[df_all4["symbol"] == sym]
        m_r = calc_metrics(sub_a["pnl_real"].to_numpy())
        m_s = calc_metrics(sub_a["pnl_stress"].to_numpy())
        m_o = calc_metrics(sub_a[sub_a["year"].isin([2025, 2026])]["pnl_real"].to_numpy())
        asset_stats.append(
            {
                "symbol": sym,
                "trades": m_r["trades"],
                "win_rate": m_r["win_rate"],
                "pnl_real": m_r["pnl_1k"],
                "pf_real": m_r["pf"],
                "max_dd_real": m_r["max_dd_1k"],
                "pnl_stress": m_s["pnl_1k"],
                "pf_stress": m_s["pf"],
                "oos_trades": m_o["trades"],
                "oos_pnl": m_o["pnl_1k"],
                "oos_pf": m_o["pf"],
            }
        )
    asset_stats.sort(key=lambda x: x["pnl_real"], reverse=True)

    fig2, (bx1, bx2) = plt.subplots(
        2, 1, figsize=(13.5, 8.6), gridspec_kw={"height_ratios": [1.8, 1.3]}
    )
    fig2.patch.set_facecolor(MW_BG)
    _style_ax(bx1)
    _style_ax(bx2)

    asset_colors = {
        "PETR4": MW_GREEN,
        "ITUB4": MW_BLUE,
        "VALE3": MW_GOLD,
        "BBAS3": MW_PURPLE,
        "BOVA11": MW_RED,
    }
    for sym, col in asset_colors.items():
        sub_sym = df_all4[df_all4["symbol"] == sym]
        eq_sym, _ = _daily_equity_series(sub_sym, "pnl_real")
        if not eq_sym.empty:
            bx1.plot(eq_sym.index, eq_sym.values, label=f"{sym} (n={len(sub_sym)} · R$ {eq_sym.iloc[-1]:,.0f})", color=col, linewidth=2.0)

    for dt_split, txt in [("2025-01-01", "Validação 2025"), ("2026-01-01", "OOS Cego 2026")]:
        xdt = pd.to_datetime(dt_split)
        bx1.axvline(xdt, color=MW_TXT3, linestyle=":", linewidth=1.1)
        bx1.text(xdt, bx1.get_ylim()[1] * 0.94, f"  {txt}", color=MW_TXT2, fontsize=8.5, va="top")

    bx1.axhline(0, color=MW_TXT3, linewidth=0.8, alpha=0.5)
    bx1.set_title("Curva de Capital por Ativo (Top 5 >= R$ 25 · 4 Setups Validados · Líquido Real)", color=MW_TXT1, fontsize=12.5, loc="left", pad=10)
    bx1.set_ylabel("Capital Acumulado (R$)", color=MW_TXT2, fontsize=10)
    bx1.legend(loc="upper left", facecolor=MW_CHROME, edgecolor=MW_GRID, labelcolor=MW_TXT1, fontsize=8.8)
    bx1.xaxis.set_major_formatter(mdates.DateFormatter("%b/%y"))
    bx1.xaxis.set_major_locator(mdates.MonthLocator(interval=3))

    # Barras horizontais dos 10 ativos
    syms_bar = [a["symbol"] for a in reversed(asset_stats)]
    vals_bar = [a["pnl_real"] for a in reversed(asset_stats)]
    bar_cols = [MW_GREEN if v >= 0 else MW_RED for v in vals_bar]
    bars = bx2.barh(syms_bar, vals_bar, color=bar_cols, height=0.62, edgecolor=MW_GRID)
    bx2.axvline(0, color=MW_TXT3, linewidth=0.9)
    bx2.set_title("Resultado Líquido 4 Anos por Ativo (Todos os 10 ativos nos Setups Validados)", color=MW_TXT1, fontsize=11.5, loc="left", pad=8)
    bx2.set_xlabel("PnL Acumulado 4 Anos (R$ · Risco 1.000 por operação)", color=MW_TXT2, fontsize=10)
    for bar, st in zip(bars, reversed(asset_stats)):
        w = bar.get_width()
        offset = 350 if w >= 0 else -350
        ha = "left" if w >= 0 else "right"
        bx2.text(
            w + offset,
            bar.get_y() + bar.get_height() / 2,
            f"R$ {w:,.0f} (PF {st['pf_real']:.2f} · n={st['trades']})",
            va="center",
            ha=ha,
            color=MW_TXT1,
            fontsize=8.5,
        )
    bx2.set_xlim(min(min(vals_bar) - 5500, -4000), max(vals_bar) + 8500)

    p_asset = _save_both(fig2, "equity_by_asset_4y.png")

    # ── GRÁFICO 3: Heatmap Matriz 10 Ativos x 4 Setups Validados ─────────────
    syms_order = [a["symbol"] for a in asset_stats]
    setup_ids = [s["id"] for s in SETUPS_DEF]
    setup_short = ["Trava Alta\nITM 15du", "Trava Alta\nATM 5du", "Trava Baixa\nITM 5du", "Long Straddle\n35du"]

    mat_pnl = np.full((len(syms_order), len(setup_ids)), np.nan)
    cell_labels = [["" for _ in setup_ids] for _ in syms_order]
    matrix_records = []

    for i, sym in enumerate(syms_order):
        for j, sid in enumerate(setup_ids):
            sub_c = setup_frames[sid]
            sub_c = sub_c[sub_c["symbol"] == sym]
            if sub_c.empty:
                cell_labels[i][j] = "n=0\n(Tier <25)"
                continue
            mc = calc_metrics(sub_c["pnl_real"].to_numpy())
            mat_pnl[i, j] = mc["pnl_1k"]
            cell_labels[i][j] = f"R$ {mc['pnl_1k']:+,.0f}\nPF {mc['pf']:.2f} · n={mc['trades']}"
            matrix_records.append({"symbol": sym, "setup_id": sid, **mc})

    fig3, cx = plt.subplots(figsize=(11.5, 7.2))
    fig3.patch.set_facecolor(MW_BG)
    cx.set_facecolor(MW_CARD)
    vmax = max(abs(np.nanmin(mat_pnl)), abs(np.nanmax(mat_pnl)), 5000.0)
    cmap = plt.cm.RdYlGn
    cmap.set_bad(color=MW_CHROME)
    masked = np.ma.masked_invalid(mat_pnl)
    cx.imshow(masked, cmap=cmap, vmin=-vmax * 0.75, vmax=vmax * 0.75, aspect="auto", alpha=0.82)

    cx.set_xticks(range(len(setup_ids)))
    cx.set_xticklabels(setup_short, color=MW_TXT1, fontsize=10)
    cx.set_yticks(range(len(syms_order)))
    cx.set_yticklabels(syms_order, color=MW_TXT1, fontsize=10)
    cx.set_title("Matriz Ativo × Setup Validado (PnL Líquido Real 4 Anos · Risco R$ 1.000/op)", color=MW_TXT1, fontsize=12, pad=12)

    for i in range(len(syms_order)):
        for j in range(len(setup_ids)):
            val = mat_pnl[i, j]
            txt_col = MW_TXT3 if np.isnan(val) else "#070a10"
            cx.text(j, i, cell_labels[i][j], ha="center", va="center", color=txt_col, fontsize=8.6, fontweight="medium")

    for edge, spine in cx.spines.items():
        spine.set_color(MW_GRID)

    p_heat = _save_both(fig3, "heatmap_asset_x_strategy_4y.png")

    payload = {
        "charts": {
            "strategy": p_strat,
            "asset": p_asset,
            "heatmap": p_heat,
        },
        "by_strategy": strategy_stats,
        "by_asset": asset_stats,
        "matrix": matrix_records,
    }
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    print("=== POR ESTRATEGIA ===")
    print(pd.DataFrame(strategy_stats).to_string(index=False))
    print("\n=== POR ATIVO ===")
    print(pd.DataFrame(asset_stats).to_string(index=False))
    print("\nCharts saved:", p_strat, "|", p_asset, "|", p_heat)


if __name__ == "__main__":
    main()
