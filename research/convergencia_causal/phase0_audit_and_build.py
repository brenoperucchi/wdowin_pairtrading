# -*- coding: utf-8 -*-
"""
Fase 0 — Auditoria de Causalidade + Base Congelada (224 pregões).

1) Parte A: Testa `analyze_asset()` em prefixos temporais (t = 20, 40, 60, 80) vs. dia completo
   em 3 pregões ao longo do ano para classificar cada coluna em `CAUSAL_WHITELIST` ou
   `BANNED_NON_CAUSAL` (qualquer coluna que repinta ou muda com barras futuras é banida).
2) Parte B: Constrói `research/convergencia_causal/dataset_224d.pkl` mantendo apenas colunas
   da whitelist + features recalculadas incrementalmente de `0..i` (VWAP, POC, ATR14,
   extremos do dia, toques de Wall e divergência v3.2 bruta sem apagar sinais).
"""
from __future__ import annotations

import copy
import glob
import json
import os
import pickle
import sys
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

_ESP = os.path.join(ROOT, "research", "div_master", "especialistas")
if _ESP not in sys.path:
    sys.path.insert(0, _ESP)

import core.setups_live as sl
sl.trades_for = lambda *a, **kw: []  # evita chamadas lentas de trades no script de pesquisa

import modulo as _M
from core.gex_live_dealer_engine import gex_dealer_engine_singleton


def wall_tier(w: Optional[dict]) -> Tuple[float, str]:
    if not w:
        return 0.0, "SEM WALL"
    wt = str(w.get("type") or "")
    wd = int(w.get("width") or 1)
    if (
        wt in ("MaxGamma", "MinGamma")
        or bool(w.get("is_local_call_wall"))
        or bool(w.get("is_local_put_wall"))
        or wd >= 3
    ):
        return 3.0, "FORTE"
    if wt == "GammaFlip" or bool(w.get("is_strike_flip")) or wd == 2:
        return 2.0, "MÉDIA"
    if "mid" in wt.lower():
        return 0.5, "MID"
    return 1.0, "LEVE"


def nearest_wall_side(bar: dict, walls: List[dict], tol: float) -> Tuple[float, float, float, float]:
    h = float(bar.get("high") or 0.0)
    l = float(bar.get("low") or 0.0)
    c = float(bar.get("close") or 0.0)
    res_t, res_px = 0.0, 0.0
    sup_t, sup_px = 0.0, 0.0
    for w in walls:
        wp = float(w.get("price") or 0.0)
        if wp <= 0:
            continue
        t = w["_tier"]
        if abs(h - wp) <= tol or (l < wp and h >= wp - tol * 0.5 and c <= wp + tol * 0.5):
            if t > res_t or (t == res_t and res_px > 0 and abs(h - wp) < abs(h - res_px)):
                res_t, res_px = t, wp
        if abs(l - wp) <= tol or (h > wp and l <= wp + tol * 0.5 and c >= wp - tol * 0.5):
            if t > sup_t or (t == sup_t and sup_px > 0 and abs(l - wp) < abs(l - sup_px)):
                sup_t, sup_px = t, wp
    return res_t, res_px, sup_t, sup_px


def make_prefix_payload(full_payload: dict, cutoff_ts: int, cutoff_idx: int) -> Optional[dict]:
    """Constrói um payload estritamente truncado até cutoff_ts / cutoff_idx, sem campos de fim de dia."""
    m5_all = full_payload.get("m5_cvd_series") or []
    pref_m5 = []
    today_bars = []
    today_seen = 0
    for b in m5_all:
        if not isinstance(b, dict):
            continue
        if b.get("is_prev_day"):
            pref_m5.append(copy.deepcopy(b))
        else:
            raw_t = b.get("timestamp") if b.get("timestamp") is not None else b.get("time")
            keep = False
            if isinstance(raw_t, (int, float)) and cutoff_ts > 0:
                keep = int(raw_t) <= int(cutoff_ts)
            else:
                keep = today_seen <= cutoff_idx
            today_seen += 1
            if keep:
                bc = copy.deepcopy(b)
                pref_m5.append(bc)
                today_bars.append(bc)
    if len(today_bars) < 5:
        return None

    cum_pv = 0.0
    cum_v = 0.0
    hi = -1e18
    lo = 1e18
    for b in today_bars:
        h = float(b.get("high") or 0.0)
        l = float(b.get("low") or 0.0)
        c = float(b.get("close") or 0.0)
        if h > hi:
            hi = h
        if l < lo:
            lo = l
        v = float(b.get("total_vol") or (float(b.get("buy_vol") or 0.0) + float(b.get("sell_vol") or 0.0)) or 1.0)
        cum_pv += ((h + l + c) / 3.0) * v
        cum_v += v

    pref = copy.deepcopy(full_payload)
    pref["m5_cvd_series"] = pref_m5
    pref["open_price"] = float(today_bars[0].get("open") or today_bars[0].get("close") or 0.0)
    pref["last_price"] = float(today_bars[-1].get("close") or 0.0)
    pref["high_price"] = hi
    pref["low_price"] = lo
    pref["vwap"] = cum_pv / max(1.0, cum_v)
    for eod_key in ("volume_profile", "flow_compass", "session_totals", "walls_radar", "composite", "caminho_a", "caminho_b"):
        pref.pop(eod_key, None)
    return pref


