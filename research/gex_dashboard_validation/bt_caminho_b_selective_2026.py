# -*- coding: utf-8 -*-
"""
Backtest Walk-Forward Causal 2026 — Caminho B Seletivo por Estratégia
====================================================================
Valida sem viés de seleção se classificar estratégias no In-Sample (Jan–Jun) em:
  - BOOST  : estratégias que performam significativamente melhor dentro das zonas
  - BLOCK  : estratégias que pioram significativamente dentro das zonas
  - NEUTRO : demais
gera ganho real quando aplicado de forma cega no Out-of-Sample (Jul–Nov 06),
em `portfolio_div_trades.csv` (2.163 trades) e `oos_trades.csv` (24.295 trades),
além de testar a sinergia no OOS com `L3_LIMIT_DEEP_HV_W23` (WIN).
"""
from __future__ import annotations

import datetime
import json
import os
import sys
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from research.gex_dashboard_validation.bt_caminho_b_portfolio_overlay_2026 import (
    _daily_curve_stats,
    _simple_stats,
    build_causal_daily_meta,
    enrich_trades,
    summarize_overlay,
)

OUT_DIR = os.path.dirname(os.path.abspath(__file__))

WF_VARIANTS = (
    "S0_BASELINE",
    "S1_WF_BLOCK_ONLY",
    "S1B_WF_REDUCE_ONLY",
    "S2_WF_BOOST_ONLY",
    "S3_WF_BOTH_BLOCK",
    "S3B_WF_BOTH_HALF",
)

PERIODS = (
    ("OOS_H2", "Out-of-Sample Cego (Jul–Nov 06)"),
    ("IS_H1", "In-Sample Treino (Jan–Jun)"),
    ("FULL", "Ano 2026 (Jan–Nov 06)"),
)


def classify_roles_in_is(df: pd.DataFrame, min_n_in_is: int) -> Tuple[Dict[Tuple[str, str], str], List[dict], dict]:
    """Classifica papéis congelados em 2026-06-30 e mede persistência no OOS cego."""
    in_z_mask = df["wall_zone"].isin(["ZONA_W2_W3", "ZONA_TOP_GEX_LOCAL"])
    out_z_mask = df["wall_zone"] == "FORA_OU_W1_COMUM"
    is_mask = df["date"] <= "2026-06-30"
    oos_mask = df["date"] >= "2026-07-01"

    roles: Dict[Tuple[str, str], str] = {}
    strat_details: List[dict] = []

    d_is_list: List[float] = []
    d_oos_list: List[float] = []

    for (asset, sid), grp in df.groupby(["asset", "strategy_id"]):
        idx = grp.index
        st_in_is = _simple_stats(grp[is_mask.loc[idx] & in_z_mask.loc[idx]])
        st_out_is = _simple_stats(grp[is_mask.loc[idx] & out_z_mask.loc[idx]])
        st_in_oos = _simple_stats(grp[oos_mask.loc[idx] & in_z_mask.loc[idx]])
        st_out_oos = _simple_stats(grp[oos_mask.loc[idx] & out_z_mask.loc[idx]])

        d_exp_is = round(st_in_is["exp_brl"] - st_out_is["exp_brl"], 2) if (st_in_is["n"] > 0 and st_out_is["n"] > 0) else 0.0
        d_exp_oos = round(st_in_oos["exp_brl"] - st_out_oos["exp_brl"], 2) if (st_in_oos["n"] > 0 and st_out_oos["n"] > 0) else None

        if st_in_is["n"] >= min_n_in_is and d_exp_is >= 5.0 and st_in_is["pf"] >= 1.50:
            role = "BOOST"
        elif st_in_is["n"] >= min_n_in_is and d_exp_is <= -8.0 and st_in_is["pf"] < 1.15:
            role = "BLOCK"
        else:
            role = "NEUTRO"

        roles[(str(asset), str(sid))] = role
        if (st_in_is["n"] > 0 and st_out_is["n"] > 0) and (st_in_oos["n"] > 0 and st_out_oos["n"] > 0) and d_exp_oos is not None:
            d_is_list.append(d_exp_is)
            d_oos_list.append(d_exp_oos)

        strat_details.append({
            "asset": str(asset),
            "strategy_id": str(sid),
            "role_is": role,
            "is_in": st_in_is,
            "is_out": st_out_is,
            "delta_exp_is": d_exp_is,
            "oos_in": st_in_oos,
            "oos_out": st_out_oos,
            "delta_exp_oos": d_exp_oos,
        })

    strat_details.sort(key=lambda r: (r["role_is"], r["asset"], -r["delta_exp_is"]))

    boost_rows = [r for r in strat_details if r["role_is"] == "BOOST"]
    block_rows = [r for r in strat_details if r["role_is"] == "BLOCK"]
    boost_kept = sum(1 for r in boost_rows if r["delta_exp_oos"] is not None and r["delta_exp_oos"] > 0)
    block_kept = sum(1 for r in block_rows if r["delta_exp_oos"] is not None and r["delta_exp_oos"] < 0)

    if len(d_is_list) >= 3:
        s_is = pd.Series(d_is_list, dtype=np.float64)
        s_oos = pd.Series(d_oos_list, dtype=np.float64)
        pearson = float(s_is.corr(s_oos, method="pearson"))
        spearman = float(s_is.corr(s_oos, method="spearman"))
    else:
        pearson = 0.0
        spearman = 0.0

    persistence = {
        "boost_total": len(boost_rows),
        "boost_kept_oos_pos": boost_kept,
        "block_total": len(block_rows),
        "block_kept_oos_neg": block_kept,
        "n_corr_strats": len(d_is_list),
        "pearson_delta_exp": round(pearson if not np.isnan(pearson) else 0.0, 3),
        "spearman_delta_exp": round(spearman if not np.isnan(spearman) else 0.0, 3),
    }
    return roles, strat_details, persistence


