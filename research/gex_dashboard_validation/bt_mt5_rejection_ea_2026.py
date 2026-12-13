# -*- coding: utf-8 -*-
"""
Fase 2 — Backtest Causal 2026 (100% Nativo MT5, Zero Profit-Only Features):
Testa gatilhos de rejeição em M5 dentro das Zonas Adaptativas com Peso Real (|GEX|),
entrando estritamente na ABERTURA do M1 imediatamente seguinte ao fechamento da barra M5,
com resolução minuto-a-minuto no M1 (SL verificado antes de TP/BE).

Variantes comparadas:
  S1_M5_REJ_BASE        : W2/W3 + Top |GEX| Local, rejeição M5, 1:1 (TP=SL=adapt_thr), saída 90m
  S2_M5_REJ_VOL_GUARD   : S1 + Volume M5 >= 1.15 * SMA12 + trava máx 2 SL/dia
  S3_M5_REJ_RR_BE       : S2 + SL=0.85*thr, TP=1.40*thr, Breakeven em +0.70*thr
  S4_M5_REJ_W23_ONLY    : Mesmo gatilho/saídas de S3 apenas em W2/W3 globais
  S5_M5_REJ_TOP_GEX_ONLY: Mesmo gatilho/saídas de S3 apenas na Top |GEX| por lado (<=1.2*Rng20d)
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

from core.eod_walls_audit import _adaptive_params_for_asset, _evaluate_first_touch_outcome
from core.profit_wall_players_engine import _load_profit_min_index
from research.gex_dashboard_validation.bt_adaptive_weighted_walls_2026 import (
    compute_strike_abs_gex_map,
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

OUT_DIR = os.path.dirname(os.path.abspath(__file__))
GEX_DATA_DIR = os.path.join(PROJECT_ROOT, "gex", "data")


def extract_m5_session(arr: np.ndarray, iso_date: str) -> Optional[dict]:
    ts_raw = np.round((arr["dt"] - 25569.0) * 86400.0).astype(np.int64)
    ts_min = ((ts_raw + 30) // 60) * 60
    day_epoch = int(datetime.datetime.strptime(iso_date, "%Y-%m-%d").replace(tzinfo=datetime.timezone.utc).timestamp())
    mod = (ts_min - day_epoch) // 60
    mask = (mod >= 540) & (mod <= 1050)
    if np.sum(mask) < 15:
        return None
    sub = arr[mask]
    m_sub = mod[mask]
    order = np.argsort(m_sub)
    sub = sub[order]
    m_sub = m_sub[order]
    return {
        "mod": m_sub.astype(np.int64),
        "open": sub["open"].astype(np.float64),
        "high": sub["high"].astype(np.float64),
        "low": sub["low"].astype(np.float64),
        "close": sub["close"].astype(np.float64),
        "vol": sub["qty_vol"].astype(np.float64),
    }


def simulate_m5_rejection_day(
    asset: str,
    d_str: str,
    m5: dict,
    m1: dict,
    levels: List[dict],
    half_w: float,
    adapt_thr: float,
    require_vol: bool,
    max_sl_day: int,
    sl_mult: float,
    tp_mult: float,
    be_trigger_mult: Optional[float],
) -> List[dict]:
    if not levels:
        return []

    m5_mod, m5_o, m5_h, m5_l, m5_c, m5_v = (
        m5["mod"], m5["open"], m5["high"], m5["low"], m5["close"], m5["vol"]
    )
    m1_mod, m1_o, m1_h, m1_l, m1_c = (
        m1["mod"], m1["open"], m1["high"], m1["low"], m1["close"]
    )

    valid_eod = np.where(m1_mod <= 1040)[0]  # flat <= 17:20
    if len(valid_eod) == 0:
        return []
    eod_m1_idx = int(valid_eod[-1])

    cost_pts = 10.0 if asset == "WIN" else 0.5
    brl_per_pt = 0.20 if asset == "WIN" else 10.0
    sl_pts = sl_mult * adapt_thr
    tp_pts = tp_mult * adapt_thr
    be_pts = (be_trigger_mult * adapt_thr) if be_trigger_mult is not None else None

    used_levels = set()
    trades: List[dict] = []
    busy_until_m1_mod = -1
    sl_count_day = 0

    for k in range(len(m5_mod)):
        bar_start = int(m5_mod[k])
        bar_close_mod = bar_start + 5
        if bar_start < 555 or bar_start > 990:  # 09:15 .. 16:30
            continue
        if max_sl_day > 0 and sl_count_day >= max_sl_day:
            break
        if bar_close_mod <= busy_until_m1_mod:
            continue

        # Volume filter (12-bar SMA strictly causal <= k)
        if require_vol:
            v_start = max(0, k - 12)
            sma_v = float(np.mean(m5_v[v_start:k])) if k > v_start else float(m5_v[k])
            if sma_v > 0 and m5_v[k] < 1.15 * sma_v:
                continue

        o, h, l, c = float(m5_o[k]), float(m5_h[k]), float(m5_l[k]), float(m5_c[k])
        rng = max(h - l, 1e-9)
        lower_wick = min(o, c) - l
        upper_wick = h - max(o, c)

        # Look at previous M5 close (or open) to ensure approach from the right side
        prev_c = float(m5_c[k - 1]) if k > 0 else o

        signals = []
        for idx_lvl, lv in enumerate(levels):
            if idx_lvl in used_levels:
                continue
            px = float(lv["price"])
            # Support rejection (BUY): came from above/near and tested into [px - 1.2*adapt_thr, px + half_w]
            if prev_c >= px - 0.5 * half_w and l <= px + half_w and l >= px - 1.2 * adapt_thr:
                is_bull_rej = (c > o or (lower_wick / rng) >= 0.35) and (c >= px - 0.35 * half_w) and (c > l + 0.30 * rng)
                if is_bull_rej:
                    signals.append((abs(px - l), idx_lvl, 1, lv))
            # Resistance rejection (SELL): came from below/near and tested into [px - half_w, px + 1.2*adapt_thr]
            if prev_c <= px + 0.5 * half_w and h >= px - half_w and h <= px + 1.2 * adapt_thr:
                is_bear_rej = (c < o or (upper_wick / rng) >= 0.35) and (c <= px + 0.35 * half_w) and (c < h - 0.30 * rng)
                if is_bear_rej:
                    signals.append((abs(h - px), idx_lvl, -1, lv))

        if not signals:
            continue

        signals.sort(key=lambda x: x[0])
        _, chosen_idx, side, chosen_lv = signals[0]

        # Next M1 bar open strictly >= bar_close_mod
        entry_cands = np.where((m1_mod >= bar_close_mod) & (m1_mod <= bar_close_mod + 5))[0]
        if len(entry_cands) == 0:
            continue
        e_i = int(entry_cands[0])
        if e_i > eod_m1_idx:
            continue

        used_levels.add(chosen_idx)
        ep = float(m1_o[e_i])
        sl_px = ep - sl_pts if side == 1 else ep + sl_pts
        tp_px = ep + tp_pts if side == 1 else ep - tp_pts
        be_px = ep + cost_pts if side == 1 else ep - cost_pts
        be_armed = False

        max_m1_i = min(eod_m1_idx, e_i + 90)
        exit_i = max_m1_i
        exit_px = float(m1_c[max_m1_i])
        exit_reason = "TIME"

        for j in range(e_i, max_m1_i + 1):
            cur_sl = be_px if be_armed else sl_px
            hit_sl = (m1_l[j] <= cur_sl) if side == 1 else (m1_h[j] >= cur_sl)
            hit_tp = (m1_h[j] >= tp_px) if side == 1 else (m1_l[j] <= tp_px)

            # Conservative: SL checked before TP on the same M1 bar; on entry bar e_i ignore same-bar TP
            if hit_sl:
                exit_i = j
                exit_px = cur_sl
                exit_reason = "BE" if be_armed else "SL"
                break
            if j > e_i and hit_tp:
                exit_i = j
                exit_px = tp_px
                exit_reason = "TP"
                break
            if be_pts is not None and not be_armed:
                fav = (m1_h[j] - ep) if side == 1 else (ep - m1_l[j])
                if fav >= be_pts:
                    be_armed = True

        if exit_reason == "SL":
            sl_count_day += 1

        pts_gross = (exit_px - ep) * side
        pts_net = pts_gross - cost_pts
        brl_net = pts_net * brl_per_pt
        busy_until_m1_mod = int(m1_mod[exit_i])

        trades.append({
            "date": d_str,
            "month": d_str[:7],
            "asset": asset,
            "entry_mod": int(m1_mod[e_i]),
            "exit_mod": int(m1_mod[exit_i]),
            "side": "BUY" if side == 1 else "SELL",
            "wall_price": float(chosen_lv["price"]),
            "width": int(chosen_lv["width"]),
            "source_tier": chosen_lv["tier"],
            "entry_price": ep,
            "exit_price": exit_px,
            "exit_reason": exit_reason,
            "pts_net": round(pts_net, 2),
            "brl_net": round(brl_net, 2),
        })

    return trades


def run_bt() -> None:
    print("=" * 72)
    print("  FASE 2 — BACKTEST EA NATIVO MT5 (REJEIÇÃO M5 EM ZONAS PONDERADAS)")
    print("=" * 72)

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

    strats = (
        "S1_M5_REJ_BASE",
        "S2_M5_REJ_VOL_GUARD",
        "S3_M5_REJ_RR_BE",
        "S4_M5_REJ_W23_ONLY",
        "S5_M5_REJ_TOP_GEX_ONLY",
    )

    all_trades: List[dict] = []
    day_counts: Dict[str, Dict[str, int]] = {}

    print("[2/3] Simulando S1..S5 (fechamento M5 -> abertura M1 seguinte)...")
    for asset in ("WIN", "WDO"):
        min_idx = _load_profit_min_index(asset)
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
            m1 = extract_m1_session(min_idx[d_str]["m1"], d_str)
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

            strike_gex_map = compute_strike_abs_gex_map(
                asset, df_front, open_0900, session_date, win_factor, dol_carry_map
            )
            dol_carry = dol_carry_map.get(front_exp, 1.0) if front_exp else 1.0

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
            reach_lim = 1.2 * r20_pts

            w1_tail = prior_w1_outcomes[-20:]
            w1_pct = (sum(1 for x in w1_tail if x == "HOLD") / len(w1_tail) * 100.0) if len(w1_tail) >= 10 else 60.0
            w1_allowed = w1_pct >= 55.0

            w23 = [
                {"price": w["price"], "width": w["width"], "abs_gex": w["abs_gex"], "tier": f"W{w['width']}"}
                for w in enriched if w["width"] >= 2
            ]
            w23_ab = any(open_0900 < w["price"] <= open_0900 + reach_lim for w in w23)
            w23_bl = any(open_0900 - reach_lim <= w["price"] < open_0900 for w in w23)

            w1_pool = [w for w in enriched if w["width"] == 1]
            top_local_w1: List[dict] = []
            if not w23_ab:
                cab = [w for w in w1_pool if open_0900 + 0.15 * half_w < w["price"] <= open_0900 + reach_lim]
                if cab:
                    cab.sort(key=lambda x: (-x["abs_gex"], abs(x["price"] - open_0900)))
                    top_local_w1.append({**cab[0], "tier": "W1_TOP_GEX"})
            if not w23_bl:
                cbl = [w for w in w1_pool if open_0900 - reach_lim <= w["price"] < open_0900 - 0.15 * half_w]
                if cbl:
                    cbl.sort(key=lambda x: (-x["abs_gex"], abs(x["price"] - open_0900)))
                    top_local_w1.append({**cbl[0], "tier": "W1_TOP_GEX"})

            lv_w23_plus_loc = list(w23) + (top_local_w1 if w1_allowed else [])

            # Single Top |GEX| level per side within +-1.2 * range_20d (any width)
            all_ab = [w for w in enriched if open_0900 + 0.15 * half_w < w["price"] <= open_0900 + reach_lim]
            all_bl = [w for w in enriched if open_0900 - reach_lim <= w["price"] < open_0900 - 0.15 * half_w]
            lv_top_gex_only: List[dict] = []
            if all_ab:
                all_ab.sort(key=lambda x: (-x["abs_gex"], abs(x["price"] - open_0900)))
                lv_top_gex_only.append({**all_ab[0], "tier": f"TOP_GEX_W{all_ab[0]['width']}"})
            if all_bl:
                all_bl.sort(key=lambda x: (-x["abs_gex"], abs(x["price"] - open_0900)))
                lv_top_gex_only.append({**all_bl[0], "tier": f"TOP_GEX_W{all_bl[0]['width']}"})

            configs = (
                ("S1_M5_REJ_BASE", lv_w23_plus_loc, False, 0, 1.00, 1.00, None),
                ("S2_M5_REJ_VOL_GUARD", lv_w23_plus_loc, True, 2, 1.00, 1.00, None),
                ("S3_M5_REJ_RR_BE", lv_w23_plus_loc, True, 2, 0.85, 1.40, 0.70),
                ("S4_M5_REJ_W23_ONLY", w23, True, 2, 0.85, 1.40, 0.70),
                ("S5_M5_REJ_TOP_GEX_ONLY", lv_top_gex_only, True, 2, 0.85, 1.40, 0.70),
            )
            for s_name, lvs, req_v, max_sl, sl_m, tp_m, be_m in configs:
                trs = simulate_m5_rejection_day(
                    asset, d_str, m5, m1, lvs, half_w, adapt_thr, req_v, max_sl, sl_m, tp_m, be_m
                )
                for t in trs:
                    t["strategy"] = s_name
                all_trades.extend(trs)

            # EOD causal buffer update
            t_info = compute_clean_trend_day(asset, m1)
            prior_ranges.append(float(t_info["day_range"]))
            prior_range_pcts.append(float(t_info["day_range_pct"]))
            prior_strong_flags.append(bool(t_info["dir_efficiency"] >= 0.45 and t_info["best_clean_leg_pct"] >= (1.50 if asset == "WIN" else 1.10)))

            m1_mod, m1_hi, m1_lo, m1_cl = m1["mod"], m1["high"], m1["low"], m1["close"]
            scan_idx = np.where((m1_mod >= 545) & (m1_mod <= 1020))[0]
            if len(scan_idx) >= 10:
                for w in enriched:
                    if w["width"] != 1:
                        continue
                    lvl = w["price"]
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

    df_tr = pd.DataFrame(all_trades)
    df_tr.to_csv(os.path.join(OUT_DIR, "bt_mt5_ea_trades_2026.csv"), index=False)

    print("[3/3] Consolidando BT_MT5_EA_REPORT_2026.md...")
    summary: Dict[str, dict] = {}
    for asset in ("WIN", "WDO"):
        summary[asset] = {}
        sub_a = df_tr[df_tr["asset"] == asset]
        dc = day_counts[asset]
        for s_name in strats:
            sub_s = sub_a[sub_a["strategy"] == s_name]
            summary[asset][s_name] = {
                "FULL": summarize_trades(sub_s, dc["FULL"]),
                "IS_H1": summarize_trades(sub_s[sub_s["date"] <= "2026-06-30"], dc["IS"]),
                "OOS_H2": summarize_trades(sub_s[sub_s["date"] >= "2026-07-01"], dc["OOS"]),
                "NOV_DEC": summarize_trades(sub_s[sub_s["date"] >= "2026-11-01"], dc["NOV_DEC"]),
            }

    out_json = {
        "generated_at": datetime.datetime.now().isoformat(),
        "day_counts": day_counts,
        "strategies": summary,
    }
    with open(os.path.join(OUT_DIR, "bt_mt5_ea_summary_2026.json"), "w", encoding="utf-8") as f:
        json.dump(out_json, f, indent=2, ensure_ascii=False)

    md = []
    md.append("# Fase 2 — Backtest EA Nativo MT5 (Rejeição M5 em Zonas Adaptativas + `|GEX|`)\n")
    md.append(f"Gerado em: `{out_json['generated_at'][:19]}` | Entrada na **abertura do M1 seguinte** ao fechamento M5 | Custos: WIN `10 pts (R$ 2/1c)` · WDO `0.5 pt (R$ 5/1c)`.\n")

    for asset in ("WIN", "WDO"):
        md.append(f"## {asset}\n")
        for period, p_lbl in (("FULL", "Ano 2026 Completo"), ("IS_H1", "In-Sample (Jan–Jun)"), ("OOS_H2", "Out-of-Sample (Jul–Dez)"), ("NOV_DEC", "Alta Vol (Nov–Dez)")):
            md.append(f"### {asset} · {p_lbl}\n")
            md.append("| Estratégia | Dias | Trades | WR % | PF | Expect. (R$) | PnL Total (R$) | Max DD (R$) | Sharpe | PnL/DD |")
            md.append("| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
            for s_name in strats:
                r = summary[asset][s_name][period]
                md.append(f"| **{s_name}** | {r['days']} | {r['trades']} | {r['win_rate_pct']}% | {r['pf']} | {r['exp_brl']:+.2f} | {r['total_pnl_brl']:+.1f} | {r['max_dd_brl']:.1f} | {r['sharpe_daily']} | {r['pnl_dd']} |")
            md.append("")

        md.append(f"### Veredito {asset} (Critério: PF >= 1.50 em IS e OOS + sobrevivência em Nov–Dez)\n")
        for s_name in strats:
            is_r = summary[asset][s_name]["IS_H1"]
            oos_r = summary[asset][s_name]["OOS_H2"]
            nd_r = summary[asset][s_name]["NOV_DEC"]
            if is_r["pf"] >= 1.50 and oos_r["pf"] >= 1.50 and nd_r["total_pnl_brl"] >= 0:
                v = "APROVADO PARA MQL5"
            elif oos_r["pf"] >= 1.35 and summary[asset][s_name]["FULL"]["pf"] >= 1.35:
                v = "AJUSTAR"
            else:
                v = "REPROVADO"
            md.append(f"- `{s_name}`: **{v}** (IS PF=`{is_r['pf']}`, OOS PF=`{oos_r['pf']}`, Nov–Dez=`R$ {nd_r['total_pnl_brl']:+.1f}`)")
        md.append("")

    with open(os.path.join(OUT_DIR, "BT_MT5_EA_REPORT_2026.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(md))

    print("Concluído! Relatório salvo em:", os.path.join(OUT_DIR, "BT_MT5_EA_REPORT_2026.md"))


if __name__ == "__main__":
    run_bt()
