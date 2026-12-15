# -*- coding: utf-8 -*-
"""
Comparativo Causal 2026 — Âncora na Abertura (OPEN_0900) vs Fechamento Anterior (PREV_CLOSE)
para Zonas de Reversão (W2/W3, W1 Top |GEX| fallback e Extensão W2 Alta Vol).

Mantém rigorosamente intactos os artefatos oficiais (`bt_summary_2026.json` / `BT_REPORT_2026.md`).
Grava saídas dedicadas em:
  - research/gex_dashboard_validation/bt_anchor_open_vs_prev_close_2026.json
  - research/gex_dashboard_validation/BT_ANCHOR_OPEN_VS_PREV_CLOSE_2026.md
"""
from __future__ import annotations

import datetime
import json
import os
import sys
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.eod_walls_audit import _adaptive_params_for_asset, _evaluate_first_touch_outcome, _round_to_tick
from core.profit_wall_players_engine import _load_profit_min_index
from research.gex_dashboard_validation.bt_adaptive_weighted_walls_2026 import (
    GEX_DATA_DIR,
    OUT_DIR,
    compute_strike_abs_gex_map,
    simulate_variant_day,
    summarize_trades,
)
from research.gex_dashboard_validation.validate_3_blocks_2026 import (
    compute_clean_trend_day,
    discover_b3_oi_files,
    estimate_win_factor,
    extract_m1_session,
    load_walls_history,
    parse_b3_csv_fast_lines,
    select_dol_front_month,
    select_ibov_front_month,
)

ANCHORS = ("OPEN_0900", "PREV_CLOSE")
VARIANTS = ("V1_W23_ADAPT", "V2_W23_TOP_GEX", "V3_FULL_ADAPT")


def _extract_cached_m1(min_idx: dict, cache: Dict[str, Optional[dict]], d_str: str) -> Optional[dict]:
    if d_str not in cache:
        rec = min_idx.get(d_str)
        if not rec or rec.get("m1") is None:
            cache[d_str] = None
        else:
            cache[d_str] = extract_m1_session(rec["m1"], d_str)
    return cache[d_str]


def _find_prev_close(min_idx: dict, sorted_all_days: List[str], cache: Dict[str, Optional[dict]], d_str: str) -> Tuple[Optional[float], str]:
    prior = [d for d in sorted_all_days if d < d_str]
    for dp in reversed(prior):
        m1_prev = _extract_cached_m1(min_idx, cache, dp)
        if m1_prev is not None and len(m1_prev.get("close", [])) > 0:
            return float(m1_prev["close"][-1]), dp
    return None, ""