def compute_selective_multiplier(df: pd.DataFrame, roles: Dict[Tuple[str, str], str], variant: str) -> np.ndarray:
    in_z = df["wall_zone"].isin(["ZONA_W2_W3", "ZONA_TOP_GEX_LOCAL"]).to_numpy(dtype=bool)
    role_arr = np.array([roles.get((a, s), "NEUTRO") for a, s in zip(df["asset"], df["strategy_id"])], dtype=object)
    mult = np.ones(len(df), dtype=np.float64)

    if variant == "S0_BASELINE":
        return mult
    if variant == "S1_WF_BLOCK_ONLY":
        return np.where(in_z & (role_arr == "BLOCK"), 0.0, 1.0)
    if variant == "S1B_WF_REDUCE_ONLY":
        return np.where(in_z & (role_arr == "BLOCK"), 0.5, 1.0)
    if variant == "S2_WF_BOOST_ONLY":
        return np.where(in_z & (role_arr == "BOOST"), 1.5, 1.0)
    if variant == "S3_WF_BOTH_BLOCK":
        mult = np.where(in_z & (role_arr == "BOOST"), 1.5, mult)
        mult = np.where(in_z & (role_arr == "BLOCK"), 0.0, mult)
        return mult
    if variant == "S3B_WF_BOTH_HALF":
        mult = np.where(in_z & (role_arr == "BOOST"), 1.5, mult)
        mult = np.where(in_z & (role_arr == "BLOCK"), 0.5, mult)
        return mult

    raise ValueError(f"Variante desconhecida: {variant}")