def vals_equal(v1, v2) -> bool:
    if v1 is None and v2 is None:
        return True
    if type(v1) is bool or type(v2) is bool:
        return bool(v1) == bool(v2) if (v1 is not None and v2 is not None) else False
    if isinstance(v1, (int, float)) and isinstance(v2, (int, float)):
        return abs(float(v1) - float(v2)) <= 1e-4
    return v1 == v2


def run_part_a_audit(files: List[str]) -> Tuple[List[str], Dict[str, dict]]:
    sample_indices = [i for i in (50, 110, 200) if i < len(files)]
    if not sample_indices:
        sample_indices = [0, len(files) - 1]
    sample_files = [files[i] for i in sample_indices]
    print(f"=== PARTE A: AUDITORIA DE CAUSALIDADE EM {len(sample_files)} PREGOES ===")
    for sf in sample_files:
        print(f"  Amostra: {os.path.basename(sf)}")

    all_keys = set()
    mismatch_counts = defaultdict(int)
    mismatch_examples = {}
    total_bar_checks = 0

    for fp in sample_files:
        with open(fp, "r", encoding="utf-8") as f:
            raw = json.load(f)
        for sym in ("WIN", "WDO"):
            p_full = raw.get(sym)
            if not isinstance(p_full, dict):
                continue
            full_clean = copy.deepcopy(p_full)
            for k in ("caminho_a", "caminho_b"):
                full_clean.pop(k, None)
            full_ca = gex_dealer_engine_singleton.analyze_asset(full_clean)
            full_m5 = [b for b in (full_ca.get("m5_dealer_vs_flow_series") or []) if not b.get("is_prev_day") and b.get("time")]
            if len(full_m5) < 40:
                continue
            for b in full_m5:
                all_keys.update(b.keys())

            for t in (20, 40, 60, 80):
                if t >= len(full_m5):
                    continue
                cutoff_ts = int(full_m5[t].get("timestamp") or 0)
                pref_payload = make_prefix_payload(full_clean, cutoff_ts, t)
                if pref_payload is None:
                    continue
                pref_ca = gex_dealer_engine_singleton.analyze_asset(pref_payload)
                pref_m5 = [b for b in (pref_ca.get("m5_dealer_vs_flow_series") or []) if not b.get("is_prev_day") and b.get("time")]
                n_cmp = min(t + 1, len(pref_m5), len(full_m5))
                for i in range(n_cmp):
                    total_bar_checks += 1
                    fb = full_m5[i]
                    pb = pref_m5[i]
                    for k in all_keys:
                        if not vals_equal(pb.get(k), fb.get(k)):
                            mismatch_counts[k] += 1
                            if k not in mismatch_examples:
                                mismatch_examples[k] = f"{os.path.basename(fp)} {sym} t={t} i={i}: pref={pb.get(k)!r} vs full={fb.get(k)!r}"

    assert total_bar_checks > 500, f"Auditoria invalida: apenas {total_bar_checks} barras comparadas!"

    whitelist = sorted(k for k in all_keys if mismatch_counts[k] == 0)
    banned = {
        k: {"mismatches": int(mismatch_counts[k]), "example": mismatch_examples.get(k, "")}
        for k in sorted(all_keys)
        if mismatch_counts[k] > 0
    }

    print(f"\nTotal barras comparadas: {total_bar_checks} | Total colunas: {len(all_keys)}")
    print(f"CAUSAL_WHITELIST ({len(whitelist)} colunas com 0 repintura):")
    print(" ", ", ".join(whitelist))
    print(f"\nBANNED_NON_CAUSAL ({len(banned)} colunas que mudaram com barras futuras):")
    for k, info in banned.items():
        print(f"  - {k}: {info['mismatches']} diffs | ex: {info['example']}")

    return whitelist, banned


