# -*- coding: utf-8 -*-
"""
research/bt_battery_portfolio_sim.py
====================================
Simulação causal dia a dia com controle de simultaneidade (teto de posições abertas),
teto por ativo, filtro diagnóstico BOVA11 ATM 5du e dimensionamento de banca (fixo vs
juros compostos 5%/trade) nos 4 Setups Validados no Walk-Forward (2023–2026).

Premissa conservadora de ocupação de slot:
- Para setups com saída TP50 / TP50_SL50: a operação ocupa 1 slot desde `entry_date`
  até `expiry` (`entry_date <= d < expiry`), sendo liberada na data `expiry`.
- Para `TIME_5DU` (`BT_LONG_STRADDLE_35DU`): ocupa 1 slot até
  `max(entry_date + 1 dia, expiry - 7 dias corridos)` (~5 dias úteis antes do vencimento).
Na prática ao vivo, saídas antecipadas por TP/SL liberam caixa ainda mais cedo.
"""

from __future__ import annotations

import json
import math
import os
import sys
from datetime import date, timedelta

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
from research.plot_battery_4y_equity_curves import (
    ARTIFACT_DIR,
    MW_BG,
    MW_BLUE,
    MW_CARD,
    MW_CHROME,
    MW_GOLD,
    MW_GREEN,
    MW_GRID,
    MW_PURPLE,
    MW_RED,
    MW_TXT1,
    MW_TXT2,
    MW_TXT3,
    REPORTS_DIR,
    SETUPS_DEF,
    TRADES_PKL,
    _daily_equity_series,
    _save_both,
    _style_ax,
)

OUT_SIM_JSON = os.path.join(REPORTS_DIR, "bt_battery_4y_portfolio_sim.json")

# Prioridade causal (sem look-ahead): Setup com maior consistência primeiro; desempate por liquidez B3.
SETUP_PRIORITY = {
    "BT_BULL_CALL_ITM_15DU": 1,
    "BT_LONG_STRADDLE_35DU": 2,
    "BT_BEAR_PUT_ITM_5DU": 3,
    "BT_BULL_CALL_ATM_5DU": 4,
}
SYMBOL_LIQUIDITY_ORDER = {
    "PETR4": 1,
    "VALE3": 2,
    "ITUB4": 3,
    "BBAS3": 4,
    "BOVA11": 5,
    "ABEV3": 6,
    "B3SA3": 7,
    "BBDC4": 8,
    "CSAN3": 9,
    "MGLU3": 10,
}

ALL_MONTHS = pd.period_range("2023-03", "2026-11", freq="M")


def _compute_release_date(entry_iso: str, exp_iso: str, exit_rule: str) -> str:
    if exit_rule == "TIME_5DU":
        ent_dt = date.fromisoformat(entry_iso)
        exp_dt = date.fromisoformat(exp_iso)
        rel_dt = max(ent_dt + timedelta(days=1), exp_dt - timedelta(days=7))
        return rel_dt.isoformat()
    return exp_iso


def _load_validated_trades() -> pd.DataFrame:
    df = pd.read_pickle(TRADES_PKL)
    frames = []
    for sdef in SETUPS_DEF:
        sub = df[df["strategy"] == sdef["strategy"]]
        sub = sub[pattern_mask(sub, sdef["strategy"], sdef["pattern"])]
        if sdef["tier"] != "ALL_10":
            sub = sub[sub["tier"] == sdef["tier"]]
        sub = sub[sub["dte_bucket"] == sdef["dte"]].copy()
        sub["setup_id"] = sdef["id"]
        sub["setup_label"] = sdef["label"]
        sub["is_spread"] = sdef["is_spread"]
        sub["exit_rule"] = sdef["exit"]
        sub["pnl_gross_1k"] = sub[f"{sdef['exit']}_GROSS_1k"]
        sub["pnl_real_1k"] = sub[f"{sdef['exit']}_NET_REAL_1k"]
        sub["pnl_stress_1k"] = sub[f"{sdef['exit']}_NET_STRESS_1k"]
        sub["setup_prio"] = SETUP_PRIORITY[sdef["id"]]
        sub["sym_prio"] = sub["symbol"].map(lambda s: SYMBOL_LIQUIDITY_ORDER.get(s, 99))
        sub["release_date"] = [
            _compute_release_date(e, ex, sdef["exit"])
            for e, ex in zip(sub["entry_date"], sub["expiry"])
        ]
        frames.append(sub)
    out = pd.concat(frames, ignore_index=True)
    out = out.sort_values(["entry_date", "setup_prio", "sym_prio", "expiry"]).reset_index(drop=True)
    return out