def evaluate_selective_dataset(df: pd.DataFrame, roles: Dict[Tuple[str, str], str]) -> dict:
    results: Dict[str, dict] = {}
    scopes = (
        ("COMBINED", df),
        ("WIN", df[df["asset"] == "WIN"]),
        ("WDO", df[df["asset"] == "WDO"]),
    )

    for scope_name, sub_scope in scopes:
        period_dfs = {}
        period_dates = {}
        for p_key, _ in PERIODS:
            if p_key == "OOS_H2":
                sp = sub_scope[sub_scope["date"] >= "2026-07-01"]
            elif p_key == "IS_H1":
                sp = sub_scope[sub_scope["date"] <= "2026-06-30"]
            else:
                sp = sub_scope
            period_dfs[p_key] = sp
            period_dates[p_key] = sorted(sp["date"].unique().tolist())

        s0_map: Dict[str, dict] = {}
        for p_key, _ in PERIODS:
            sp = period_dfs[p_key]
            m0 = compute_selective_multiplier(sp, roles, "S0_BASELINE")
            s0_map[p_key] = summarize_overlay(sp, m0, period_dates[p_key], None)

        var_map: Dict[str, dict] = {}
        for v_name in WF_VARIANTS:
            res_p = {}
            for p_key, _ in PERIODS:
                sp = period_dfs[p_key]
                mv = compute_selective_multiplier(sp, roles, v_name)
                res_p[p_key] = summarize_overlay(sp, mv, period_dates[p_key], s0_map[p_key])
            var_map[v_name] = res_p
        results[scope_name] = var_map

    return results


def judge_oos_verdicts(res_port: dict, res_oos: dict) -> dict:
    """Critério objetivo no OOS Cego (Jul–Nov 06) combinando portfolio_div e oos_trades."""
    verdicts: Dict[str, dict] = {}
    for scope in ("COMBINED", "WIN", "WDO"):
        verdicts[scope] = {}
        b_p = res_port[scope]["S0_BASELINE"]["OOS_H2"]
        b_o = res_oos[scope]["S0_BASELINE"]["OOS_H2"]
        for vn in WF_VARIANTS:
            if vn == "S0_BASELINE":
                verdicts[scope][vn] = "BASE"
                continue
            rp = res_port[scope][vn]["OOS_H2"]
            ro = res_oos[scope][vn]["OOS_H2"]
            p_sh = rp["sharpe_daily"] > b_p["sharpe_daily"]
            p_pd = rp["pnl_dd"] > b_p["pnl_dd"]
            o_sh = ro["sharpe_daily"] > b_o["sharpe_daily"]
            o_pd = ro["pnl_dd"] > b_o["pnl_dd"]

            if p_sh and p_pd and o_sh and o_pd:
                v = "APROVADO_OOS"
            elif (p_sh and p_pd) or (o_sh and o_pd) or ((p_sh or p_pd) and (o_sh or o_pd)):
                v = "PARCIAL_OOS"
            else:
                v = "REPROVADO_OOS"
            verdicts[scope][vn] = v
    return verdicts


def compute_oos_synergy(
    df_port: pd.DataFrame,
    roles_port: Dict[Tuple[str, str], str],
    res_port: dict,
    all_session_dates: List[str],
) -> dict:
    l3_path = os.path.join(OUT_DIR, "bt_mt5_limit_hybrid_trades_2026.csv")
    df_l3_all = pd.read_csv(l3_path)
    df_l3_oos = df_l3_all[
        (df_l3_all["asset"] == "WIN")
        & (df_l3_all["variant"] == "L3_LIMIT_DEEP_HV_W23")
        & (df_l3_all["date"] >= "2026-07-01")
        & (df_l3_all["date"] <= "2026-11-06")
    ].copy()

    df_port_oos = df_port[df_port["date"] >= "2026-07-01"].copy()
    oos_dates = sorted(d for d in all_session_dates if "2026-07-01" <= d <= "2026-11-06")

    # Melhor S* no OOS COMBINED de portfolio_div_trades
    cands = []
    for vn in WF_VARIANTS:
        if vn == "S0_BASELINE":
            continue
        r = res_port["COMBINED"][vn]["OOS_H2"]
        cands.append((r["sharpe_daily"], r["pnl_dd"], vn))
    cands.sort(reverse=True)
    best_s = cands[0][2]

    d_s0 = df_port_oos.groupby("date")["brl_1c"].sum().reindex(oos_dates, fill_value=0.0).to_numpy(dtype=np.float64)
    m_best = compute_selective_multiplier(df_port_oos, roles_port, best_s)
    d_best = (
        pd.Series(df_port_oos["brl_1c"].to_numpy(dtype=np.float64) * m_best, index=df_port_oos["date"].to_numpy())
        .groupby(level=0)
        .sum()
        .reindex(oos_dates, fill_value=0.0)
        .to_numpy(dtype=np.float64)
    )
    d_l3 = df_l3_oos.groupby("date")["brl_net"].sum().reindex(oos_dates, fill_value=0.0).to_numpy(dtype=np.float64)

    corr_s0 = float(np.corrcoef(d_s0, d_l3)[0, 1]) if np.std(d_s0) > 0 and np.std(d_l3) > 0 else 0.0
    combos = [
        ("Portfolio WIN+WDO (S0)", _daily_curve_stats(d_s0, oos_dates)),
        ("L3 WIN (1c) OOS", _daily_curve_stats(d_l3, oos_dates)),
        ("Portfolio WIN+WDO (S0) + L3 WIN (1c)", _daily_curve_stats(d_s0 + d_l3, oos_dates)),
        (f"{best_s} (WIN+WDO)", _daily_curve_stats(d_best, oos_dates)),
        (f"{best_s} (WIN+WDO) + L3 WIN (1c)", _daily_curve_stats(d_best + d_l3, oos_dates)),
    ]
    return {
        "best_selective_variant_oos": best_s,
        "l3_oos_trades": int(len(df_l3_oos)),
        "l3_oos_pnl": round(float(df_l3_oos["brl_net"].sum()), 1),
        "corr_daily_oos_l3_vs_s0": round(corr_s0, 3),
        "combinations": combos,
    }