def build_asset_record(sym: str, payload: dict, whitelist: set) -> Optional[dict]:
    ca = gex_dealer_engine_singleton.analyze_asset(payload)
    m5 = [b for b in (ca.get("m5_dealer_vs_flow_series") or []) if not b.get("is_prev_day") and b.get("time")]
    if len(m5) < 40:
        return None

    walls_raw = list(payload.get("all_walls") or [])
    if not walls_raw:
        return None
    walls = []
    for w in walls_raw:
        wp = float(w.get("price") or 0.0)
        if wp <= 0:
            continue
        t, lbl = wall_tier(w)
        walls.append({"price": wp, "type": str(w.get("type") or ""), "_tier": t, "_tier_lbl": lbl})
    if not walls:
        return None

    P = _M.PARAMS[sym]
    levels = sorted(w["price"] for w in walls if w["type"] in _M.LEVEL_TYPES)
    tol = 120.0 if sym == "WIN" else 4.5
    poc_step = 25.0 if sym == "WIN" else 1.0
    tick = P["tick"]
    gamma_flip = float(payload.get("gamma_flip") or 0.0)
    max_gamma = float(payload.get("max_gamma") or 0.0)
    min_gamma = float(payload.get("min_gamma") or 0.0)

    bars_m = []
    for b in m5:
        bars_m.append({
            "time": str(b["time"])[:5],
            "open": float(b.get("open") or 0.0),
            "high": float(b.get("high") or 0.0),
            "low": float(b.get("low") or 0.0),
            "close": float(b.get("close") or 0.0),
            "wave": float(b.get("smart_swing_wave") or 0.0),
        })
    atr_m = _M.atr_series(bars_m, tick)
    cands = _M.engine_v32(bars_m, levels, P, "common", atr=atr_m, opt=_M.V32_PROD)
    trigs, _ = _M.triggers(bars_m, cands, P)
    first_trig = {}
    for x in trigs:
        key = (int(x["dir"]), int(x["j"]))
        if key not in first_trig or int(x["idx"]) < int(first_trig[key]["idx"]):
            first_trig[key] = x

    div_by_conf = {}
    for c in cands:
        ci = int(c["conf"])
        tr = first_trig.get((int(c["dir"]), int(c["j"])))
        has_trig = bool(tr is not None and int(tr.get("idx", 10**9)) <= ci)
        is_super = bool((c.get("c1") is not None or c.get("c2") is not None) and c.get("day") is not None)
        w_raw = c.get("c1") if c.get("c1") is not None else c.get("c2")
        # nearest wall anchored
        w_match = None
        if w_raw is not None:
            best_d = 1e9
            for w in walls:
                d_w = abs(float(w_raw) - w["price"])
                if d_w <= (140.0 if sym == "WIN" else 5.0) * 1.5 and d_w < best_d:
                    best_d = d_w; w_match = w
        div_wt = w_match["_tier"] if w_match else 0.0
        div_by_conf.setdefault(ci, []).append({
            "div_dir": int(c["dir"]),
            "div_j": int(c["j"]),
            "div_k": int(c["k"]),
            "div_ext": bool(c.get("ext")),
            "div_super": is_super,
            "div_wall_tier": div_wt,
            "div_has_trig": has_trig,
        })

    # Precompute incremental strictly causal features 0..i
    cum_pv = 0.0
    cum_v = 0.0
    vp_bins: Dict[float, float] = defaultdict(float)
    best_poc_bin = 0.0
    best_poc_vol = -1.0
    day_hi = -1e18
    day_lo = 1e18
    trs: List[float] = []
    strong_walls = [w for w in walls if w["_tier"] >= 2.0]

    OHLCV_KEYS = {"time", "open", "high", "low", "close", "buy_vol", "sell_vol", "total_vol"}
    keep_keys = set(whitelist) | OHLCV_KEYS

    clean_bars = []
    for i, raw_b in enumerate(m5):
        b = {k: raw_b.get(k) for k in keep_keys if k in raw_b}
        t_str = str(raw_b["time"])[:5]
        o = float(raw_b.get("open") or 0.0)
        h = float(raw_b.get("high") or 0.0)
        l = float(raw_b.get("low") or 0.0)
        c = float(raw_b.get("close") or 0.0)
        bv = float(raw_b.get("buy_vol") or 0.0)
        sv = float(raw_b.get("sell_vol") or 0.0)
        v = float(raw_b.get("total_vol") or (bv + sv) or 1.0)
        b["time"] = t_str
        b["open"], b["high"], b["low"], b["close"] = o, h, l, c
        b["buy_vol"], b["sell_vol"], b["total_vol"] = bv, sv, v

        pc = float(m5[i - 1].get("close") or o) if i > 0 else o
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
        atr14 = float(np.mean(trs[max(0, i - 14):i + 1]))
        if atr14 <= 0:
            atr14 = 100.0 if sym == "WIN" else 4.0

        tp = (h + l + c) / 3.0
        cum_pv += tp * v
        cum_v += v
        vwap_inc = cum_pv / max(1.0, cum_v)

        pbin = round(round(tp / poc_step) * poc_step, 1)
        vp_bins[pbin] += v
        if vp_bins[pbin] > best_poc_vol:
            best_poc_vol = vp_bins[pbin]
            best_poc_bin = pbin

        if h > day_hi:
            day_hi = h
        if l < day_lo:
            day_lo = l

        res_t, res_px, sup_t, sup_px = nearest_wall_side(b, walls, tol)
        above_w = [w["price"] - c for w in strong_walls if w["price"] > c]
        below_w = [c - w["price"] for w in strong_walls if w["price"] < c]
        next_res_dist_atr = (min(above_w) / atr14) if above_w else 99.0
        next_sup_dist_atr = (min(below_w) / atr14) if below_w else 99.0

        b["atr14"] = atr14
        b["vwap_inc"] = vwap_inc
        b["poc_inc"] = best_poc_bin
        b["day_high_inc"] = day_hi
        b["day_low_inc"] = day_lo
        b["above_flip"] = (c > gamma_flip) if gamma_flip > 0 else None
        b["res_t"] = res_t
        b["res_px"] = res_px
        b["sup_t"] = sup_t
        b["sup_px"] = sup_px
        b["next_res_dist_atr"] = next_res_dist_atr
        b["next_sup_dist_atr"] = next_sup_dist_atr
        b["divs"] = div_by_conf.get(i, [])
        clean_bars.append(b)

    return {
        "sym": sym,
        "walls": walls,
        "gamma_flip": gamma_flip,
        "max_gamma": max_gamma,
        "min_gamma": min_gamma,
        "bars": clean_bars,
        "t_map": {clean_bars[i]["time"]: i for i in range(len(clean_bars))},
    }


