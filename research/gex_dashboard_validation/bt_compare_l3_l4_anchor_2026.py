# -*- coding: utf-8 -*-
"""
Comparativo Causal 2026 do Motor MT5 L3/L4 (1-Tick Fill Realista):
  Âncora na Abertura (OPEN_0900) vs Fechamento Anterior (PREV_CLOSE c/ trava de rolagem).

Avalia exatamente o motor L3 (`L3_LIMIT_DEEP_HV_W23`: Vol Normal Limit W2/W3 1.0x máx 2 SL;
Alta Vol Limit W2 estendida 0.5x máx 1 SL) e L4 (`L4_LIMIT_DEEP_HV_ALL`: + W1 Top |GEX|),
para WIN e WDO, preservando intactos os arquivos oficiais anteriores.
"""
from __future__ import annotations

import datetime
import json
import os
import sys
from typing import Dict, List, Optional

import numpy as np
import pandas as pd

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.eod_walls_audit import _adaptive_params_for_asset, _evaluate_first_touch_outcome, _round_to_tick
from core.profit_wall_players_engine import _load_profit_min_index
from research.gex_dashboard_validation.bt_adaptive_weighted_walls_2026 import (
    compute_strike_abs_gex_map,
    summarize_trades,
)
from research.gex_dashboard_validation.bt_compare_anchor_open_vs_prev_close_2026 import (
    _extract_cached_m1,
    _find_prev_close,
)
from research.gex_dashboard_validation.bt_mt5_limit_hybrid_2026 import (
    GEX_DATA_DIR,
    OUT_DIR,
    simulate_strict_limit_day,
)
from research.gex_dashboard_validation.bt_mt5_rejection_ea_2026 import extract_m5_session
from research.gex_dashboard_validation.validate_3_blocks_2026 import (
    compute_clean_trend_day,
    discover_b3_oi_files,
    estimate_win_factor,
    load_walls_history,
    parse_b3_csv_fast_lines,
    select_dol_front_month,
    select_ibov_front_month,
)

ANCHORS = ("OPEN_0900", "PREV_CLOSE")
VARIANTS = ("L3_LIMIT_DEEP_HV_W23", "L3_UNIFORM_1C", "L4_LIMIT_DEEP_HV_ALL")


def _positive_months_stats(df_sub: pd.DataFrame) -> dict:
    if df_sub.empty:
        return {"pos": 0, "total": 0, "by_month": {}}
    grp = df_sub.groupby("month")["brl_net"].sum().sort_index()
    by_m = {str(k): round(float(v), 1) for k, v in grp.items()}
    pos = sum(1 for v in grp.values if float(v) > 0.0)
    return {"pos": int(pos), "total": int(len(grp)), "by_month": by_m}