def render_report(
    cov_port: dict,
    cov_oos: dict,
    pers_port: dict,
    pers_oos: dict,
    details_port: List[dict],
    details_oos: List[dict],
    res_port: dict,
    res_oos: dict,
    verdicts: dict,
    synergy: dict,
) -> str:
    md: List[str] = []
    md.append("# Backtest Walk-Forward 2026 — Caminho B Seletivo por Estratégia\n")
    md.append(f"Gerado em: `{datetime.datetime.now().isoformat(timespec='seconds')}`")
    md.append(
        f"Treino de papéis congelado no **IS (`Jan–Jun`)**, avaliação cega no **OOS (`Jul–Nov 06`)**.\n"
        f"Cobertura: `portfolio_div_trades.csv` `{cov_port['matched']}/{cov_port['total']} ({cov_port['pct']}%)` · "
        f"`oos_trades.csv` `{cov_oos['matched']}/{cov_oos['total']} ({cov_oos['pct']}%)`\n"
    )

    md.append("## Resumo de Vereditos no OOS Cego (`Jul–Nov 06`, combinando `portfolio_div` + `oos_trades`)\n")
    md.append("| Variante | COMBINED Veredito | Portf OOS Sharpe (Δ) | Portf OOS PnL/DD (Δ) | OOS24k Sharpe (Δ) | OOS24k PnL/DD (Δ) | WIN Veredito | WDO Veredito |")
    md.append("| :--- | :---: | ---: | ---: | ---: | ---: | :---: | :---: |")
    for vn in WF_VARIANTS:
        rp = res_port["COMBINED"][vn]["OOS_H2"]
        ro = res_oos["COMBINED"][vn]["OOS_H2"]
        md.append(
            f"| **{vn}** | {verdicts['COMBINED'][vn]} | "
            f"{rp['sharpe_daily']} ({rp['d_sharpe']:+.2f}) | {rp['pnl_dd']} ({rp['d_pnl_dd']:+.2f}) | "
            f"{ro['sharpe_daily']} ({ro['d_sharpe']:+.2f}) | {ro['pnl_dd']} ({ro['d_pnl_dd']:+.2f}) | "
            f"{verdicts['WIN'][vn]} | {verdicts['WDO'][vn]} |"
        )
    md.append("")

    for ds_lbl, pers, details in (
        ("Portfólio Oficial (`portfolio_div_trades.csv`, `min_n_in_is >= 5`)", pers_port, details_port),
        ("Universo OOS Completo (`oos_trades.csv`, `min_n_in_is >= 20`)", pers_oos, details_oos),
    ):
        md.append(f"## Persistência IS → OOS dos Papéis — {ds_lbl}\n")
        md.append(
            f"- Grupo **BOOST**: **{pers['boost_kept_oos_pos']}/{pers['boost_total']}** mantiveram `ΔExp > 0` no OOS cego.\n"
            f"- Grupo **BLOCK**: **{pers['block_kept_oos_neg']}/{pers['block_total']}** mantiveram `ΔExp < 0` no OOS cego.\n"
            f"- Correlação entre `ΔExp(IS)` e `ΔExp(OOS)` (`n={pers['n_corr_strats']}`): "
            f"Pearson = **{pers['pearson_delta_exp']:+.3f}** · Spearman = **{pers['spearman_delta_exp']:+.3f}**\n"
        )
        md.append("| Papel (IS) | Ativo | Estratégia | IS Dentro (n / PF / Exp) | IS Fora (n / PF / Exp) | ΔExp IS | OOS Dentro (n / PF / Exp) | OOS Fora (n / PF / Exp) | ΔExp OOS | Manteve? |")
        md.append("| :--- | :---: | :--- | :--- | :--- | ---: | :--- | :--- | ---: | :---: |")
        for r in details:
            if r["role_is"] == "NEUTRO":
                continue
            ii, io, oi, oo = r["is_in"], r["is_out"], r["oos_in"], r["oos_out"]
            doos = r["delta_exp_oos"]
            kept = (
                "SIM" if ((r["role_is"] == "BOOST" and doos is not None and doos > 0) or (r["role_is"] == "BLOCK" and doos is not None and doos < 0))
                else ("N/A" if doos is None else "NAO")
            )
            doos_str = f"{doos:+.2f}" if doos is not None else "N/A"
            md.append(
                f"| **{r['role_is']}** | {r['asset']} | {r['strategy_id']} | "
                f"{ii['n']} / {ii['pf']} / {ii['exp_brl']:+.1f} | {io['n']} / {io['pf']} / {io['exp_brl']:+.1f} | {r['delta_exp_is']:+.2f} | "
                f"{oi['n']} / {oi['pf']} / {oi['exp_brl']:+.1f} | {oo['n']} / {oo['pf']} / {oo['exp_brl']:+.1f} | {doos_str} | {kept} |"
            )
        md.append("")

    for ds_title, res in (
        ("Desempenho Walk-Forward — `portfolio_div_trades.csv`", res_port),
        ("Desempenho Walk-Forward — `oos_trades.csv` (24.295 trades)", res_oos),
    ):
        md.append(f"## {ds_title}\n")
        for scope in ("COMBINED", "WIN", "WDO"):
            md.append(f"### {scope}\n")
            for p_key, p_lbl in PERIODS:
                md.append(f"#### {scope} · {p_lbl}\n")
                md.append("| Variante | Trades | Exp. Média | WR % | PF | PnL (R$) | Max DD Tr (R$) | DD Diário (R$) | Sharpe (Δ) | PnL/DD (Δ) |")
                md.append("| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
                for vn in WF_VARIANTS:
                    r = res[scope][vn][p_key]
                    md.append(
                        f"| **{vn}** | {r['trades']} | {r['avg_mult']:.2f}x | {r['win_rate_pct']}% | {r['pf']} | "
                        f"{r['total_pnl_brl']:+.1f} | {r['max_dd_brl']:.1f} | {r['max_dd_daily_brl']:.1f} | "
                        f"{r['sharpe_daily']} ({r['d_sharpe']:+.2f}) | {r['pnl_dd']} ({r['d_pnl_dd']:+.2f}) |"
                    )
                md.append("")

    md.append("## Sinergia no OOS Cego (`Jul–Nov 06`): Portfólio + Seletivo vs `L3_LIMIT_DEEP_HV_W23` (WIN)\n")
    md.append(
        f"`L3 WIN` no OOS (`2026-07-01..2026-11-06`): **{synergy['l3_oos_trades']} trades**, "
        f"PnL líquido = **R$ {synergy['l3_oos_pnl']:+.1f}** · "
        f"Correlação diária OOS com `Portfólio WIN+WDO (S0)`: **{synergy['corr_daily_oos_l3_vs_s0']:+.3f}** · "
        f"Melhor variante seletiva OOS: **{synergy['best_selective_variant_oos']}**.\n"
    )
    md.append("| Combinação OOS (Curva Diária Alinhada) | Pregões | PnL Total (R$) | Max DD Diário (R$) | Sharpe Diário | PnL / DD Diário | Meses Positivos |")
    md.append("| :--- | ---: | ---: | ---: | ---: | ---: | :---: |")
    for cname, cs in synergy["combinations"]:
        md.append(
            f"| **{cname}** | {cs['days']} | {cs['total_pnl_brl']:+.1f} | {cs['max_dd_daily_brl']:.1f} | "
            f"{cs['sharpe_daily']} | {cs['pnl_dd_daily']} | {cs['pos_months']}/{cs['total_months']} |"
        )
    md.append("")

    return "\n".join(md)


def main() -> None:
    print("=" * 72)
    print("  BACKTEST WALK-FORWARD CAUSAL 2026 — CAMINHO B SELETIVO")
    print("=" * 72)

    daily_meta, _ = build_causal_daily_meta()
    all_session_dates = sorted({d for (d, _) in daily_meta.keys()})

    df_port_raw = pd.read_csv(os.path.join(PROJECT_ROOT, "research", "div_gate", "results", "portfolio_div_trades.csv"))
    df_oos_raw = pd.read_csv(os.path.join(PROJECT_ROOT, "research", "div_gate", "results", "oos_trades.csv"))

    df_port, cov_port = enrich_trades(df_port_raw, daily_meta)
    df_oos, cov_oos = enrich_trades(df_oos_raw, daily_meta)

    roles_port, details_port, pers_port = classify_roles_in_is(df_port, min_n_in_is=5)
    roles_oos, details_oos, pers_oos = classify_roles_in_is(df_oos, min_n_in_is=20)

    print(f"[WF] portfolio_div -> BOOST={pers_port['boost_total']} (kept {pers_port['boost_kept_oos_pos']}), BLOCK={pers_port['block_total']} (kept {pers_port['block_kept_oos_neg']}), Spearman={pers_port['spearman_delta_exp']:+.3f}")
    print(f"[WF] oos_trades    -> BOOST={pers_oos['boost_total']} (kept {pers_oos['boost_kept_oos_pos']}), BLOCK={pers_oos['block_total']} (kept {pers_oos['block_kept_oos_neg']}), Spearman={pers_oos['spearman_delta_exp']:+.3f}")

    res_port = evaluate_selective_dataset(df_port, roles_port)
    res_oos = evaluate_selective_dataset(df_oos, roles_oos)
    verdicts = judge_oos_verdicts(res_port, res_oos)
    synergy = compute_oos_synergy(df_port, roles_port, res_port, all_session_dates)

    summary = {
        "generated_at": datetime.datetime.now().isoformat(),
        "coverage": {"portfolio_div": cov_port, "oos_trades": cov_oos},
        "persistence": {"portfolio_div": pers_port, "oos_trades": pers_oos},
        "roles_portfolio": details_port,
        "roles_oos24k": details_oos,
        "verdicts_oos": verdicts,
        "portfolio_div_results": res_port,
        "oos_trades_results": res_oos,
        "oos_synergy": synergy,
    }
    json_path = os.path.join(OUT_DIR, "bt_caminho_b_selective_summary_2026.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)

    report_md = render_report(
        cov_port, cov_oos, pers_port, pers_oos, details_port, details_oos, res_port, res_oos, verdicts, synergy
    )
    md_path = os.path.join(OUT_DIR, "BT_CAMINHO_B_SELECTIVE_REPORT_2026.md")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(report_md)

    print("Concluído! Relatório salvo em:", md_path)


if __name__ == "__main__":
    main()
