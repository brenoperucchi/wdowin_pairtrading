# -*- coding: utf-8 -*-
"""
core/eod_walls_audit.py
=======================
Auditoria EOD causal (zero look-ahead) das MagicWalls (W2/W3) + calibração adaptativa
por volatilidade (Range médio dos últimos 20 pregões) para WIN e WDO.

Alimenta:
  - GET /api/eod-walls-audit e /api/morning-brief (Pré-Pregão 08:30 BRT)
  - Caixinhas de Zona de Interesse de Reversão e Placar dos 20 Últimos Toques nos painéis 5174 e 5178.
"""
from __future__ import annotations

import glob
import json
import math
import os
import re
import sys
import time
from datetime import date as dt_date, datetime, timezone
from typing import Dict, List, Optional, Tuple

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import numpy as np
import pandas as pd

from core.profit_wall_players_engine import _load_profit_min_index
from gex.engine.b3_dol_parser import parse_b3_oi
from gex.engine.b3_parser import _get_ibov_expiration
from gex.engine.mt5_prices import count_b3_business_days, get_b3_expected_win_contract

MT5_FILES_DIR = os.path.join(PROJECT_ROOT, "mt5", "Files")
GEX_DATA_DIR = os.path.join(PROJECT_ROOT, "gex", "data")
CACHE_PATH = os.path.join(GEX_DATA_DIR, "eod_walls_audit_cache.json")

_EVAL_WINDOW_SESSIONS = 100
_IBOV_MONTH_CODES = {
    "A": (1, "CALL"), "B": (2, "CALL"), "C": (3, "CALL"), "D": (4, "CALL"),
    "E": (5, "CALL"), "F": (6, "CALL"), "G": (7, "CALL"), "H": (8, "CALL"),
    "I": (9, "CALL"), "J": (10, "CALL"), "K": (11, "CALL"), "L": (12, "CALL"),
    "M": (1, "PUT"), "N": (2, "PUT"), "O": (3, "PUT"), "P": (4, "PUT"),
    "Q": (5, "PUT"), "R": (6, "PUT"), "S": (7, "PUT"), "T": (8, "PUT"),
    "U": (9, "PUT"), "V": (10, "PUT"), "W": (11, "PUT"), "X": (12, "PUT"),
}