def _simulate_scenario(
    candidates: pd.DataFrame,
    *,
    name: str,
    description: str,
    max_total: int | None,
    max_per_symbol: int | None,
    ref_bankroll: float,
    compound_pct: float | None = None,
    compound_min_risk: float = 250.0,
    compound_max_risk: float = 2500.0,
) -> tuple[dict, pd.DataFrame, pd.DataFrame]:
    """Executa simulação causal dia a dia e devolve (stats_dict, executed_df, daily_risk_df)."""
    ordered = candidates.sort_values(["entry_date", "setup_prio", "sym_prio", "expiry"]).reset_index(drop=True)

    # Estado causal separado para NET_REAL e NET_STRESS quando há juros compostos
    open_slots: list[dict] = []
    realized_real = ref_bankroll
    realized_stress = ref_bankroll
    taken_rows: list[dict] = []
    skipped_count = 0

    for row in ordered.itertuples(index=False):
        ent_d = row.entry_date
        # Libera operações cuja janela já encerrou até `ent_d`
        still_open = []
        for slot in open_slots:
            if slot["release_date"] <= ent_d:
                realized_real += slot["pnl_real"]
                realized_stress += slot["pnl_stress"]
            else:
                still_open.append(slot)
        open_slots = still_open

        if max_total is not None and len(open_slots) >= max_total:
            skipped_count += 1
            continue

        if max_per_symbol is not None:
            sym_open = sum(1 for slot in open_slots if slot["symbol"] == row.symbol)
            if sym_open >= max_per_symbol:
                skipped_count += 1
                continue

        if compound_pct is not None:
            risk_real = min(compound_max_risk, max(compound_min_risk, compound_pct * max(realized_real, 0.0)))
            risk_stress = min(compound_max_risk, max(compound_min_risk, compound_pct * max(realized_stress, 0.0)))
        else:
            risk_real = 1000.0
            risk_stress = 1000.0

        pnl_real = float(row.pnl_real_1k) * (risk_real / 1000.0)
        pnl_stress = float(row.pnl_stress_1k) * (risk_stress / 1000.0)
        pnl_gross = float(row.pnl_gross_1k) * (risk_real / 1000.0)

        open_slots.append(
            {
                "symbol": row.symbol,
                "release_date": row.release_date,
                "risk_real": risk_real,
                "pnl_real": pnl_real,
                "pnl_stress": pnl_stress,
            }
        )

        taken_rows.append(
            {
                "entry_date": ent_d,
                "release_date": row.release_date,
                "expiry": row.expiry,
                "year": int(row.year),
                "symbol": row.symbol,
                "setup_id": row.setup_id,
                "risk_real": round(risk_real, 2),
                "risk_stress": round(risk_stress, 2),
                "pnl_real": round(pnl_real, 2),
                "pnl_stress": round(pnl_stress, 2),
                "pnl_gross": round(pnl_gross, 2),
            }
        )

    exec_df = pd.DataFrame(taken_rows)

    # Série diária de posições simultâneas e risco alocado em todas as datas de entrada + liberação
    all_bdays = pd.bdate_range("2023-03-30", "2026-11-27").strftime("%Y-%m-%d").tolist()
    daily_counts = []
    daily_risks = []
    for d in all_bdays:
        mask = (exec_df["entry_date"] <= d) & (exec_df["release_date"] > d)
        cnt = int(mask.sum())
        rsk = float(exec_df.loc[mask, "risk_real"].sum()) if cnt > 0 else 0.0
        daily_counts.append(cnt)
        daily_risks.append(rsk)
    daily_risk_df = pd.DataFrame(
        {"date": pd.to_datetime(all_bdays), "open_positions": daily_counts, "allocated_risk": daily_risks}
    )

    active_counts = [c for c in daily_counts if c > 0]
    p90_conc = int(np.percentile(active_counts, 90)) if active_counts else 0
    max_conc = int(max(daily_counts)) if daily_counts else 0
    peak_risk = float(max(daily_risks)) if daily_risks else 0.0

    # Estatísticas de trade
    arr_real = exec_df["pnl_real"].to_numpy()
    arr_stress = exec_df["pnl_stress"].to_numpy()
    n_taken = int(len(exec_df))
    n_total = int(len(ordered))

    wins = arr_real[arr_real > 0]
    losses = arr_real[arr_real < 0]
    win_rate = round((len(wins) / n_taken) * 100.0, 1) if n_taken else 0.0
    avg_win = round(float(np.mean(wins)), 2) if len(wins) else 0.0
    avg_loss = round(float(np.mean(losses)), 2) if len(losses) else 0.0
    payoff = round(avg_win / abs(avg_loss), 2) if avg_loss < 0 else 0.0
    expectancy = round(float(np.mean(arr_real)), 2) if n_taken else 0.0

    pos_sum = float(np.sum(wins))
    neg_sum = float(np.abs(np.sum(losses)))
    pf_real = round(pos_sum / neg_sum, 2) if neg_sum > 0 else 0.0

    pos_st = float(np.sum(arr_stress[arr_stress > 0]))
    neg_st = float(np.abs(np.sum(arr_stress[arr_stress < 0])))
    pf_stress = round(pos_st / neg_st, 2) if neg_st > 0 else 0.0

    pnl_real_total = round(float(np.sum(arr_real)), 2)
    pnl_stress_total = round(float(np.sum(arr_stress)), 2)

    # Curva diária e Drawdown
    eq_ser, dd_ser = _daily_equity_series(exec_df, "pnl_real")
    max_dd_brl = round(float(dd_ser.min()), 2) if not dd_ser.empty else 0.0
    ret_dd = round(pnl_real_total / abs(max_dd_brl), 2) if max_dd_brl < 0 else 0.0

    # Estatísticas mensais (45 meses contínuos 2023-03 .. 2026-11)
    exec_df["ym"] = pd.to_datetime(exec_df["entry_date"]).dt.to_period("M")
    m_counts = exec_df.groupby("ym").size().reindex(ALL_MONTHS, fill_value=0)
    m_pnls = exec_df.groupby("ym")["pnl_real"].sum().reindex(ALL_MONTHS, fill_value=0.0)

    if compound_pct is not None:
        eq_start = ref_bankroll
        m_rets = []
        for mp in m_pnls.values:
            m_rets.append((float(mp) / max(eq_start, 1.0)) * 100.0)
            eq_start += float(mp)
        m_ret_arr = np.array(m_rets, dtype=float)
        # Max DD em % sobre o pico da banca
        eq_curve = ref_bankroll + eq_ser.to_numpy()
        peaks_eq = np.maximum.accumulate(np.maximum(ref_bankroll, eq_curve))
        max_dd_pct = round(float(np.min((eq_curve - peaks_eq) / peaks_eq) * 100.0), 2) if len(eq_curve) else 0.0
    else:
        m_ret_arr = (m_pnls.to_numpy() / ref_bankroll) * 100.0
        max_dd_pct = round((max_dd_brl / ref_bankroll) * 100.0, 2)

    m_std = float(np.std(m_ret_arr, ddof=1)) if len(m_ret_arr) > 1 else 0.0
    sharpe_ann = round((float(np.mean(m_ret_arr)) / m_std) * math.sqrt(12.0), 2) if m_std > 0 else 0.0
    total_ret_pct = round((pnl_real_total / ref_bankroll) * 100.0, 2)
    years_span = len(ALL_MONTHS) / 12.0  # 3.75 anos
    cagr_pct = round((((1.0 + pnl_real_total / ref_bankroll) ** (1.0 / years_span)) - 1.0) * 100.0, 2)

    # Breakdown anual e OOS 2025+2026
    yearly = {}
    for y in (2023, 2024, 2025, 2026):
        sub_y = exec_df[exec_df["year"] == y]
        ay = sub_y["pnl_real"].to_numpy()
        ays = sub_y["pnl_stress"].to_numpy()
        p_y = float(np.sum(ay[ay > 0]))
        n_y = float(np.abs(np.sum(ay[ay < 0])))
        yearly[str(y)] = {
            "trades": int(len(sub_y)),
            "pnl_real": round(float(np.sum(ay)), 2),
            "pf_real": round(p_y / n_y, 2) if n_y > 0 else (99.0 if p_y > 0 else 0.0),
            "pnl_stress": round(float(np.sum(ays)), 2),
        }

    oos_sub = exec_df[exec_df["year"].isin([2025, 2026])]
    ao = oos_sub["pnl_real"].to_numpy()
    aos = oos_sub["pnl_stress"].to_numpy()
    po, no = float(np.sum(ao[ao > 0])), float(np.abs(np.sum(ao[ao < 0])))
    pos_s, neg_s = float(np.sum(aos[aos > 0])), float(np.abs(np.sum(aos[aos < 0])))

    stats = {
        "scenario": name,
        "description": description,
        "max_total": max_total,
        "max_per_symbol": max_per_symbol,
        "compound_pct": compound_pct,
        "ref_bankroll_brl": ref_bankroll,
        "trades_candidates": n_total,
        "trades_taken": n_taken,
        "trades_skipped": skipped_count,
        "pct_taken": round((n_taken / n_total) * 100.0, 1) if n_total else 0.0,
        "avg_trades_month": round(float(m_counts.mean()), 1),
        "median_trades_month": int(m_counts.median()),
        "p90_concurrent": p90_conc,
        "max_concurrent": max_conc,
        "peak_allocated_risk_brl": round(peak_risk, 2),
        "win_rate": win_rate,
        "avg_win_brl": avg_win,
        "avg_loss_brl": avg_loss,
        "payoff": payoff,
        "expectancy_brl": expectancy,
        "pf_real": pf_real,
        "pf_stress": pf_stress,
        "pnl_real_brl": pnl_real_total,
        "pnl_stress_brl": pnl_stress_total,
        "total_ret_on_bankroll_pct": total_ret_pct,
        "avg_monthly_ret_pct": round(float(np.mean(m_ret_arr)), 2),
        "cagr_pct": cagr_pct,
        "max_dd_brl": max_dd_brl,
        "max_dd_pct_of_bankroll": max_dd_pct,
        "ret_dd_ratio": ret_dd,
        "sharpe_annualized_monthly": sharpe_ann,
        "pos_months": int((m_pnls > 0).sum()),
        "total_months": int(len(ALL_MONTHS)),
        "yearly": yearly,
        "oos_25_26": {
            "trades": int(len(oos_sub)),
            "pnl_real": round(float(np.sum(ao)), 2),
            "pf_real": round(po / no, 2) if no > 0 else 0.0,
            "pnl_stress": round(float(np.sum(aos)), 2),
            "pf_stress": round(pos_s / neg_s, 2) if neg_s > 0 else 0.0,
        },
    }
    return stats, exec_df, daily_risk_df