def main():
    files = sorted(glob.glob(os.path.join(ROOT, "data", "processed", "gex_historical_sessions_v1", "*.json")))
    print(f"Arquivos JSON encontrados: {len(files)}")

    whitelist, banned = run_part_a_audit(files)
    wl_set = set(whitelist)

    print("\n=== PARTE B: CONSTRUINDO DATASET CONGELADO 100% CAUSAL ===")
    sessions = []
    valid_dates = []
    for fp in files:
        d = os.path.basename(fp).replace(".json", "")
        try:
            with open(fp, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except Exception:
            continue
        wp, dp = raw.get("WIN"), raw.get("WDO")
        if not (isinstance(wp, dict) and isinstance(dp, dict)):
            continue
        if len(wp.get("m5_cvd_series") or []) < 40 or len(dp.get("m5_cvd_series") or []) < 40:
            continue
        if not (wp.get("all_walls") and dp.get("all_walls")):
            continue
        try:
            w_rec = build_asset_record("WIN", wp, wl_set)
            d_rec = build_asset_record("WDO", dp, wl_set)
        except Exception:
            continue
        if w_rec is None or d_rec is None:
            continue
        sessions.append({"date": d, "WIN": w_rec, "WDO": d_rec})
        valid_dates.append(d)

    split_idx = len(sessions) // 2
    out_path = os.path.join(ROOT, "research", "convergencia_causal", "dataset_224d.pkl")
    with open(out_path, "wb") as f:
        pickle.dump(
            {
                "dates": valid_dates,
                "split_idx": split_idx,
                "whitelist": whitelist,
                "banned": banned,
                "sessions": sessions,
            },
            f,
            protocol=pickle.HIGHEST_PROTOCOL,
        )
    print(f"Dataset salvo em {out_path}")
    print(f"Sessoes validas: {len(sessions)} ({valid_dates[0]} .. {valid_dates[-1]})")
    print(f"TRAIN (1o semestre): 0..{split_idx-1} ({valid_dates[0]} .. {valid_dates[split_idx-1]}, {split_idx} pregoes)")
    print(f"OOS   (2o semestre): {split_idx}..{len(sessions)-1} ({valid_dates[split_idx]} .. {valid_dates[-1]}, {len(sessions)-split_idx} pregoes)")


if __name__ == "__main__":
    main()