def run_l3_l4_anchor_compare() -> None:
    print("=" * 78)
    print("  BT CAUSAL 2026 — MOTOR MT5 L3 & L4: OPEN_0900 vs PREV_CLOSE (WIN & WDO)")
    print("=" * 78)

    df_hist_ref = pd.read_csv(os.path.join(GEX_DATA_DIR, "b3_gex_history_2026.csv"), sep=";")
    win_hist_factors = {
        str(r["date"]): float(r["f_win"]) / float(r["s_ibov"])
        for _, r in df_hist_ref.iterrows()
        if float(r["s_ibov"]) > 0 and float(r["f_win"]) > 0
    }

    oi_files = discover_b3_oi_files()
    oi_dates = sorted(oi_files.keys())
    print(f"[1/3] Carregando {len(oi_dates)} arquivos B3 OI...")
    b3_cache = {d: parse_b3_csv_fast_lines(oi_files[d], datetime.date.fromisoformat(d)) for d in oi_dates}

    trades_by_anchor: Dict[str, List[dict]] = {a: [] for a in ANCHORS}
    day_counts: Dict[str, Dict[str, int]] = {}
    roll_guard_triggers: List[dict] = []

    print("[2/3] Simulando L3 e L4 em M1 (1-Tick Fill Realista, 09:15-16:30, Flat 17:20)...")
    for asset in ("WIN", "WDO"):
        min_idx = _load_profit_min_index(asset)
        sorted_all_days = sorted(d for d in min_idx.keys() if min_idx[d].get("m1") is not None)
        m1_cache: Dict[str, Optional[dict]] = {}
        walls_by_day = load_walls_history(asset)
        common_days = sorted(
            d for d in min_idx.keys()
            if d.startswith("2026-") and d in walls_by_day
            and min_idx[d].get("m1") is not None and min_idx[d].get("m5") is not None
        )

        prior_ranges: List[float] = []
        prior_range_pcts: List[float] = []
        prior_strong_flags: List[bool] = []
        prior_w1_outcomes: List[str] = []

        approach_buf = 100.0 if asset == "WIN" else 8.0
        touch_tol = 25.0 if asset == "WIN" else 2.0
        day_counts[asset] = {"FULL": 0, "IS": 0, "OOS": 0, "NOV_DEC": 0}

        for d_str in common_days:
            m1 = _extract_cached_m1(min_idx, m1_cache, d_str)
            m5 = extract_m5_session(min_idx[d_str]["m5"], d_str)
            if m1 is None or m5 is None:
                continue

            walls_day = walls_by_day[d_str]
            real_walls = [w for w in walls_day if w["type"] == "Wall"]
            if not real_walls:
                continue

            open_0900 = float(m1["open"][0])
            median_wall = float(np.median([w["price"] for w in real_walls]))
            if abs(open_0900 - median_wall) / open_0900 > 0.15:
                continue

            prev_close_raw, prev_date = _find_prev_close(min_idx, sorted_all_days, m1_cache, d_str)
            prev_close_safe = (
                prev_close_raw is not None
                and prev_close_raw > 0.0
                and abs(prev_close_raw - open_0900) / open_0900 <= 0.05
                and abs(prev_close_raw - median_wall) / median_wall <= 0.08
            )
            if prev_close_raw is not None and prev_close_raw > 0.0 and not prev_close_safe:
                roll_guard_triggers.append({
                    "asset": asset,
                    "date": d_str,
                    "prev_date": prev_date,
                    "prev_close_raw": prev_close_raw,
                    "open_0900": open_0900,
                    "median_wall": median_wall,
                })
            prev_close_anchor = float(prev_close_raw) if prev_close_safe else open_0900

            day_counts[asset]["FULL"] += 1
            if d_str <= "2026-06-30":
                day_counts[asset]["IS"] += 1
            else:
                day_counts[asset]["OOS"] += 1
            if d_str >= "2026-11-01":
                day_counts[asset]["NOV_DEC"] += 1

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
            dol_carry = dol_carry_map.get(front_exp, 1.0) if front_exp else 1.0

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
            ext_beyond = adaptive["extension_beyond_pts"]
            ext_shift = _round_to_tick(0.5 * ext_beyond, 5.0 if asset == "WIN" else 0.5)
            reach_lim = 1.2 * r20_pts

            w1_tail = prior_w1_outcomes[-20:]
            w1_pct = (sum(1 for x in w1_tail if x == "HOLD") / len(w1_tail) * 100.0) if len(w1_tail) >= 10 else 60.0
            w1_allowed = w1_pct >= 55.0

            for anchor_mode in ANCHORS:
                anchor_px = open_0900 if anchor_mode == "OPEN_0900" else prev_close_anchor
                strike_gex_map = compute_strike_abs_gex_map(
                    asset, df_front, anchor_px, session_date, win_factor, dol_carry_map
                )

                enriched: List[dict] = []
                for w in real_walls:
                    px = float(w["price"])
                    wd = int(w["width"])
                    ag = abs(float(w.get("gex", 0.0)))
                    if strike_gex_map:
                        est_k = (
                            round((px / win_factor) / 1000.0) * 1000.0
                            if asset == "WIN"
                            else round((px / dol_carry) / 10.0) * 10.0
                        )
                        res = abs(px - est_k * (win_factor if asset == "WIN" else dol_carry))
                        if res <= (150.0 if asset == "WIN" else 4.0) and est_k in strike_gex_map:
                            ag = strike_gex_map[est_k]
                    enriched.append({"price": px, "width": wd, "abs_gex": ag})

                w23 = [
                    {"price": w["price"], "entry_px": w["price"], "width": w["width"],
                     "abs_gex": w["abs_gex"], "tier": f"W{w['width']}", "size": 1.0}
                    for w in enriched if w["width"] >= 2
                ]
                w23_ab = any(anchor_px < w["price"] <= anchor_px + reach_lim for w in w23)
                w23_bl = any(anchor_px - reach_lim <= w["price"] < anchor_px for w in w23)

                w1_pool = [w for w in enriched if w["width"] == 1]
                top_local_w1: List[dict] = []
                if not w23_ab:
                    cab = [w for w in w1_pool if anchor_px + 0.15 * half_w < w["price"] <= anchor_px + reach_lim]
                    if cab:
                        cab.sort(key=lambda x: (-x["abs_gex"], abs(x["price"] - anchor_px)))
                        top_local_w1.append({**cab[0], "entry_px": cab[0]["price"], "tier": "W1_TOP_GEX", "size": 1.0})
                if not w23_bl:
                    cbl = [w for w in w1_pool if anchor_px - reach_lim <= w["price"] < anchor_px - 0.15 * half_w]
                    if cbl:
                        cbl.sort(key=lambda x: (-x["abs_gex"], abs(x["price"] - anchor_px)))
                        top_local_w1.append({**cbl[0], "entry_px": cbl[0]["price"], "tier": "W1_TOP_GEX", "size": 1.0})

                all_lvs = list(w23) + (top_local_w1 if w1_allowed else [])

                def _make_deep_hv_cands(base_lvs: List[dict], shift_w1: bool, hv_size: float) -> List[dict]:
                    if not is_hv:
                        return base_lvs
                    out_c = []
                    for c in base_lvs:
                        ep = c["price"]
                        tier = c["tier"]
                        if c["width"] == 2:
                            ep = (c["price"] - ext_shift) if c["price"] <= anchor_px else (c["price"] + ext_shift)
                            tier = "W2_DEEP_HV"
                        elif shift_w1 and c["width"] == 1:
                            w1_sh = _round_to_tick(0.35 * half_w, 5.0 if asset == "WIN" else 0.5)
                            ep = (c["price"] - w1_sh) if c["price"] <= anchor_px else (c["price"] + w1_sh)
                            tier = "W1_TOP_GEX_DEEP"
                        out_c.append({**c, "entry_px": ep, "tier": tier, "size": hv_size})
                    return out_c

                for v_name, lvs, sw1, hv_sz in (
                    ("L3_LIMIT_DEEP_HV_W23", w23, False, 0.5),
                    ("L3_UNIFORM_1C", w23, False, 1.0),
                    ("L4_LIMIT_DEEP_HV_ALL", all_lvs, True, 0.5),
                ):
                    c_hv = _make_deep_hv_cands(lvs, sw1, hv_sz)
                    trs = simulate_strict_limit_day(
                        asset, d_str, m1, c_hv, adapt_thr, adapt_thr, None, (1 if is_hv else 2), approach_buf
                    )
                    for t in trs:
                        t["variant"] = v_name
                    trades_by_anchor[anchor_mode].extend(trs)

            # EOD causal buffer update
            t_info = compute_clean_trend_day(asset, m1)
            prior_ranges.append(float(t_info["day_range"]))
            prior_range_pcts.append(float(t_info["day_range_pct"]))
            prior_strong_flags.append(bool(t_info["dir_efficiency"] >= 0.45 and t_info["best_clean_leg_pct"] >= (1.50 if asset == "WIN" else 1.10)))

            m1_mod, m1_hi, m1_lo, m1_cl = m1["mod"], m1["high"], m1["low"], m1["close"]
            scan_idx = np.where((m1_mod >= 545) & (m1_mod <= 1020))[0]
            if len(scan_idx) >= 10:
                for w in real_walls:
                    if int(w["width"]) != 1:
                        continue
                    lvl = float(w["price"])
                    side, ti = 0, -1
                    for i in scan_idx:
                        if side == 0:
                            if m1_cl[i] >= lvl + approach_buf:
                                side = 1
                            elif m1_cl[i] <= lvl - approach_buf:
                                side = -1
                            continue
                        if (side == 1 and m1_lo[i] <= lvl + touch_tol) or (side == -1 and m1_hi[i] >= lvl - touch_tol):
                            ti = int(i)
                            break
                    if ti >= 0:
                        out, _ = _evaluate_first_touch_outcome(m1_hi, m1_lo, m1_cl, lvl, side, ti, adapt_thr)
                        if out in ("HOLD", "BREAK"):
                            prior_w1_outcomes.append(out)

    print("[3/3] Consolidando BT_L3_L4_ANCHOR_COMPARE_2026.md...")
    summary: Dict[str, dict] = {}
    months_info: Dict[str, dict] = {}
    for anchor_mode in ANCHORS:
        df_tr = pd.DataFrame(trades_by_anchor[anchor_mode])
        summary[anchor_mode] = {}
        months_info[anchor_mode] = {}
        for asset in ("WIN", "WDO"):
            summary[anchor_mode][asset] = {}
            months_info[anchor_mode][asset] = {}
            sub_a = df_tr[df_tr["asset"] == asset]
            dc = day_counts[asset]
            for v_name in VARIANTS:
                sub_v = sub_a[sub_a["variant"] == v_name]
                summary[anchor_mode][asset][v_name] = {
                    "FULL": summarize_trades(sub_v, dc["FULL"]),
                    "IS_H1": summarize_trades(sub_v[sub_v["date"] <= "2026-06-30"], dc["IS"]),
                    "OOS_H2": summarize_trades(sub_v[sub_v["date"] >= "2026-07-01"], dc["OOS"]),
                    "NOV_DEC": summarize_trades(sub_v[sub_v["date"] >= "2026-11-01"], dc["NOV_DEC"]),
                }
                months_info[anchor_mode][asset][v_name] = _positive_months_stats(sub_v)

    out_json = {
        "generated_at": datetime.datetime.now().isoformat(),
        "day_counts": day_counts,
        "roll_guard_triggers": roll_guard_triggers,
        "summary": summary,
        "monthly": months_info,
    }
    json_path = os.path.join(OUT_DIR, "bt_l3_l4_anchor_compare_2026.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(out_json, f, indent=2, ensure_ascii=False)

    md: List[str] = []
    md.append("# Comparativo Causal 2026 — Motor MT5 L3/L4: Abertura (`OPEN_0900`) vs Fechamento D-1 (`PREV_CLOSE`)\n")
    md.append(f"Gerado em: `{out_json['generated_at'][:19]}` | Travas de rolagem acionadas: `{len(roll_guard_triggers)}`.\n")
    for asset in ("WIN", "WDO"):
        md.append(f"## {asset}\n")
        for period, p_lbl in (
            ("FULL", "Ano 2026 Completo"),
            ("IS_H1", "In-Sample (Jan–Jun)"),
            ("OOS_H2", "Out-of-Sample (Jul–Dez)"),
            ("NOV_DEC", "Alta Vol (Nov–Dez)"),
        ):
            md.append(f"### {asset} · {p_lbl}\n")
            md.append("| Variante | Âncora | Trades | WR % | PF | Expect. (R$) | PnL Total (R$) | Max DD (R$) | Sharpe | PnL/DD | Meses+ |")
            md.append("| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |")
            for v_name in VARIANTS:
                for anc, anc_lbl in (("OPEN_0900", "Abertura 09h"), ("PREV_CLOSE", "Fech. D-1")):
                    r = summary[anc][asset][v_name][period]
                    m = months_info[anc][asset][v_name]
                    m_txt = f"{m['pos']}/{m['total']}" if period == "FULL" else "—"
                    md.append(
                        f"| {v_name} | **{anc_lbl}** | {r['trades']} | {r['win_rate_pct']}% | {r['pf']} | "
                        f"{r['exp_brl']:+.2f} | {r['total_pnl_brl']:+.1f} | {r['max_dd_brl']:.1f} | {r['sharpe_daily']} | {r['pnl_dd']} | {m_txt} |"
                    )
            md.append("")

    md_path = os.path.join(OUT_DIR, "BT_L3_L4_ANCHOR_COMPARE_2026.md")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(md))

    print("\n--- RESUMO COMPARATIVO L3 & L4 (FULL 2026) ---")
    for asset in ("WIN", "WDO"):
        print(f"\n=== {asset} ({day_counts[asset]['FULL']} dias) ===")
        for v_name in VARIANTS:
            for anc, anc_lbl in (("OPEN_0900", "OPEN_0900 "), ("PREV_CLOSE", "PREV_CLOSE")):
                r = summary[anc][asset][v_name]["FULL"]
                ro = summary[anc][asset][v_name]["OOS_H2"]
                rn = summary[anc][asset][v_name]["NOV_DEC"]
                m = months_info[anc][asset][v_name]
                print(
                    f"  {v_name:22s} [{anc_lbl}] | FULL: T={r['trades']:3d} WR={r['win_rate_pct']:4.1f}% PF={r['pf']:4.2f} PnL=R${r['total_pnl_brl']:+7.1f} DD=R${r['max_dd_brl']:5.1f} Sh={r['sharpe_daily']:4.2f} M+={m['pos']}/{m['total']} | OOS PF={ro['pf']:4.2f} (R${ro['total_pnl_brl']:+6.1f}) | NovDez=R${rn['total_pnl_brl']:+6.1f}"
                )
    print(f"\nTravas de rolagem acionadas: {roll_guard_triggers}")
    print(f"Arquivos salvos em: {json_path} e {md_path}")


if __name__ == "__main__":
    run_l3_l4_anchor_compare()