def _round_to_tick(val: float, tick: float) -> float:
    return round(val / tick) * tick


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def _extract_m1_arrays(arr: np.ndarray, iso_date: str) -> Optional[Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]]:
    """Converte registros binários `.min` (Delphi dt) em arrays ordenados das 09:00–17:30."""
    ts_raw = np.round((arr["dt"] - 25569.0) * 86400.0).astype(np.int64)
    ts_min = ((ts_raw + 30) // 60) * 60
    day_epoch = int(datetime.strptime(iso_date, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
    mod = (ts_min - day_epoch) // 60
    mask = (mod >= 540) & (mod <= 1050)
    if int(np.sum(mask)) < 60:
        return None
    sub = arr[mask]
    m_sub = mod[mask]
    order = np.argsort(m_sub)
    sub = sub[order]
    m_sub = m_sub[order]
    return (
        m_sub.astype(np.int64),
        sub["open"].astype(np.float64),
        sub["high"].astype(np.float64),
        sub["low"].astype(np.float64),
        sub["close"].astype(np.float64),
    )


def _compute_session_trend_stats(
    asset: str,
    op: np.ndarray,
    hi: np.ndarray,
    lo: np.ndarray,
    cl: np.ndarray,
) -> dict:
    """Calcula range, eficiência direcional e maior perna limpa (recuo interno <= 30%)."""
    open_0900 = float(op[0])
    close_eod = float(cl[-1])
    day_range = float(np.max(hi) - np.min(lo))
    day_range_pct = (day_range / open_0900) * 100.0 if open_0900 > 0 else 0.0
    dir_eff = abs(close_eod - open_0900) / max(day_range, 1e-9)

    best_up = 0.0
    best_dn = 0.0
    n = len(cl)
    for i in range(n - 1):
        run_hi = hi[i:]
        max_pb = np.maximum.accumulate(np.maximum.accumulate(run_hi) - lo[i:])
        spans_up = run_hi - lo[i]
        v_up = (spans_up > 0) & (max_pb <= 0.30 * spans_up)
        v_up[0] = False
        if np.any(v_up):
            cand = float(np.max(spans_up[v_up]))
            if cand > best_up:
                best_up = cand

        run_lo = lo[i:]
        max_ru = np.maximum.accumulate(hi[i:] - np.minimum.accumulate(run_lo))
        spans_dn = hi[i] - run_lo
        v_dn = (spans_dn > 0) & (max_ru <= 0.30 * spans_dn)
        v_dn[0] = False
        if np.any(v_dn):
            cand = float(np.max(spans_dn[v_dn]))
            if cand > best_dn:
                best_dn = cand

    best_leg_pct = (max(best_up, best_dn) / open_0900) * 100.0 if open_0900 > 0 else 0.0
    if asset == "WIN":
        is_strong = (best_leg_pct >= 1.50) and (dir_eff >= 0.45)
    else:
        is_strong = (best_leg_pct >= 1.10) and (dir_eff >= 0.45)

    return {
        "day_range_pts": round(day_range, 1),
        "day_range_pct": round(day_range_pct, 2),
        "dir_efficiency": round(dir_eff, 3),
        "best_clean_leg_pct": round(best_leg_pct, 2),
        "is_strong_trend": bool(is_strong),
    }


def _evaluate_first_touch_outcome(
    hi: np.ndarray,
    lo: np.ndarray,
    cl: np.ndarray,
    lvl: float,
    side: int,
    start_i: int,
    thr_pts: float,
) -> Tuple[str, float]:
    """Avalia na janela de 60 minutos se a Wall segurou (+thr) antes de romper (-thr)."""
    end_i = min(len(cl), start_i + 61)
    fh = hi[start_i:end_i]
    fl = lo[start_i:end_i]
    if side == 1:
        hh = fh >= (lvl + thr_pts)
        hb = fl <= (lvl - thr_pts)
    else:
        hh = fl <= (lvl - thr_pts)
        hb = fh >= (lvl + thr_pts)

    ih = int(np.argmax(hh)) if np.any(hh) else 999999
    ib = int(np.argmax(hb)) if np.any(hb) else 999999
    idx60 = min(len(cl) - 1, start_i + 60)
    rev60 = float(side * (cl[idx60] - lvl))

    if ih == 999999 and ib == 999999:
        return "TIMEOUT", rev60
    if ih == ib:
        return "AMBIGUOUS", rev60
    return ("HOLD" if ih < ib else "BREAK"), rev60


def _adaptive_params_for_asset(asset: str, range_20d_pts: float, range_20d_pct: float, strong_20d_cnt: int) -> dict:
    if asset == "WIN":
        half_w = _clamp(_round_to_tick(0.10 * range_20d_pts, 5.0), 120.0, 420.0)
        audit_thr = max(200.0, _round_to_tick(0.12 * range_20d_pts, 5.0))
        high_vol = bool(range_20d_pct >= 2.00 or strong_20d_cnt >= 9)
        ext_beyond = min(450.0, _round_to_tick(0.14 * range_20d_pts, 5.0))
    else:
        half_w = _clamp(_round_to_tick(0.08 * range_20d_pts, 0.5), 3.0, 12.0)
        audit_thr = max(10.0, _round_to_tick(0.15 * range_20d_pts, 0.5))
        high_vol = bool(range_20d_pct >= 1.35 or strong_20d_cnt >= 8)
        ext_beyond = min(12.0, _round_to_tick(0.14 * range_20d_pts, 0.5))
    return {
        "adaptive_half_width_pts": round(float(half_w), 1),
        "adaptive_audit_thr_pts": round(float(audit_thr), 1),
        "high_vol_mode": high_vol,
        "extension_beyond_pts": round(float(ext_beyond), 1),
    }


def _audit_single_asset(asset: str) -> dict:
    walls_csv = os.path.join(
        MT5_FILES_DIR,
        "magicwalls_gex_win_history.csv" if asset == "WIN" else "magicwalls_gex_wdo_history.csv",
    )
    if not os.path.exists(walls_csv):
        return {"ok": False, "error": f"Arquivo não encontrado: {walls_csv}"}

    df_walls = pd.read_csv(walls_csv, sep=";")
    walls_by_day: Dict[str, List[Tuple[float, int]]] = {}
    for d_str, grp in df_walls[df_walls["type"] == "Wall"].groupby("session_date"):
        walls_by_day[str(d_str)] = [(float(r["price"]), int(r["width"])) for _, r in grp.iterrows()]

    min_idx = _load_profit_min_index(asset)
    common_days = sorted(
        d for d in min_idx.keys()
        if d in walls_by_day and min_idx[d].get("m1") is not None
    )
    if not common_days:
        return {"ok": False, "error": f"Sem interseção M1 x Walls para {asset}"}

    recent_days = common_days[-_EVAL_WINDOW_SESSIONS:]
    session_records: List[dict] = []
    m1_cache: Dict[str, Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = {}

    for d_str in recent_days:
        parsed = _extract_m1_arrays(min_idx[d_str]["m1"], d_str)
        if parsed is None:
            continue
        mod, op, hi, lo, cl = parsed
        m1_cache[d_str] = parsed
        t_stats = _compute_session_trend_stats(asset, op, hi, lo, cl)
        session_records.append({"date": d_str, **t_stats})

    if not session_records:
        return {"ok": False, "error": f"Nenhuma sessão M1 válida para {asset}"}

    df_sess = pd.DataFrame(session_records)
    # Estritamente causal: média dos 20 pregões anteriores (shift 1)
    df_sess["prior_range_20d"] = df_sess["day_range_pts"].shift(1).rolling(20, min_periods=5).mean()
    default_range = float(df_sess["day_range_pts"].iloc[:5].mean())

    touch_tol = 25.0 if asset == "WIN" else 2.0
    approach_buf = 100.0 if asset == "WIN" else 8.0

    major_decided_touches: List[dict] = []
    w1_decided_touches: List[dict] = []
    daily_strip: List[dict] = []

    for idx_row, srow in df_sess.iterrows():
        d_str = str(srow["date"])
        mod, _, hi, lo, cl = m1_cache[d_str]
        prior_r = float(srow["prior_range_20d"]) if pd.notna(srow["prior_range_20d"]) else default_range
        if asset == "WIN":
            thr = max(200.0, _round_to_tick(0.12 * prior_r, 5.0))
        else:
            thr = max(10.0, _round_to_tick(0.15 * prior_r, 0.5))

        scan_idx = np.where((mod >= 545) & (mod <= 1020))[0]
        all_h = 0
        all_b = 0
        all_t = 0

        if len(scan_idx) >= 10:
            for lvl, width in walls_by_day.get(d_str, []):
                side = 0
                ti = -1
                for i in scan_idx:
                    c_val = cl[i]
                    if side == 0:
                        if c_val >= lvl + approach_buf:
                            side = 1
                        elif c_val <= lvl - approach_buf:
                            side = -1
                        continue
                    if (side == 1 and lo[i] <= lvl + touch_tol) or (side == -1 and hi[i] >= lvl - touch_tol):
                        ti = int(i)
                        break
                if ti < 0:
                    continue

                outcome, rev60 = _evaluate_first_touch_outcome(hi, lo, cl, lvl, side, ti, thr)
                all_t += 1
                if outcome == "HOLD":
                    all_h += 1
                elif outcome == "BREAK":
                    all_b += 1

                if outcome in ("HOLD", "BREAK"):
                    touch_rec = {
                        "date": d_str,
                        "width": width,
                        "price": lvl,
                        "outcome": outcome,
                        "rev60": rev60,
                        "thr": thr,
                    }
                    if width >= 2:
                        major_decided_touches.append(touch_rec)
                    else:
                        w1_decided_touches.append(touch_rec)

        parts = d_str.split("-")
        daily_strip.append({
            "date": d_str,
            "label": f"{parts[2]}/{parts[1]}",
            "range_pts": float(srow["day_range_pts"]),
            "range_pct": float(srow["day_range_pct"]),
            "is_strong_trend": bool(srow["is_strong_trend"]),
            "hold_cnt": all_h,
            "break_cnt": all_b,
            "touched_cnt": all_t,
        })

    # Parâmetros atuais para o próximo pregão (últimos 20 pregões fechados)
    tail20_sess = df_sess.tail(20)
    range_20d_pts = float(tail20_sess["day_range_pts"].mean())
    range_20d_pct = float(tail20_sess["day_range_pct"].mean())
    strong_20d_cnt = int(tail20_sess["is_strong_trend"].sum())
    adaptive = _adaptive_params_for_asset(asset, range_20d_pts, range_20d_pct, strong_20d_cnt)

    def _summarize_last20(touches_list: List[dict]) -> dict:
        sub_t = touches_list[-20:]
        tn = len(sub_t)
        th = sum(1 for t in sub_t if t["outcome"] == "HOLD")
        tb = sum(1 for t in sub_t if t["outcome"] == "BREAK")
        tpct = round((th / tn * 100.0), 1) if tn else 0.0
        trev = round(float(np.mean([t["rev60"] for t in sub_t])), 1) if tn else 0.0
        return {
            "total": tn,
            "hold_cnt": th,
            "break_cnt": tb,
            "hold_pct": tpct,
            "mean_rev60": trev,
            "from_date": sub_t[0]["date"] if tn else "",
            "to_date": sub_t[-1]["date"] if tn else "",
        }

    last_strip = daily_strip[-1]
    last20_maj = _summarize_last20(major_decided_touches)
    last20_w1 = _summarize_last20(w1_decided_touches)
    w1_fallback_active = bool(last20_w1["total"] >= 10 and last20_w1["hold_pct"] >= 55.0)

    base_n = len(major_decided_touches)
    base_h = sum(1 for t in major_decided_touches if t["outcome"] == "HOLD")
    base_pct = round((base_h / base_n * 100.0), 1) if base_n else 0.0

    curr_gex = _load_current_walls_gex(asset)
    gex_by_date = _build_recent_walls_gex_by_date(asset, df_walls, max_dates=25)

    return {
        "ok": True,
        "last_session": {
            "date": last_strip["date"],
            "label": last_strip["label"],
            "day_range_pts": last_strip["range_pts"],
            "day_range_pct": last_strip["range_pct"],
            "is_strong_trend": last_strip["is_strong_trend"],
            "hold_cnt": last_strip["hold_cnt"],
            "break_cnt": last_strip["break_cnt"],
            "touched_cnt": last_strip["touched_cnt"],
        },
        "range_20d_pts": round(range_20d_pts, 1),
        "range_20d_pct": round(range_20d_pct, 2),
        "strong_trend_20d_cnt": strong_20d_cnt,
        **adaptive,
        "last20_touches": last20_maj,
        "last20_touches_w1": last20_w1,
        "w1_fallback_active": w1_fallback_active,
        "current_walls_gex": curr_gex,
        "walls_gex_by_date": gex_by_date,
        "window_baseline": {
            "sessions": len(df_sess),
            "total": base_n,
            "hold_cnt": base_h,
            "hold_pct": base_pct,
        },
        "daily_strip_20d": daily_strip[-20:],
    }


def _load_current_walls_gex(asset: str) -> List[dict]:
    """Lê o peso real (|GEX|) de cada Wall do cache diário mais recente (08:30 BRT)."""
    fname = "win_walls_cache.json" if asset == "WIN" else "usd_brl_walls_cache.json"
    fpath = os.path.join(GEX_DATA_DIR, fname)
    if not os.path.exists(fpath):
        return []
    try:
        with open(fpath, "r", encoding="utf-8") as f:
            data = json.load(f)
        out = []
        for w in data.get("walls", []):
            if str(w.get("type", "")) != "Wall":
                continue
            g = float(w.get("gex", 0.0) or 0.0)
            out.append({
                "price": round(float(w["price"]), 2),
                "width": int(w.get("width", 1)),
                "gex": round(g, 1),
                "abs_gex": round(abs(g), 1),
            })
        return out
    except Exception:
        return []


def _infer_win_factor_from_walls(wall_prices: List[float], d_str: str) -> float:
    """Infere o fator IBOV->WIN embutido nas próprias Walls da sessão."""
    s_date = dt_date.fromisoformat(d_str)
    _, _, win_exp_dt = get_b3_expected_win_contract(s_date)
    win_days = max(1, count_b3_business_days(d_str, win_exp_dt))
    theo_f = 1.14 ** (win_days / 252.0)
    wp = sorted({float(p) for p in wall_prices if p > 0})
    if len(wp) < 2:
        return theo_f
    wp_arr = np.array(wp, dtype=np.float64)
    cands = [theo_f]
    for i in range(len(wp_arr) - 1):
        diff = wp_arr[i + 1] - wp_arr[i]
        for k in (1, 2, 3, 4):
            fc = diff / (k * 1000.0)
            if 0.99 <= fc <= 1.06:
                cands.append(float(fc))
    best_f = theo_f
    best_err = float("inf")
    for fc in cands:
        st = np.round((wp_arr / fc) / 1000.0) * 1000.0
        err = float(np.mean(np.abs(wp_arr - st * fc)))
        if err < best_err:
            best_err = err
            best_f = fc
    st_b = np.round((wp_arr / best_f) / 1000.0) * 1000.0
    valid = st_b > 0
    if np.any(valid):
        ref = float(np.median(wp_arr[valid] / st_b[valid]))
        if 0.99 <= ref <= 1.06:
            return ref
    return best_f


def _build_recent_walls_gex_by_date(asset: str, df_walls: pd.DataFrame, max_dates: int = 25) -> Dict[str, List[List[float]]]:
    """Constrói mapa {session_date: [[price, abs_gex], ...]} para os pregões recentes."""
    df_w = df_walls[df_walls["type"] == "Wall"]
    recent_dates = sorted(str(d) for d in df_w["session_date"].unique())[-max_dates:]
    out: Dict[str, List[List[float]]] = {}

    if asset == "WDO":
        if "gex" in df_w.columns:
            for d_str in recent_dates:
                sub = df_w[df_w["session_date"] == d_str]
                items = [[round(float(r["price"]), 2), round(abs(float(r["gex"] or 0.0)), 1)] for _, r in sub.iterrows()]
                if items:
                    out[d_str] = items
        return out

    # WIN: calcula |GEX| real por strike nos últimos pregões usando Posições em Aberto D_oi < D
    cands = glob.glob(os.path.join(GEX_DATA_DIR, "Posi*em aberto*.csv"))
    cands += glob.glob(os.path.join(GEX_DATA_DIR, "posi*em aberto*.csv"))
    oi_by_date: Dict[str, str] = {}
    for p in set(cands):
        m = re.search(r"(\d{2})-(\d{2})-(\d{4})", os.path.basename(p))
        if not m or os.path.getsize(p) < 500_000:
            continue
        iso = f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
        if iso not in oi_by_date or os.path.getsize(p) > os.path.getsize(oi_by_date[iso]):
            oi_by_date[iso] = p
    oi_dates = sorted(oi_by_date.keys())
    parsed_oi: Dict[str, pd.DataFrame] = {}

    for d_str in recent_dates:
        sub = df_w[df_w["session_date"] == d_str]
        prices = [float(p) for p in sub["price"].tolist()]
        if not prices:
            continue
        prior_oi = [od for od in oi_dates if od < d_str]
        if not prior_oi:
            continue
        d_oi = prior_oi[-1]
        if d_oi not in parsed_oi:
            dt_oi = dt_date.fromisoformat(d_oi)
            rows = []
            with open(oi_by_date[d_oi], "r", encoding="latin1", errors="ignore") as f:
                for ln in f:
                    if not ln.startswith("IBOV"):
                        continue
                    cols = ln.rstrip("\r\n").split(";")
                    if len(cols) < 12 or ("EQUITY CALL" not in cols[4] and "EQUITY PUT" not in cols[4]):
                        continue
                    m = re.match(r"^IBOV([A-X])(\d+)$", cols[0].strip())
                    if not m:
                        continue
                    mc, sc = m.groups()
                    st = int(sc) * 1000
                    if len(sc) == 2 and st < 30000:
                        st *= 10
                    if st < 100000:
                        continue
                    oi_val = parse_b3_oi(cols[11])
                    if oi_val <= 0:
                        continue
                    mn, ot = _IBOV_MONTH_CODES[mc]
                    yr = dt_oi.year + (1 if mn < dt_oi.month else 0)
                    exp_s = _get_ibov_expiration(yr, mn).strftime("%Y-%m-%d")
                    rows.append((ot, float(st), exp_s, int(oi_val)))
            parsed_oi[d_oi] = pd.DataFrame(rows, columns=["type", "strike", "expiry", "oi"])

        df_ib = parsed_oi[d_oi]
        df_val = df_ib[df_ib["expiry"] > d_oi]
        if df_val.empty:
            continue
        front_exp = None
        for exp in sorted(df_val["expiry"].unique()):
            ex_sub = df_val[df_val["expiry"] == exp]
            if len(ex_sub) >= 5 and ex_sub["strike"].nunique() >= 3:
                front_exp = exp
                break
        if front_exp is None:
            front_exp = df_val.groupby("expiry").size().idxmax()
        df_f = df_val[df_val["expiry"] == front_exp]

        factor = _infer_win_factor_from_walls(prices, d_str)
        spot_est = float(np.median(prices))
        T_val = max(1.0 / 252.0, count_b3_business_days(d_str, front_exp[:10]) / 252.0)
        iv = 0.20
        sqT = math.sqrt(T_val)

        K = df_f["strike"].to_numpy(dtype=np.float64) * factor
        oi_arr = df_f["oi"].to_numpy(dtype=np.float64)
        sign = np.where(df_f["type"].to_numpy() == "CALL", 1.0, -1.0)
        d1 = (np.log(spot_est / K) + 0.5 * (iv ** 2) * T_val) / (iv * sqT)
        gamma = np.exp(-0.5 * (d1 ** 2)) / (math.sqrt(2.0 * math.pi) * spot_est * iv * sqT)
        contrib = sign * oi_arr * gamma * (spot_est ** 2) * 0.01
        sr = np.round(df_f["strike"].to_numpy(dtype=np.float64) / 1000.0) * 1000.0

        gex_map: Dict[float, float] = {}
        for sk, gv in zip(sr, contrib):
            gex_map[float(sk)] = gex_map.get(float(sk), 0.0) + float(gv)

        items = []
        for px in prices:
            est_k = round((px / factor) / 1000.0) * 1000.0
            items.append([round(px, 2), round(abs(gex_map.get(est_k, 0.0)), 1)])
        out[d_str] = items

    return out


def _export_win_adaptive_csvs(win_audit_res: dict) -> None:
    """Gera magicwalls_adaptive_win_daily.csv e _history.csv estritamente causais para 2026+."""
    if not isinstance(win_audit_res, dict) or not win_audit_res.get("ok"):
        return

    from gex.engine.mt5_exporter import export_adaptive_win_to_mt5_common

    walls_csv = os.path.join(MT5_FILES_DIR, "magicwalls_gex_win_history.csv")
    walls_by_day: Dict[str, List[Tuple[float, int]]] = {}
    if os.path.exists(walls_csv):
        df_walls = pd.read_csv(walls_csv, sep=";")
        for d_str, grp in df_walls[df_walls["type"] == "Wall"].groupby("session_date"):
            walls_by_day[str(d_str)] = [(float(r["price"]), int(r["width"])) for _, r in grp.iterrows()]

    min_idx = _load_profit_min_index("WIN")
    m1_days_2026 = sorted(d for d in min_idx.keys() if d >= "2026-01-01" and min_idx[d].get("m1") is not None)
    all_target_days = sorted(set(m1_days_2026) | {d for d in walls_by_day.keys() if d >= "2026-01-01"})

    prior_ranges: List[float] = []
    prior_pcts: List[float] = []
    prior_strong: List[bool] = []
    prior_w23_outcomes: List[str] = []
    prior_w1_outcomes: List[str] = []
    history_rows: List[dict] = []

    for d_str in all_target_days:
        parsed = None
        if d_str in min_idx and min_idx[d_str].get("m1") is not None:
            parsed = _extract_m1_arrays(min_idx[d_str]["m1"], d_str)

        if len(prior_ranges) >= 5:
            r20_pts = float(np.mean(prior_ranges[-20:]))
            r20_pct = float(np.mean(prior_pcts[-20:]))
            strong_cnt = int(sum(prior_strong[-20:]))
        else:
            r20_pts, r20_pct, strong_cnt = 2600.0, 1.60, 4

        adaptive = _adaptive_params_for_asset("WIN", r20_pts, r20_pct, strong_cnt)
        adapt_thr = float(adaptive["adaptive_audit_thr_pts"])
        ext_shift = _round_to_tick(0.5 * float(adaptive["extension_beyond_pts"]), 5.0)
        w23_tail = prior_w23_outcomes[-20:]
        w1_tail = prior_w1_outcomes[-20:]
        w23_pct = (sum(1 for x in w23_tail if x == "HOLD") / len(w23_tail) * 100.0) if w23_tail else 60.0
        w1_pct = (sum(1 for x in w1_tail if x == "HOLD") / len(w1_tail) * 100.0) if w1_tail else 60.0

        history_rows.append({
            "session_date": d_str,
            "range_20d_pts": round(r20_pts, 1),
            "adapt_thr_pts": round(adapt_thr, 1),
            "half_width_pts": float(adaptive["adaptive_half_width_pts"]),
            "high_vol_mode": bool(adaptive["high_vol_mode"]),
            "ext_shift_pts": round(ext_shift, 1),
            "w23_20t_pct": round(w23_pct, 1),
            "w1_20t_pct": round(w1_pct, 1),
        })

        # Atualização estritamente APÓS o fechamento de d_str
        if parsed is None:
            continue
        mod, op, hi, lo, cl = parsed
        t_stats = _compute_session_trend_stats("WIN", op, hi, lo, cl)
        prior_ranges.append(float(t_stats["day_range_pts"]))
        prior_pcts.append(float(t_stats["day_range_pct"]))
        prior_strong.append(bool(t_stats["is_strong_trend"]))

        scan_idx = np.where((mod >= 545) & (mod <= 1020))[0]
        if len(scan_idx) >= 10 and d_str in walls_by_day:
            for lvl, width in walls_by_day[d_str]:
                side, ti = 0, -1
                for i in scan_idx:
                    c_val = cl[i]
                    if side == 0:
                        if c_val >= lvl + 100.0:
                            side = 1
                        elif c_val <= lvl - 100.0:
                            side = -1
                        continue
                    if (side == 1 and lo[i] <= lvl + 25.0) or (side == -1 and hi[i] >= lvl - 25.0):
                        ti = int(i)
                        break
                if ti >= 0:
                    out, _ = _evaluate_first_touch_outcome(hi, lo, cl, lvl, side, ti, adapt_thr)
                    if out in ("HOLD", "BREAK"):
                        if width >= 2:
                            prior_w23_outcomes.append(out)
                        else:
                            prior_w1_outcomes.append(out)

    today_str = datetime.now().strftime("%Y-%m-%d")
    daily_ext_shift = _round_to_tick(0.5 * float(win_audit_res.get("extension_beyond_pts", 300.0)), 5.0)
    daily_row = {
        "session_date": today_str,
        "range_20d_pts": float(win_audit_res["range_20d_pts"]),
        "adapt_thr_pts": float(win_audit_res["adaptive_audit_thr_pts"]),
        "half_width_pts": float(win_audit_res["adaptive_half_width_pts"]),
        "high_vol_mode": bool(win_audit_res["high_vol_mode"]),
        "ext_shift_pts": round(daily_ext_shift, 1),
        "w23_20t_pct": float(win_audit_res["last20_touches"]["hold_pct"]),
        "w1_20t_pct": float(win_audit_res["last20_touches_w1"]["hold_pct"]),
    }

    hist_map = {r["session_date"]: r for r in history_rows}
    if today_str not in hist_map:
        hist_map[today_str] = daily_row

    export_adaptive_win_to_mt5_common(daily_row, list(hist_map.values()))


def compute_eod_walls_audit(save_cache: bool = True) -> dict:
    """Executa auditoria EOD causal dos últimos ~100 pregões para WIN e WDO."""
    t0 = time.time()
    payload = {
        "ok": True,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "assets": {
            "WIN": _audit_single_asset("WIN"),
            "WDO": _audit_single_asset("WDO"),
        },
        "elapsed_sec": 0.0,
    }
    payload["elapsed_sec"] = round(time.time() - t0, 2)

    if save_cache:
        os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
        tmp_path = CACHE_PATH + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
        os.replace(tmp_path, CACHE_PATH)

    try:
        _export_win_adaptive_csvs(payload["assets"].get("WIN", {}))
    except Exception as exc:
        print(f"      [EOD Walls Audit] Aviso ao exportar CSV adaptativo WIN: {exc}")

    return payload


def get_eod_walls_audit(max_age_hours: float = 12.0) -> dict:
    """Lê cache em disco se válido/recente; caso contrário recalcula."""
    try:
        if os.path.exists(CACHE_PATH):
            age_h = (time.time() - os.path.getmtime(CACHE_PATH)) / 3600.0
            if age_h <= max_age_hours:
                with open(CACHE_PATH, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict) and data.get("ok"):
                    return data
        return compute_eod_walls_audit(save_cache=True)
    except Exception as e:
        return {"ok": False, "error": str(e), "assets": {}}


if __name__ == "__main__":
    res = compute_eod_walls_audit(save_cache=True)
    print(f"EOD Walls Audit gerado em {res.get('elapsed_sec')}s -> {CACHE_PATH}")
    for sym in ("WIN", "WDO"):
        a = res["assets"].get(sym, {})
        if not a.get("ok"):
            print(f"  {sym}: ERRO - {a.get('error')}")
            continue
        t20 = a["last20_touches"]
        w1_20 = a["last20_touches_w1"]
        ls = a["last_session"]
        print(
            f"  {sym}: 20t W2/W3 = {t20['hold_pct']}% ({t20['hold_cnt']}/{t20['total']}, rev60={t20['mean_rev60']:+.1f}) | "
            f"W1 20t = {w1_20['hold_pct']}% ({w1_20['hold_cnt']}/{w1_20['total']}) W1Fallback={a['w1_fallback_active']} | "
            f"Range20d={a['range_20d_pts']:.1f} ({a['range_20d_pct']:.2f}%) | "
            f"Box=±{a['adaptive_half_width_pts']} | HighVol={a['high_vol_mode']} | "
            f"Último ({ls['label']}): {ls['hold_cnt']}H/{ls['break_cnt']}B"
        )