def run_comparison() -> None:
    print("=" * 78)
    print("  COMPARATIVO CAUSAL 2026 — OPEN_0900 vs PREV_CLOSE (ZONAS DE REVERSÃO)")
    print("=" * 78)

    df_hist_ref = pd.read_csv(os.path.join(GEX_DATA_DIR, "b3_gex_history_2026.csv"), sep=";")
    win_hist_factors: Dict[str, float] = {}
    for _, row in df_hist_ref.iterrows():
        s_ib, f_wn = float(row["s_ibov"]), float(row["f_win"])
        if s_ib > 0 and f_wn > 0:
            win_hist_factors[str(row["date"])] = f_wn / s_ib

    oi_files = discover_b3_oi_files()
    oi_dates = sorted(oi_files.keys())
    print(f"[1/4] Carregando {len(oi_dates)} arquivos B3 OI...")
    b3_cache = {d: parse_b3_csv_fast_lines(oi_files[d], datetime.date.fromisoformat(d)) for d in oi_dates}

    trades_by_anchor: Dict[str, List[dict]] = {a: [] for a in ANCHORS}
    overlay_meta: Dict[str, Dict[Tuple[str, str], dict]] = {a: {} for a in ANCHORS}
    day_counts_by_period: Dict[str, Dict[str, int]] = {}
    day_gap_meta: Dict[Tuple[str, str], dict] = {}
    agreement_stats: Dict[str, dict] = {}
    roll_anomalies: List[dict] = []

    print("[2/4] Simulando OPEN_0900 vs PREV_CLOSE em M1 nos mesmos pregões válidos...")
    for asset in ("WIN", "WDO"):
        min_idx = _load_profit_min_index(asset)
        sorted_all_days = sorted(d for d in min_idx.keys() if min_idx[d].get("m1") is not None)
        m1_cache: Dict[str, Optional[dict]] = {}
        walls_by_day = load_walls_history(asset)
        common_days = sorted(
            d for d in min_idx.keys()
            if d.startswith("2026-") and d in walls_by_day and min_idx[d].get("m1") is not None
        )

        # Estruturas causais compartilhadas entre os dois modos (atualizadas somente após D fechar)
        # Note: prior_w23_outcomes e prior_w1_outcomes usam adapt_thr e walls do dia, idênticos em ambos os modos.
        prior_ranges: List[float] = []
        prior_range_pcts: List[float] = []
        prior_strong_flags: List[bool] = []
        prior_w23_outcomes: List[str] = []
        prior_w1_outcomes: List[str] = []

        approach_buf = 100.0 if asset == "WIN" else 8.0
        touch_tol = 25.0 if asset == "WIN" else 2.0
        big_gap_thr = 0.008 if asset == "WIN" else 0.006

        day_counts_by_period[asset] = {"FULL": 0, "IS": 0, "OOS": 0, "NOV_DEC": 0, "GAP_NORMAL": 0, "GAP_BIG": 0}
        same_w1_days = 0
        same_v3_days = 0
        max_gap_pct = 0.0
        missing_prev_close = 0

        for d_str in common_days:
            m1 = _extract_cached_m1(min_idx, m1_cache, d_str)
            if m1 is None:
                continue

            walls_day = walls_by_day[d_str]
            real_walls = [w for w in walls_day if w["type"] == "Wall"]
            if not real_walls:
                continue

            open_0900 = float(m1["open"][0])
            median_wall = float(np.median([w["price"] for w in real_walls]))
            if abs(open_0900 - median_wall) / open_0900 > 0.15:
                continue

            prev_close, prev_date = _find_prev_close(min_idx, sorted_all_days, m1_cache, d_str)
            if prev_close is None or prev_close <= 0:
                prev_close = open_0900
                missing_prev_close += 1

            gap_pct = (open_0900 - prev_close) / prev_close if prev_close > 0 else 0.0
            abs_gap_pct = abs(gap_pct)
            max_gap_pct = max(max_gap_pct, abs_gap_pct)
            is_big_gap = bool(abs_gap_pct >= big_gap_thr)

            if abs(prev_close - median_wall) / median_wall > 0.15:
                roll_anomalies.append({
                    "asset": asset,
                    "date": d_str,
                    "prev_date": prev_date,
                    "prev_close": prev_close,
                    "open_0900": open_0900,
                    "median_wall": median_wall,
                })

            day_counts_by_period[asset]["FULL"] += 1
            if d_str <= "2026-06-30":
                day_counts_by_period[asset]["IS"] += 1
            else:
                day_counts_by_period[asset]["OOS"] += 1
            if d_str >= "2026-11-01":
                day_counts_by_period[asset]["NOV_DEC"] += 1
            day_counts_by_period[asset]["GAP_BIG" if is_big_gap else "GAP_NORMAL"] += 1
            day_gap_meta[(d_str, asset)] = {"is_big_gap": is_big_gap, "gap_pct": gap_pct}

            # Causal D_oi < D
            prior_oi = [od for od in oi_dates if od < d_str]
            d_oi = prior_oi[-1] if prior_oi else None
            session_date = datetime.date.fromisoformat(d_str)
            win_factor = 1.0
            dol_carry_map: Dict[str, float] = {}
            front_exp = None
            df_front = pd.DataFrame()

            if d_oi is not None:
                df_ib, df_dl = b3_cache[d_oi]
                if asset == "WIN":
                    win_factor = estimate_win_factor(d_str, walls_day, win_hist_factors, session_date)
                    front_exp, df_front = select_ibov_front_month(df_ib, d_oi)
                else:
                    sel_exps, df_front, dol_carry_map = select_dol_front_month(df_dl, d_oi, session_date)
                    front_exp = sel_exps[0] if sel_exps else None
            dol_primary_carry = dol_carry_map.get(front_exp, 1.0) if front_exp else 1.0

            # Causal prior-20-day volatility & 20-touch scoreboards
            if len(prior_ranges) >= 5:
                r20_pts = float(np.mean(prior_ranges[-20:]))
                r20_pct = float(np.mean(prior_range_pcts[-20:]))
                strong_cnt = int(sum(prior_strong_flags[-20:]))
            else:
                r20_pts = 2600.0 if asset == "WIN" else 65.0
                r20_pct = 1.60 if asset == "WIN" else 1.15
                strong_cnt = 4

            adaptive = _adaptive_params_for_asset(asset, r20_pts, r20_pct, strong_cnt)
            adapt_thr = adaptive["adaptive_audit_thr_pts"]
            half_w = adaptive["adaptive_half_width_pts"]
            is_hv = adaptive["high_vol_mode"]
            ext_shift = (
                min(225.0, _round_to_tick(0.07 * r20_pts, 5.0))
                if asset == "WIN"
                else min(6.0, _round_to_tick(0.07 * r20_pts, 0.5))
            )

            w23_tail = prior_w23_outcomes[-20:]
            w1_tail = prior_w1_outcomes[-20:]
            w23_pct = (sum(1 for x in w23_tail if x == "HOLD") / len(w23_tail) * 100.0) if len(w23_tail) >= 10 else 65.0
            w1_pct = (sum(1 for x in w1_tail if x == "HOLD") / len(w1_tail) * 100.0) if len(w1_tail) >= 10 else 60.0
            w1_allowed = w1_pct >= 55.0
            reach_lim = 1.2 * r20_pts
            sz_maj = 0.5 if (len(w23_tail) >= 10 and w23_pct < 55.0) else 1.0
            sz_loc = 0.5 if (len(w1_tail) >= 10 and w1_pct < 55.0) else 1.0

            per_anchor_w1: Dict[str, List[float]] = {}
            per_anchor_v3: Dict[str, List[Tuple[float, float]]] = {}

            for anchor_mode in ANCHORS:
                anchor_px = open_0900 if anchor_mode == "OPEN_0900" else prev_close
                strike_gex_map = compute_strike_abs_gex_map(
                    asset, df_front, anchor_px, session_date, win_factor, dol_carry_map
                )

                enriched_walls: List[dict] = []
                for w in real_walls:
                    px = float(w["price"])
                    wd = int(w["width"])
                    abs_gex = abs(float(w.get("gex", 0.0)))
                    if strike_gex_map:
                        if asset == "WIN":
                            est_k = round((px / win_factor) / 1000.0) * 1000.0
                            if abs(px - est_k * win_factor) <= 150.0 and est_k in strike_gex_map:
                                abs_gex = strike_gex_map[est_k]
                        else:
                            est_k = round((px / dol_primary_carry) / 10.0) * 10.0
                            if abs(px - est_k * dol_primary_carry) <= 4.0 and est_k in strike_gex_map:
                                abs_gex = strike_gex_map[est_k]
                    enriched_walls.append({"price": px, "width": wd, "abs_gex": abs_gex})

                w23_walls = [w for w in enriched_walls if w["width"] >= 2]
                w23_above = any(anchor_px < w["price"] <= anchor_px + reach_lim for w in w23_walls)
                w23_below = any(anchor_px - reach_lim <= w["price"] < anchor_px for w in w23_walls)

                local_top_walls: List[dict] = []
                w1_walls = [w for w in enriched_walls if w["width"] == 1]
                if not w23_above:
                    cands_ab = [w for w in w1_walls if anchor_px + 0.15 * half_w < w["price"] <= anchor_px + reach_lim]
                    if cands_ab:
                        cands_ab.sort(key=lambda x: (-x["abs_gex"], abs(x["price"] - anchor_px)))
                        local_top_walls.append(cands_ab[0])
                if not w23_below:
                    cands_bl = [w for w in w1_walls if anchor_px - reach_lim <= w["price"] < anchor_px - 0.15 * half_w]
                    if cands_bl:
                        cands_bl.sort(key=lambda x: (-x["abs_gex"], abs(x["price"] - anchor_px)))
                        local_top_walls.append(cands_bl[0])

                overlay_meta[anchor_mode][(d_str, asset)] = {
                    "w23_prices": [w["price"] for w in w23_walls],
                    "local_top_prices": [w["price"] for w in local_top_walls],
                    "half_w": half_w,
                }
                per_anchor_w1[anchor_mode] = sorted(w["price"] for w in local_top_walls)

                cands_v1 = [
                    {"wall_price": w["price"], "entry_px": w["price"], "width": w["width"],
                     "source_tier": f"W{w['width']}", "abs_gex": w["abs_gex"], "size": 1.0}
                    for w in w23_walls
                ]
                cands_v2 = list(cands_v1)
                if w1_allowed:
                    for w in local_top_walls:
                        cands_v2.append({
                            "wall_price": w["price"], "entry_px": w["price"], "width": 1,
                            "source_tier": "W1_TOP_GEX", "abs_gex": w["abs_gex"], "size": 1.0,
                        })

                cands_v3: List[dict] = []
                v3_pairs: List[Tuple[float, float]] = []
                for w in w23_walls:
                    ep = w["price"]
                    if is_hv and w["width"] == 2:
                        ep = (w["price"] - ext_shift) if w["price"] <= anchor_px else (w["price"] + ext_shift)
                    cands_v3.append({
                        "wall_price": w["price"], "entry_px": ep, "width": w["width"],
                        "source_tier": f"W{w['width']}_EXT" if (is_hv and w["width"] == 2) else f"W{w['width']}",
                        "abs_gex": w["abs_gex"], "size": sz_maj,
                    })
                    v3_pairs.append((w["price"], ep))
                if w1_allowed:
                    for w in local_top_walls:
                        cands_v3.append({
                            "wall_price": w["price"], "entry_px": w["price"], "width": 1,
                            "source_tier": "W1_TOP_GEX", "abs_gex": w["abs_gex"], "size": sz_loc,
                        })
                        v3_pairs.append((w["price"], w["price"]))
                per_anchor_v3[anchor_mode] = sorted(v3_pairs)

                for v_name, c_list in (
                    ("V1_W23_ADAPT", cands_v1),
                    ("V2_W23_TOP_GEX", cands_v2),
                    ("V3_FULL_ADAPT", cands_v3),
                ):
                    trs = simulate_variant_day(asset, d_str, m1, c_list, adapt_thr, approach_buf)
                    for t in trs:
                        t["variant"] = v_name
                        t["is_big_gap"] = is_big_gap
                    trades_by_anchor[anchor_mode].extend(trs)

            if per_anchor_w1["OPEN_0900"] == per_anchor_w1["PREV_CLOSE"]:
                same_w1_days += 1
            if per_anchor_v3["OPEN_0900"] == per_anchor_v3["PREV_CLOSE"]:
                same_v3_days += 1

            # EOD Causal State Update (AFTER session D ends)
            t_info = compute_clean_trend_day(asset, m1)
            prior_ranges.append(float(t_info["day_range"]))
            prior_range_pcts.append(float(t_info["day_range_pct"]))
            prior_strong_flags.append(bool(t_info["dir_efficiency"] >= 0.45 and t_info["best_clean_leg_pct"] >= (1.50 if asset == "WIN" else 1.10)))

            mod, hi, lo, cl = m1["mod"], m1["high"], m1["low"], m1["close"]
            scan_idx = np.where((mod >= 545) & (mod <= 1020))[0]
            if len(scan_idx) >= 10:
                for w in real_walls:
                    lvl, wd = float(w["price"]), int(w["width"])
                    side, ti = 0, -1
                    for i in scan_idx:
                        if side == 0:
                            if cl[i] >= lvl + approach_buf:
                                side = 1
                            elif cl[i] <= lvl - approach_buf:
                                side = -1
                            continue
                        if (side == 1 and lo[i] <= lvl + touch_tol) or (side == -1 and hi[i] >= lvl - touch_tol):
                            ti = int(i)
                            break
                    if ti < 0:
                        continue
                    out, _ = _evaluate_first_touch_outcome(hi, lo, cl, lvl, side, ti, adapt_thr)
                    if out in ("HOLD", "BREAK"):
                        if wd >= 2:
                            prior_w23_outcomes.append(out)
                        else:
                            prior_w1_outcomes.append(out)

        tot_d = day_counts_by_period[asset]["FULL"]
        agreement_stats[asset] = {
            "sessions": tot_d,
            "missing_prev_close_days": missing_prev_close,
            "big_gap_threshold_pct": round(big_gap_thr * 100.0, 2),
            "big_gap_days": day_counts_by_period[asset]["GAP_BIG"],
            "normal_gap_days": day_counts_by_period[asset]["GAP_NORMAL"],
            "max_abs_gap_pct": round(max_gap_pct * 100.0, 2),
            "same_w1_top_gex_days": same_w1_days,
            "same_w1_top_gex_pct": round((same_w1_days / tot_d * 100.0) if tot_d else 0.0, 1),
            "same_v3_zones_days": same_v3_days,
            "same_v3_zones_pct": round((same_v3_days / tot_d * 100.0) if tot_d else 0.0, 1),
        }

    print("[3/4] Consolidando resultados FULL / IS / OOS / NOV_DEC / GAP...")
    summary: Dict[str, dict] = {}
    for anchor_mode in ANCHORS:
        df_a = pd.DataFrame(trades_by_anchor[anchor_mode])
        summary[anchor_mode] = {}
        for asset in ("WIN", "WDO"):
            summary[anchor_mode][asset] = {}
            sub_a = df_a[df_a["asset"] == asset]
            dc = day_counts_by_period[asset]
            for v_name in VARIANTS:
                sub_v = sub_a[sub_a["variant"] == v_name]
                summary[anchor_mode][asset][v_name] = {
                    "FULL": summarize_trades(sub_v, dc["FULL"]),
                    "IS_H1": summarize_trades(sub_v[sub_v["date"] <= "2026-06-30"], dc["IS"]),
                    "OOS_H2": summarize_trades(sub_v[sub_v["date"] >= "2026-07-01"], dc["OOS"]),
                    "NOV_DEC": summarize_trades(sub_v[sub_v["date"] >= "2026-11-01"], dc["NOV_DEC"]),
                    "GAP_NORMAL": summarize_trades(sub_v[~sub_v["is_big_gap"]], dc["GAP_NORMAL"]),
                    "GAP_BIG": summarize_trades(sub_v[sub_v["is_big_gap"]], dc["GAP_BIG"]),
                }

    # Sanity check: V1_W23_ADAPT deve ser idêntica entre OPEN_0900 e PREV_CLOSE
    for asset in ("WIN", "WDO"):
        assert summary["OPEN_0900"][asset]["V1_W23_ADAPT"]["FULL"] == summary["PREV_CLOSE"][asset]["V1_W23_ADAPT"]["FULL"], \
            f"Sanity check V1 falhou para {asset}"

    print("[4/4] Cruzando overlay sobre o Portfólio Oficial (2.163 trades) e OOS 24k...")
    overlay_cmp: Dict[str, dict] = {a: {} for a in ANCHORS}
    for label, path in (
        ("portfolio_div_2163", os.path.join(PROJECT_ROOT, "research", "div_gate", "results", "portfolio_div_trades.csv")),
        ("oos_trades_24k", os.path.join(PROJECT_ROOT, "research", "div_gate", "results", "oos_trades.csv")),
    ):
        tr = pd.read_csv(path)
        for anchor_mode in ANCHORS:
            zones = []
            for _, r in tr.iterrows():
                meta = overlay_meta[anchor_mode].get((str(r["date"]), str(r["asset"])))
                if not meta:
                    zones.append("SEM_META")
                    continue
                ep = float(r["entry_price"])
                hw = meta["half_w"]
                if any(abs(ep - p) <= hw for p in meta["w23_prices"]):
                    zones.append("ZONA_W2_W3")
                elif any(abs(ep - p) <= hw for p in meta["local_top_prices"]):
                    zones.append("ZONA_TOP_GEX_LOCAL")
                else:
                    zones.append("FORA_OU_W1_COMUM")
            tr_c = tr.copy()
            tr_c["wall_zone"] = zones
            res_lbl = {}
            for asset in ("WIN", "WDO"):
                ta = tr_c[tr_c["asset"] == asset].copy()
                ta["brl_net"] = ta["brl_1c"]
                res_lbl[asset] = {
                    zk: summarize_trades(ta[ta["wall_zone"] == zk], ta[ta["wall_zone"] == zk]["date"].nunique())
                    for zk in ("ZONA_W2_W3", "ZONA_TOP_GEX_LOCAL", "FORA_OU_W1_COMUM")
                }
            overlay_cmp[anchor_mode][label] = res_lbl

    out_payload = {
        "generated_at": datetime.datetime.now().isoformat(),
        "day_counts": day_counts_by_period,
        "agreement_stats": agreement_stats,
        "roll_anomalies": roll_anomalies,
        "standalone_bt": summary,
        "portfolio_overlay": overlay_cmp,
    }
    json_path = os.path.join(OUT_DIR, "bt_anchor_open_vs_prev_close_2026.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(out_payload, f, indent=2, ensure_ascii=False)

    # Relatório Markdown
    md: List[str] = []
    md.append("# Comparativo Causal 2026 — Abertura (`OPEN_0900`) vs Fechamento Anterior (`PREV_CLOSE`)\n")
    md.append(f"Gerado em: `{out_payload['generated_at'][:19]}` | Rollovers/anomalias detectados: `{len(roll_anomalies)}`.\n")
    md.append("## Coincidência de Zonas entre Abertura e Fechamento Anterior\n")
    md.append("| Ativo | Pregões | Dias Gap Grande | Maior Gap | Mesmo W1 Top |GEX| | Mesmas Zonas V3 |")
    md.append("| :--- | ---: | ---: | ---: | ---: | ---: |")
    for asset in ("WIN", "WDO"):
        ag = agreement_stats[asset]
        md.append(
            f"| **{asset}** | {ag['sessions']} | {ag['big_gap_days']} (≥{ag['big_gap_threshold_pct']}%) | "
            f"{ag['max_abs_gap_pct']}% | {ag['same_w1_top_gex_days']}/{ag['sessions']} ({ag['same_w1_top_gex_pct']}%) | "
            f"{ag['same_v3_zones_days']}/{ag['sessions']} ({ag['same_v3_zones_pct']}%) |"
        )
    md.append("")

    for asset in ("WIN", "WDO"):
        md.append(f"## {asset} — Backtest Standalone em M1\n")
        for period, p_lbl in (
            ("FULL", "Ano 2026 Completo"),
            ("IS_H1", "In-Sample (Jan–Jun)"),
            ("OOS_H2", "Out-of-Sample (Jul–Dez)"),
            ("NOV_DEC", "Alta Vol (Nov–Dez)"),
            ("GAP_NORMAL", "Dias Gap Normal"),
            ("GAP_BIG", "Dias Gap Grande"),
        ):
            md.append(f"### {asset} · {p_lbl}\n")
            md.append("| Variante | Âncora | Dias | Trades | WR % | PF | Expect. (R$) | PnL Total (R$) | Max DD (R$) | Sharpe |")
            md.append("| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
            for v_name in VARIANTS:
                for anc, anc_lbl in (("OPEN_0900", "Abertura 09h"), ("PREV_CLOSE", "Fech. D-1")):
                    r = summary[anc][asset][v_name][period]
                    md.append(
                        f"| {v_name} | **{anc_lbl}** | {r['days']} | {r['trades']} | {r['win_rate_pct']}% | "
                        f"{r['pf']} | {r['exp_brl']:+.2f} | {r['total_pnl_brl']:+.1f} | {r['max_dd_brl']:.1f} | {r['sharpe_daily']} |"
                    )
            md.append("")

    md.append("## Overlay no Portfólio Oficial (`portfolio_div_trades.csv`, `ZONA_TOP_GEX_LOCAL`)\n")
    md.append("| Ativo | Âncora | Trades | WR % | PF | Expect. (R$/1c) | PnL Total (R$) | Max DD (R$) |")
    md.append("| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |")
    for asset in ("WIN", "WDO"):
        for anc, anc_lbl in (("OPEN_0900", "Abertura 09h"), ("PREV_CLOSE", "Fech. D-1")):
            r = overlay_cmp[anc]["portfolio_div_2163"][asset]["ZONA_TOP_GEX_LOCAL"]
            md.append(
                f"| **{asset}** | {anc_lbl} | {r['trades']} | {r['win_rate_pct']}% | {r['pf']} | "
                f"{r['exp_brl']:+.2f} | {r['total_pnl_brl']:+.1f} | {r['max_dd_brl']:.1f} |"
            )
    md.append("")

    md_path = os.path.join(OUT_DIR, "BT_ANCHOR_OPEN_VS_PREV_CLOSE_2026.md")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(md))

    # Print resumo no stdout
    print("\n--- RESUMO STANDALONE FULL 2026 ---")
    for asset in ("WIN", "WDO"):
        ag = agreement_stats[asset]
        print(f"\n[{asset}] Coincidência W1={ag['same_w1_top_gex_pct']}% | V3={ag['same_v3_zones_pct']}% | Gap>= {ag['big_gap_threshold_pct']}%: {ag['big_gap_days']}d | Roll anomalias: {sum(1 for x in roll_anomalies if x['asset']==asset)}")
        for v_name in ("V2_W23_TOP_GEX", "V3_FULL_ADAPT"):
            ro = summary["OPEN_0900"][asset][v_name]["FULL"]
            rp = summary["PREV_CLOSE"][asset][v_name]["FULL"]
            print(f"  {v_name} OPEN_0900 : T={ro['trades']} WR={ro['win_rate_pct']}% PF={ro['pf']} PnL=R${ro['total_pnl_brl']:+.1f} DD=R${ro['max_dd_brl']:.1f} Sh={ro['sharpe_daily']}")
            print(f"  {v_name} PREV_CLOSE: T={rp['trades']} WR={rp['win_rate_pct']}% PF={rp['pf']} PnL=R${rp['total_pnl_brl']:+.1f} DD=R${rp['max_dd_brl']:.1f} Sh={rp['sharpe_daily']}")
            gob = summary["OPEN_0900"][asset][v_name]["GAP_BIG"]
            gpb = summary["PREV_CLOSE"][asset][v_name]["GAP_BIG"]
            print(f"    (Só Gap Grande) OPEN: T={gob['trades']} WR={gob['win_rate_pct']}% PnL=R${gob['total_pnl_brl']:+.1f} | PREV_CLOSE: T={gpb['trades']} WR={gpb['win_rate_pct']}% PnL=R${gpb['total_pnl_brl']:+.1f}")

    print(f"\nSalvo em: {json_path} e {md_path}")


if __name__ == "__main__":
    run_comparison()