def main():
    df_all = _load_validated_trades()
    df_spreads = df_all[df_all["is_spread"]].copy()

    # Diagnóstico transparente sobre BOVA11 em BT_BULL_CALL_ATM_5DU (Treino vs Validação/OOS)
    bova_atm = df_all[(df_all["symbol"] == "BOVA11") & (df_all["setup_id"] == "BT_BULL_CALL_ATM_5DU")]
    bova_diag = {}
    for lbl, yr_list in [("train_2023_2024", [2023, 2024]), ("valid_2025", [2025]), ("oos_2026", [2026]), ("all_4y", [2023, 2024, 2025, 2026])]:
        sub_b = bova_atm[bova_atm["year"].isin(yr_list)]
        m = calc_metrics(sub_b["pnl_real_1k"].to_numpy())
        bova_diag[lbl] = m

    no_bova_mask_all = ~((df_all["symbol"] == "BOVA11") & (df_all["setup_id"] == "BT_BULL_CALL_ATM_5DU"))
    no_bova_mask_spr = ~((df_spreads["symbol"] == "BOVA11") & (df_spreads["setup_id"] == "BT_BULL_CALL_ATM_5DU"))

    scenarios_cfg = [
        ("SPREADS_UNLIMITED", "3 Travas · Sem teto · Risco fixo R$ 1.000/op · Banca ref. R$ 22k", df_spreads, None, None, 22000.0, None),
        ("SPREADS_CAP5", "3 Travas · Teto 5 simultâneas (máx 2/ativo) · Risco R$ 1.000/op · Banca R$ 15k", df_spreads, 5, 2, 15000.0, None),
        ("SPREADS_CAP6", "3 Travas · Teto 6 simultâneas (máx 2/ativo) · Risco R$ 1.000/op · Banca R$ 15k", df_spreads, 6, 2, 15000.0, None),
        ("SPREADS_CAP6_NO_BOVA_ATM", "3 Travas · Teto 6 (sem BOVA11 na ATM 5du) · Risco R$ 1.000/op · Banca R$ 15k", df_spreads[no_bova_mask_spr], 6, 2, 15000.0, None),
        ("ALL4_UNLIMITED", "4 Setups (c/ Straddle) · Sem teto · Risco fixo R$ 1.000/op · Banca ref. R$ 25k", df_all, None, None, 25000.0, None),
        ("ALL4_CAP6", "4 Setups (c/ Straddle) · Teto 6 simultâneas (máx 2/ativo) · Risco R$ 1.000/op · Banca R$ 15k", df_all, 6, 2, 15000.0, None),
        ("ALL4_CAP6_NO_BOVA_ATM", "4 Setups · Teto 6 (sem BOVA11 na ATM 5du) · Risco R$ 1.000/op · Banca R$ 15k", df_all[no_bova_mask_all], 6, 2, 15000.0, None),
        ("ALL4_CAP6_COMPOUND_5PCT", "4 Setups · Teto 6 · Banca R$ 20k c/ juros compostos 5%/op (teto R$ 2,5k)", df_all, 6, 2, 20000.0, 0.05),
    ]

    results = []
    exec_map: dict[str, pd.DataFrame] = {}
    risk_map: dict[str, pd.DataFrame] = {}

    for sc_name, desc, cands, m_tot, m_sym, bank, comp in scenarios_cfg:
        st, edf, rdf = _simulate_scenario(
            cands,
            name=sc_name,
            description=desc,
            max_total=m_tot,
            max_per_symbol=m_sym,
            ref_bankroll=bank,
            compound_pct=comp,
        )
        results.append(st)
        exec_map[sc_name] = edf
        risk_map[sc_name] = rdf

    # ── GRÁFICO INK AZUL (3 painéis) ─────────────────────────────────────────
    plt.rcParams["font.family"] = "DejaVu Sans"
    plt.rcParams["font.weight"] = "normal"
    plt.rcParams["text.parse_math"] = False

    fig, (ax1, ax2, ax3) = plt.subplots(
        3, 1, figsize=(13.5, 11.2), gridspec_kw={"height_ratios": [1.5, 1.0, 1.3]}, sharex=True
    )
    fig.patch.set_facecolor(MW_BG)
    for ax in (ax1, ax2, ax3):
        _style_ax(ax)

    # Painel 1: PnL acumulado comparando Sem Teto vs Teto 6
    curves_p1 = [
        ("SPREADS_UNLIMITED", "3 Travas Sem Teto", MW_TXT2, "--", 1.7),
        ("SPREADS_CAP6", "3 Travas · Teto 6 (máx 2/ativo)", MW_GREEN, "-", 2.2),
        ("ALL4_UNLIMITED", "4 Setups Sem Teto", MW_PURPLE, "--", 1.7),
        ("ALL4_CAP6", "4 Setups · Teto 6 (máx 2/ativo)", MW_BLUE, "-", 2.3),
        ("ALL4_CAP6_NO_BOVA_ATM", "4 Setups · Teto 6 (sem BOVA11 ATM)", MW_GOLD, "-", 1.9),
    ]
    for key, lbl, col, ls, lw in curves_p1:
        eq, _ = _daily_equity_series(exec_map[key], "pnl_real")
        ax1.plot(eq.index, eq.values, label=f"{lbl} (R$ {eq.iloc[-1]:,.0f})", color=col, linestyle=ls, linewidth=lw)

    ax1.axhline(0, color=MW_TXT3, linewidth=0.8, alpha=0.5)
    ax1.set_title("Simulação de Teto Operacional: PnL Acumulado Líquido Real (Risco R$ 1.000/op · 2023–2026)", color=MW_TXT1, fontsize=12.0, loc="left", pad=8)
    ax1.set_ylabel("Lucro Acumulado (R$)", color=MW_TXT2, fontsize=9.8)
    ax1.legend(loc="upper left", facecolor=MW_CHROME, edgecolor=MW_GRID, labelcolor=MW_TXT1, fontsize=8.5)

    # Painel 2: Risco simultâneo alocado dia a dia (Sem Teto vs Teto 6)
    r_unl = risk_map["ALL4_UNLIMITED"]
    r_cap = risk_map["ALL4_CAP6"]
    ax2.fill_between(r_unl["date"], r_unl["allocated_risk"], 0, color=MW_RED, alpha=0.22, label=f"4 Setups Sem Teto (Pico R$ {r_unl['allocated_risk'].max():,.0f})")
    ax2.plot(r_unl["date"], r_unl["allocated_risk"], color=MW_RED, linewidth=1.1, alpha=0.85)
    ax2.plot(r_cap["date"], r_cap["allocated_risk"], color=MW_BLUE, linewidth=1.6, label=f"4 Setups Teto 6 (Pico R$ {r_cap['allocated_risk'].max():,.0f})")
    ax2.axhline(6000, color=MW_GREEN, linestyle="--", linewidth=1.0, alpha=0.8, label="Teto Fixo R$ 6.000 (6 ops x R$ 1k)")
    ax2.set_title("Redução do Capital em Risco Simultâneo (Exposição Diária Máxima)", color=MW_TXT1, fontsize=11.0, loc="left", pad=6)
    ax2.set_ylabel("Risco Aberto (R$)", color=MW_TXT2, fontsize=9.8)
    ax2.legend(loc="upper left", facecolor=MW_CHROME, edgecolor=MW_GRID, labelcolor=MW_TXT1, fontsize=8.5)

    # Painel 3: Banca R$ 20k — Juros Compostos 5%/op (teto R$ 2,5k) vs Risco Fixo R$ 1k
    eq_fix, _ = _daily_equity_series(exec_map["ALL4_CAP6"], "pnl_real")
    eq_cmp, dd_cmp = _daily_equity_series(exec_map["ALL4_CAP6_COMPOUND_5PCT"], "pnl_real")
    eq_fix_bank = 20000.0 + eq_fix
    eq_cmp_bank = 20000.0 + eq_cmp
    ax3.plot(eq_cmp_bank.index, eq_cmp_bank.values, label=f"Banca R$ 20k c/ Compostos 5%/op (Final R$ {eq_cmp_bank.iloc[-1]:,.0f})", color=MW_GREEN, linewidth=2.3)
    ax3.plot(eq_fix_bank.index, eq_fix_bank.values, label=f"Banca R$ 20k c/ Risco Fixo R$ 1k/op (Final R$ {eq_fix_bank.iloc[-1]:,.0f})", color=MW_BLUE, linewidth=1.8, linestyle="--")
    ax3.axhline(20000, color=MW_TXT3, linewidth=0.8, alpha=0.6)
    ax3.set_title("Crescimento de Banca Real (Inicial R$ 20.000 · Teto 6 Ops Simultâneas · Líquido Real)", color=MW_TXT1, fontsize=11.0, loc="left", pad=6)
    ax3.set_ylabel("Patrimônio Total (R$)", color=MW_TXT2, fontsize=9.8)
    ax3.legend(loc="upper left", facecolor=MW_CHROME, edgecolor=MW_GRID, labelcolor=MW_TXT1, fontsize=8.5)

    for dt_split, txt in [("2025-01-01", "Validação 2025"), ("2026-01-01", "OOS Cego 2026")]:
        xdt = pd.to_datetime(dt_split)
        for ax in (ax1, ax2, ax3):
            ax.axvline(xdt, color=MW_TXT3, linestyle=":", linewidth=1.1)
        ax1.text(xdt, ax1.get_ylim()[1] * 0.94, f"  {txt}", color=MW_TXT2, fontsize=8.5, va="top")

    ax3.xaxis.set_major_formatter(mdates.DateFormatter("%b/%y"))
    ax3.xaxis.set_major_locator(mdates.MonthLocator(interval=3))

    chart_path = _save_both(fig, "portfolio_cap_simulation_4y.png")

    payload = {
        "conservative_occupancy_note": "TP50/TP50_SL50 holds slot until expiry; TIME_5DU holds slot until max(entry+1d, expiry-7d).",
        "priority_rule": "Setup priority (ITM15DU > STRADDLE35DU > BEAR5DU > ATM5DU), tie-break by liquidity (PETR4, VALE3, ITUB4, BBAS3, BOVA11).",
        "bova11_atm5du_diagnostic": bova_diag,
        "scenarios": results,
        "chart": chart_path,
    }
    os.makedirs(REPORTS_DIR, exist_ok=True)
    with open(OUT_SIM_JSON, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    cols = [
        "scenario",
        "trades_taken",
        "trades_skipped",
        "pct_taken",
        "avg_trades_month",
        "p90_concurrent",
        "max_concurrent",
        "peak_allocated_risk_brl",
        "win_rate",
        "pf_real",
        "pf_stress",
        "pnl_real_brl",
        "max_dd_brl",
        "ret_dd_ratio",
        "sharpe_annualized_monthly",
        "cagr_pct",
    ]
    print("=== SIMULACAO DE TETO & BANCA REAL (2023-2026 · NET_REAL) ===")
    print(pd.DataFrame(results)[cols].to_string(index=False))
    print("\n=== DIAGNOSTICO BOVA11 EM BT_BULL_CALL_ATM_5DU ===")
    print(json.dumps(bova_diag, indent=2))
    print(f"\nJSON salvo em: {OUT_SIM_JSON}")
    print(f"Grafico salvo em: {chart_path}")


if __name__ == "__main__":
    main()
