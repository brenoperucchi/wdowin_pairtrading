# -*- coding: utf-8 -*-
"""
Fase 2B — Backtest Causal 2026: EA Limit Híbrido (100% Nativo MT5)
====================================================================
Simulação conservadora para portabilidade 1-para-1 em MQL5:
  - Preenchimento Limit realista: exige 1 tick além do preço da ordem (low <= ep - tick para BUY;
    high >= ep + tick para SELL), evitando ilusão de prioridade na fila.
  - Janela de entradas: 09:15..16:30 (evita leilão de abertura) | Flat obrigatório até 17:20.
  - Resolução minuto-a-minuto em M1 (SL sempre verificado antes de TP na mesma barra).
  - Custos reais B3: WIN 10 pts (R$ 2/1c) · WDO 0,5 pt (R$ 5/1c).

Variantes comparadas:
  L0_LIMIT_PURE_W23     : Sempre Limit em W2/W3 (1:1 adapt_thr, máx 2 SL/dia)
  L1_HYBRID_SWITCH_M5_W23: Vol Normal -> Limit W2/W3 (1:1) | Alta Vol -> Rejeição M5 (0.85/1.40 + BE)
  L2_HYBRID_SWITCH_M5_ALL: L1 + Top |GEX| Local (quando W1 20t >= 55%)
  L3_LIMIT_DEEP_HV_W23  : Vol Normal -> Limit W2/W3 (1:1) | Alta Vol -> Limit W2 estendido + 0.5x + máx 1 SL/dia
  L4_LIMIT_DEEP_HV_ALL  : L3 + Top |GEX| Local (0.5x em Alta Vol)
  L5_LIMIT_RR_BE_W23    : Vol Normal -> Limit W2/W3 (SL 0.90 / TP 1.25 + BE 0.70) | Alta Vol -> Rejeição M5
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
from research.gex_dashboard_validation.bt_mt5_rejection_ea_2026 import (
    extract_m5_session,
    simulate_m5_rejection_day,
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


def simulate_strict_limit_day(
    asset: str,
    d_str: str,
    m1: dict,
    candidates: List[dict],
    sl_pts: float,
    tp_pts: float,
    be_trigger_pts: Optional[float],
    max_sl_day: int,
    approach_buf: float,
) -> List[dict]:
    """
    Execução Limit conservadora em M1 (09:15..16:30 entradas, flat até 17:20 ou +60m):
    - Exige 1 tick além do preço (tick=5 WIN, 0.5 WDO) para preencher ordem Limit.
    - Verifica SL na barra de entrada (nunca credita TP na mesma barra de entrada).
    """
    if not candidates:
        return []

    mod, hi, lo, cl = m1["mod"], m1["high"], m1["low"], m1["close"]
    n = len(cl)

    tick = 5.0 if asset == "WIN" else 0.5
    cost_pts = 10.0 if asset == "WIN" else 0.5
    brl_per_pt = 0.20 if asset == "WIN" else 10.0

    valid_eod = np.where(mod <= 1040)[0]  # 17:20
    if len(valid_eod) == 0:
        return []
    eod_idx = int(valid_eod[-1])

    cand_state = [{"side": 0, "used": False, **c} for c in candidates]
    trades: List[dict] = []
    busy_until_idx = -1
    sl_day_cnt = 0

    for i in range(n):
        m_now = int(mod[i])
        if m_now < 555 or m_now > 990:  # 09:15 .. 16:30
            continue
        if max_sl_day > 0 and sl_day_cnt >= max_sl_day:
            break

        c_px = cl[i]
        for cs in cand_state:
            if cs["used"]:
                continue
            ep = float(cs["entry_px"])
            if c_px >= ep + approach_buf:
                cs["side"] = 1
            elif c_px <= ep - approach_buf:
                cs["side"] = -1

        if i <= busy_until_idx:
            continue

        triggered = []
        for cs in cand_state:
            if cs["used"] or cs["side"] == 0:
                continue
            ep = float(cs["entry_px"])
            # Strict 1-tick-through limit fill
            if cs["side"] == 1 and lo[i] <= (ep - tick):
                triggered.append(cs)
            elif cs["side"] == -1 and hi[i] >= (ep + tick):
                triggered.append(cs)

        if not triggered:
            continue

        triggered.sort(key=lambda x: abs(x["entry_px"] - c_px))
        chosen = triggered[0]
        chosen["used"] = True

        side = int(chosen["side"])
        ep = float(chosen["entry_px"])
        size = float(chosen["size"])

        sl_px = ep - sl_pts if side == 1 else ep + sl_pts
        tp_px = ep + tp_pts if side == 1 else ep - tp_pts
        be_px = ep + cost_pts if side == 1 else ep - cost_pts
        be_armed = False

        max_i = min(eod_idx, i + 60)
        exit_idx = max_i
        exit_px = float(cl[max_i])
        exit_reason = "TIME"

        for j in range(i, max_i + 1):
            cur_sl = be_px if be_armed else sl_px
            hit_sl = (lo[j] <= cur_sl) if side == 1 else (hi[j] >= cur_sl)
            hit_tp = (hi[j] >= tp_px) if side == 1 else (lo[j] <= tp_px)
            if hit_sl:
                exit_idx = j
                exit_px = cur_sl
                exit_reason = "BE" if be_armed else ("SL_SAMEBAR" if j == i else "SL")
                break
            if j > i and hit_tp:
                exit_idx = j
                exit_px = tp_px
                exit_reason = "TP"
                break
            if be_trigger_pts is not None and not be_armed:
                fav = (hi[j] - ep) if side == 1 else (ep - lo[j])
                if fav >= be_trigger_pts:
                    be_armed = True

        if exit_reason in ("SL", "SL_SAMEBAR"):
            sl_day_cnt += 1

        pts_gross = (exit_px - ep) * side
        pts_net = pts_gross - cost_pts
        brl_1c = pts_net * brl_per_pt
        brl_net = brl_1c * size
        busy_until_idx = exit_idx

        trades.append({
            "date": d_str,
            "month": d_str[:7],
            "asset": asset,
            "entry_mod": int(mod[i]),
            "exit_mod": int(mod[exit_idx]),
            "side": "BUY" if side == 1 else "SELL",
            "wall_price": float(chosen["price"]),
            "entry_price": ep,
            "exit_price": exit_px,
            "width": int(chosen["width"]),
            "source_tier": chosen["tier"],
            "size": size,
            "exit_reason": exit_reason,
            "pts_net": round(pts_net, 2),
            "brl_1c": round(brl_1c, 2),
            "brl_net": round(brl_net, 2),
        })

    return trades


def run_hybrid_bt() -> None:
    print("=" * 72)
    print("  FASE 2B — BACKTEST EA LIMIT HÍBRIDO 2026 (1-TICK FILL REALISTA)")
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

    variants = (
        "L0_LIMIT_PURE_W23",
        "L1_HYBRID_SWITCH_M5_W23",
        "L2_HYBRID_SWITCH_M5_ALL",
        "L3_LIMIT_DEEP_HV_W23",
        "L4_LIMIT_DEEP_HV_ALL",
        "L5_LIMIT_RR_BE_W23",
    )

    all_trades: List[dict] = []
    day_counts: Dict[str, Dict[str, int]] = {}

    print("[2/3] Simulando L0..L5 (WIN e WDO, zero look-ahead)...")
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
            is_hv = adaptive["high_vol_mode"]
            ext_beyond = adaptive["extension_beyond_pts"]
            ext_shift = (
                _round_to_tick(0.5 * ext_beyond, 5.0)
                if asset == "WIN"
                else _round_to_tick(0.5 * ext_beyond, 0.5)
            )
            reach_lim = 1.2 * r20_pts

            w1_tail = prior_w1_outcomes[-20:]
            w1_pct = (sum(1 for x in w1_tail if x == "HOLD") / len(w1_tail) * 100.0) if len(w1_tail) >= 10 else 60.0
            w1_allowed = w1_pct >= 55.0

            w23 = [
                {"price": w["price"], "entry_px": w["price"], "width": w["width"],
                 "abs_gex": w["abs_gex"], "tier": f"W{w['width']}", "size": 1.0}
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
                    top_local_w1.append({**cab[0], "entry_px": cab[0]["price"], "tier": "W1_TOP_GEX", "size": 1.0})
            if not w23_bl:
                cbl = [w for w in w1_pool if open_0900 - reach_lim <= w["price"] < open_0900 - 0.15 * half_w]
                if cbl:
                    cbl.sort(key=lambda x: (-x["abs_gex"], abs(x["price"] - open_0900)))
                    top_local_w1.append({**cbl[0], "entry_px": cbl[0]["price"], "tier": "W1_TOP_GEX", "size": 1.0})

            all_lvs = list(w23) + (top_local_w1 if w1_allowed else [])

            # L0: Always Pure Limit W2/W3
            t_l0 = simulate_strict_limit_day(asset, d_str, m1, w23, adapt_thr, adapt_thr, None, 2, approach_buf)
            for t in t_l0:
                t["variant"] = "L0_LIMIT_PURE_W23"
            all_trades.extend(t_l0)

            # L1 & L2: Normal Vol -> Limit 1:1 | High Vol -> M5 Rejection (0.85/1.40 + BE)
            for v_name, lvs in (("L1_HYBRID_SWITCH_M5_W23", w23), ("L2_HYBRID_SWITCH_M5_ALL", all_lvs)):
                if not is_hv:
                    trs = simulate_strict_limit_day(asset, d_str, m1, lvs, adapt_thr, adapt_thr, None, 2, approach_buf)
                else:
                    trs = simulate_m5_rejection_day(
                        asset, d_str, m5, m1, lvs, half_w, adapt_thr, True, 2, 0.85, 1.40, 0.70
                    )
                    for t in trs:
                        t["brl_1c"] = t["brl_net"]
                        t["size"] = 1.0
                for t in trs:
                    t["variant"] = v_name
                all_trades.extend(trs)

            # L3 & L4: Normal Vol -> Limit 1:1 | High Vol -> Deeper Limit W2 (+0.5*ext) + 0.5x + max 1 SL/day
            def _make_deep_hv_cands(base_lvs: List[dict], shift_w1: bool) -> List[dict]:
                if not is_hv:
                    return base_lvs
                out_c = []
                for c in base_lvs:
                    ep = c["price"]
                    tier = c["tier"]
                    if c["width"] == 2:
                        ep = (c["price"] - ext_shift) if c["price"] <= open_0900 else (c["price"] + ext_shift)
                        tier = "W2_DEEP_HV"
                    elif shift_w1 and c["width"] == 1:
                        w1_sh = _round_to_tick(0.35 * half_w, 5.0 if asset == "WIN" else 0.5)
                        ep = (c["price"] - w1_sh) if c["price"] <= open_0900 else (c["price"] + w1_sh)
                        tier = "W1_TOP_GEX_DEEP"
                    out_c.append({**c, "entry_px": ep, "tier": tier, "size": 0.5})
                return out_c

            for v_name, lvs, sw1 in (("L3_LIMIT_DEEP_HV_W23", w23, False), ("L4_LIMIT_DEEP_HV_ALL", all_lvs, True)):
                c_hv = _make_deep_hv_cands(lvs, sw1)
                trs = simulate_strict_limit_day(
                    asset, d_str, m1, c_hv, adapt_thr, adapt_thr, None, (1 if is_hv else 2), approach_buf
                )
                for t in trs:
                    t["variant"] = v_name
                all_trades.extend(trs)

            # L5: Normal Vol -> Limit W2/W3 (SL 0.90 / TP 1.25 + BE 0.70) | High Vol -> M5 Rejection
            if not is_hv:
                t_l5 = simulate_strict_limit_day(
                    asset, d_str, m1, w23, 0.90 * adapt_thr, 1.25 * adapt_thr, 0.70 * adapt_thr, 2, approach_buf
                )
            else:
                t_l5 = simulate_m5_rejection_day(
                    asset, d_str, m5, m1, w23, half_w, adapt_thr, True, 2, 0.85, 1.40, 0.70
                )
                for t in t_l5:
                    t["brl_1c"] = t["brl_net"]
                    t["size"] = 1.0
            for t in t_l5:
                t["variant"] = "L5_LIMIT_RR_BE_W23"
            all_trades.extend(t_l5)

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
    df_tr.to_csv(os.path.join(OUT_DIR, "bt_mt5_limit_hybrid_trades_2026.csv"), index=False)

    print("[3/3] Consolidando BT_MT5_LIMIT_HYBRID_REPORT_2026.md...")
    summary: Dict[str, dict] = {}
    verdicts: Dict[str, dict] = {}
    monthly_top: Dict[str, dict] = {}

    for asset in ("WIN", "WDO"):
        summary[asset] = {}
        verdicts[asset] = {}
        sub_a = df_tr[df_tr["asset"] == asset]
        dc = day_counts[asset]
        nd_floor = -150.0 if asset == "WIN" else -300.0

        best_var = None
        best_score = -999.0

        for v_name in variants:
            sub_v = sub_a[sub_a["variant"] == v_name]
            res_v = {
                "FULL": summarize_trades(sub_v, dc["FULL"]),
                "IS_H1": summarize_trades(sub_v[sub_v["date"] <= "2026-06-30"], dc["IS"]),
                "OOS_H2": summarize_trades(sub_v[sub_v["date"] >= "2026-07-01"], dc["OOS"]),
                "NOV_DEC": summarize_trades(sub_v[sub_v["date"] >= "2026-11-01"], dc["NOV_DEC"]),
            }
            summary[asset][v_name] = res_v

            is_pf, oos_pf = res_v["IS_H1"]["pf"], res_v["OOS_H2"]["pf"]
            full_r = res_v["FULL"]
            nd_pnl = res_v["NOV_DEC"]["total_pnl_brl"]
            if is_pf >= 1.50 and oos_pf >= 1.50 and full_r["trades"] >= 60 and full_r["pnl_dd"] >= 3.0 and nd_pnl >= nd_floor:
                ver = "APROVADO PARA MQL5"
            elif full_r["pf"] >= 1.40 and oos_pf >= 1.35:
                ver = "CANDIDATO PARCIAL (AJUSTAR)"
            else:
                ver = "REPROVADO"
            verdicts[asset][v_name] = ver

            sc = min(is_pf, oos_pf) * 10.0 + full_r["pnl_dd"]
            if full_r["trades"] >= 50 and sc > best_score:
                best_score = sc
                best_var = v_name

        if best_var:
            sub_best = sub_a[sub_a["variant"] == best_var]
            m_tbl = {}
            for mo, grp in sub_best.groupby("month"):
                m_tbl[str(mo)] = {
                    "trades": int(len(grp)),
                    "wr_pct": round(float((grp["brl_net"] > 0).mean() * 100.0), 1),
                    "pnl_brl": round(float(grp["brl_net"].sum()), 1),
                }
            monthly_top[asset] = {"variant": best_var, "months": m_tbl}

    out_json = {
        "generated_at": datetime.datetime.now().isoformat(),
        "day_counts": day_counts,
        "strategies": summary,
        "verdicts": verdicts,
        "monthly_top": monthly_top,
    }
    with open(os.path.join(OUT_DIR, "bt_mt5_limit_hybrid_summary_2026.json"), "w", encoding="utf-8") as f:
        json.dump(out_json, f, indent=2, ensure_ascii=False)

    md = []
    md.append("# Fase 2B — Backtest EA Limit Híbrido 2026 (1-Tick Fill Realista, 100% MT5)\n")
    md.append(f"Gerado em: `{out_json['generated_at'][:19]}` | Janela: `09:15–16:30` | Flat `17:20` | Fill Limit exige **1 tick além do preço** | Custos: WIN `10 pts (R$ 2/1c)` · WDO `0.5 pt (R$ 5/1c)`.\n")

    for asset in ("WIN", "WDO"):
        md.append(f"## {asset}\n")
        for period, p_lbl in (("FULL", "Ano 2026 Completo"), ("IS_H1", "In-Sample (Jan–Jun)"), ("OOS_H2", "Out-of-Sample (Jul–Dez)"), ("NOV_DEC", "Alta Vol (Nov–Dez)")):
            md.append(f"### {asset} · {p_lbl}\n")
            md.append("| Variante | Dias | Trades | WR % | PF | Expect. (R$) | PnL Total (R$) | Max DD (R$) | Sharpe | PnL/DD |")
            md.append("| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
            for v_name in variants:
                r = summary[asset][v_name][period]
                md.append(f"| **{v_name}** | {r['days']} | {r['trades']} | {r['win_rate_pct']}% | {r['pf']} | {r['exp_brl']:+.2f} | {r['total_pnl_brl']:+.1f} | {r['max_dd_brl']:.1f} | {r['sharpe_daily']} | {r['pnl_dd']} |")
            md.append("")

        md.append(f"### Veredito {asset}\n")
        for v_name in variants:
            is_r = summary[asset][v_name]["IS_H1"]
            oos_r = summary[asset][v_name]["OOS_H2"]
            nd_r = summary[asset][v_name]["NOV_DEC"]
            f_r = summary[asset][v_name]["FULL"]
            md.append(f"- `{v_name}`: **{verdicts[asset][v_name]}** (Trades=`{f_r['trades']}`, IS PF=`{is_r['pf']}`, OOS PF=`{oos_r['pf']}`, PnL/DD=`{f_r['pnl_dd']}`, Nov–Dez=`R$ {nd_r['total_pnl_brl']:+.1f}`)")
        md.append("")

        mt = monthly_top.get(asset)
        if mt:
            md.append(f"### {asset} · Consistência Mensal do Melhor Candidato (`{mt['variant']}`)\n")
            md.append("| Mês | Trades | WR % | PnL (R$) |")
            md.append("| :--- | ---: | ---: | ---: |")
            for mo, mr in sorted(mt["months"].items()):
                md.append(f"| {mo} | {mr['trades']} | {mr['wr_pct']}% | {mr['pnl_brl']:+.1f} |")
            md.append("")

    with open(os.path.join(OUT_DIR, "BT_MT5_LIMIT_HYBRID_REPORT_2026.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(md))

    print("Concluído! Relatório salvo em:", os.path.join(OUT_DIR, "BT_MT5_LIMIT_HYBRID_REPORT_2026.md"))


if __name__ == "__main__":
    run_hybrid_bt()
