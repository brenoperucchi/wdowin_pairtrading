# -*- coding: utf-8 -*-
"""
Offline 2026 Validation Study (Zero Look-Ahead) for 3 blocks inspired by darthreign/gex-dashboard:
  Block 1: Honest EOD Touched-Only Wall Audit + Clean Trend Day Classifier (M1)
  Block 2: B3 Risk Traffic Light (Causal Rolling GEX Percentile + DEX) vs Binary Flip
  Block 3: Fresh Wall vs Unwinding Wall (Delta OI on same front-month expiry)

Read-only over existing data files; writes results only inside research/gex_dashboard_validation/.
"""
from __future__ import annotations

import datetime
import glob
import json
import math
import os
import re
import sys
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.profit_wall_players_engine import _load_profit_min_index
from gex.engine.b3_dol_parser import _get_dol_expiration, parse_b3_oi
from gex.engine.b3_history_calculator import (
    _wdo_symbol_for_expiry,
    get_selic_for_date,
)
from gex.engine.b3_parser import _get_ibov_expiration
from gex.engine.mt5_prices import (
    get_b3_expected_wdo_contract,
    get_b3_expected_win_contract,
)

OUT_DIR = os.path.dirname(os.path.abspath(__file__))
GEX_DATA_DIR = os.path.join(PROJECT_ROOT, "gex", "data")
MT5_FILES_DIR = os.path.join(PROJECT_ROOT, "mt5", "Files")

IBOV_MONTH_CODES = {
    "A": (1, "CALL"), "B": (2, "CALL"), "C": (3, "CALL"), "D": (4, "CALL"),
    "E": (5, "CALL"), "F": (6, "CALL"), "G": (7, "CALL"), "H": (8, "CALL"),
    "I": (9, "CALL"), "J": (10, "CALL"), "K": (11, "CALL"), "L": (12, "CALL"),
    "M": (1, "PUT"), "N": (2, "PUT"), "O": (3, "PUT"), "P": (4, "PUT"),
    "Q": (5, "PUT"), "R": (6, "PUT"), "S": (7, "PUT"), "T": (8, "PUT"),
    "U": (9, "PUT"), "V": (10, "PUT"), "W": (11, "PUT"), "X": (12, "PUT"),
}

DOL_FUTURE_MONTHS = {
    "F": 1, "G": 2, "H": 3, "J": 4, "K": 5, "M": 6,
    "N": 7, "Q": 8, "U": 9, "V": 10, "X": 11, "Z": 12,
}


# ---------------------------------------------------------------------------
# Statistical Helpers (pure numpy/math fallback if scipy unavailable)
# ---------------------------------------------------------------------------
def _norm_cdf_vec(x: np.ndarray) -> np.ndarray:
    from math import erf, sqrt
    # vectorized erf via scipy if available, else numpy listcomp
    try:
        from scipy.special import ndtr
        return ndtr(x)
    except Exception:
        inv_s2 = 1.0 / math.sqrt(2.0)
        return np.array([0.5 * (1.0 + math.erf(v * inv_s2)) for v in x], dtype=np.float64)


def two_prop_pvalue(k1: int, n1: int, k2: int, n2: int) -> Optional[float]:
    if n1 < 5 or n2 < 5:
        return None
    try:
        from scipy.stats import fisher_exact
        _, p = fisher_exact([[k1, n1 - k1], [k2, n2 - k2]])
        return float(p)
    except Exception:
        p_pool = (k1 + k2) / (n1 + n2)
        denom = math.sqrt(max(1e-12, p_pool * (1.0 - p_pool) * (1.0 / n1 + 1.0 / n2)))
        z = ((k1 / n1) - (k2 / n2)) / denom
        return float(math.erfc(abs(z) / math.sqrt(2.0)))


def two_sample_pvalue(a: np.ndarray, b: np.ndarray) -> Tuple[Optional[float], Optional[float]]:
    if len(a) < 5 or len(b) < 5:
        return None, None
    try:
        from scipy.stats import mannwhitneyu, ttest_ind
        _, p_t = ttest_ind(a, b, equal_var=False)
        _, p_u = mannwhitneyu(a, b, alternative="two-sided")
        return float(p_t), float(p_u)
    except Exception:
        return None, None


# ---------------------------------------------------------------------------
# Fast Data Loaders (Read-Only)
# ---------------------------------------------------------------------------
def discover_b3_oi_files() -> Dict[str, str]:
    """Return {YYYY-MM-DD: filepath} deduplicated by date, keeping largest CSV."""
    cands = glob.glob(os.path.join(GEX_DATA_DIR, "Posi*em aberto*.csv"))
    cands += glob.glob(os.path.join(GEX_DATA_DIR, "posi*em aberto*.csv"))
    by_date: Dict[str, Tuple[int, str]] = {}
    for p in set(cands):
        m = re.search(r"(\d{2})-(\d{2})-(\d{4})", os.path.basename(p))
        if not m:
            continue
        d_s, m_s, y_s = m.groups()
        iso = f"{y_s}-{m_s}-{d_s}"
        sz = os.path.getsize(p)
        if sz < 500_000:
            continue
        if iso not in by_date or sz > by_date[iso][0]:
            by_date[iso] = (sz, p)
    return {k: v[1] for k, v in sorted(by_date.items())}


def parse_b3_csv_fast_lines(file_path: str, ref_date: datetime.date) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """Ultra-fast line scanner reading only IBOV and DOL option lines."""
    ref_year = ref_date.year
    ref_month = ref_date.month
    ibov_rows = []
    dol_rows = []

    with open(file_path, "r", encoding="latin1", errors="ignore") as f:
        for line in f:
            if line.startswith("IBOV"):
                cols = line.rstrip("\r\n").split(";")
                if len(cols) < 12:
                    continue
                seg = cols[4].strip()
                if "EQUITY CALL" not in seg and "EQUITY PUT" not in seg:
                    continue
                t = cols[0].strip()
                m = re.match(r"^IBOV([A-X])(\d+)$", t)
                if not m:
                    continue
                m_code, s_code = m.groups()
                strike = int(s_code) * 1000
                if len(s_code) == 2 and strike < 30000:
                    strike *= 10
                if strike < 100000:
                    continue
                oi = parse_b3_oi(cols[11])
                if oi <= 0:
                    continue
                m_num, o_type = IBOV_MONTH_CODES[m_code]
                yr = ref_year + (1 if m_num < ref_month else 0)
                exp_dt = _get_ibov_expiration(yr, m_num).strftime("%Y-%m-%d")
                ibov_rows.append((t, o_type, float(strike), exp_dt, int(oi)))
            elif line.startswith("DOL"):
                cols = line.rstrip("\r\n").split(";")
                if len(cols) < 6:
                    continue
                t = cols[0].strip()
                m = re.match(r"^DOL([A-Z])(\d{2})([CP])(\d{6})$", t)
                if not m:
                    continue
                m_code, y_code, t_char, s_code = m.groups()
                try:
                    strike = float(s_code)
                    if strike > 20000:
                        strike /= 100.0
                except ValueError:
                    continue
                oi_11 = parse_b3_oi(cols[11]) if len(cols) > 11 else 0
                oi_5 = parse_b3_oi(cols[5]) if len(cols) > 5 else 0
                oi = max(oi_11, oi_5)
                if oi <= 0:
                    continue
                o_type = "CALL" if t_char == "C" else "PUT"
                m_num = DOL_FUTURE_MONTHS.get(m_code, 1)
                yr = int("20" + y_code)
                exp_dt = _get_dol_expiration(yr, m_num).strftime("%Y-%m-%d")
                dol_rows.append((t, o_type, float(strike), exp_dt, int(oi)))

    df_ibov = pd.DataFrame(ibov_rows, columns=["ticker", "type", "strike", "expiry", "oi"])
    df_dol = pd.DataFrame(dol_rows, columns=["ticker", "type", "strike", "expiry", "oi"])
    return df_ibov, df_dol


def load_walls_history(asset: str) -> Dict[str, List[dict]]:
    fname = "magicwalls_gex_win_history.csv" if asset == "WIN" else "magicwalls_gex_wdo_history.csv"
    df = pd.read_csv(os.path.join(MT5_FILES_DIR, fname), sep=";")
    out: Dict[str, List[dict]] = {}
    for d, grp in df.groupby("session_date"):
        items = []
        for _, r in grp.iterrows():
            items.append({
                "type": str(r["type"]).strip(),
                "price": float(r["price"]),
                "width": int(r["width"]),
                "gex": float(r["gex"]) if "gex" in grp.columns and pd.notna(r["gex"]) else 0.0,
            })
        out[str(d)] = items
    return out


def extract_m1_session(arr: np.ndarray, iso_date: str) -> Optional[dict]:
    """Convert Profit .min M1 array to regular 09:00-17:30 arrays."""
    ts_raw = np.round((arr["dt"] - 25569.0) * 86400.0).astype(np.int64)
    ts_min = ((ts_raw + 30) // 60) * 60
    day_epoch = int(datetime.datetime.strptime(iso_date, "%Y-%m-%d").replace(tzinfo=datetime.timezone.utc).timestamp())
    mod = (ts_min - day_epoch) // 60
    mask = (mod >= 540) & (mod <= 1050)
    if np.sum(mask) < 60:
        return None
    sub = arr[mask]
    m_sub = mod[mask]
    # ensure ascending time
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


# ---------------------------------------------------------------------------
# Block 1: Touched-Only Wall Evaluation + Clean Trend Day Classifier
# ---------------------------------------------------------------------------
def evaluate_session_walls(
    asset: str,
    iso_date: str,
    m1: dict,
    walls: List[dict],
    opening_regime: str,
) -> List[dict]:
    if asset == "WIN":
        touch_tol, approach_buf = 25.0, 100.0
        hold_tgt, break_thr = 250.0, 150.0
        sym_tgt = 200.0
    else:
        touch_tol, approach_buf = 2.0, 8.0
        hold_tgt, break_thr = 15.0, 10.0
        sym_tgt = 12.0

    mod = m1["mod"]
    high = m1["high"]
    low = m1["low"]
    close = m1["close"]

    # Scan touches from 09:05 (545) to 17:00 (1020)
    scan_idx = np.where((mod >= 545) & (mod <= 1020))[0]
    if len(scan_idx) < 10:
        return []

    rows = []
    for w in walls:
        wtype = w["type"]
        width = int(w["width"])
        lvl = float(w["price"])
        if wtype == "Wall":
            label = f"Wall_W{width}"
        else:
            label = wtype  # MidWall, MaxGamma, MinGamma, GammaFlip

        side = 0
        touch_i = -1
        for i in scan_idx:
            c = close[i]
            if side == 0:
                if c >= lvl + approach_buf:
                    side = 1
                elif c <= lvl - approach_buf:
                    side = -1
                continue
            if side == 1 and low[i] <= lvl + touch_tol:
                touch_i = int(i)
                break
            elif side == -1 and high[i] >= lvl - touch_tol:
                touch_i = int(i)
                break

        touched = touch_i >= 0
        outcome = "NOT_TOUCHED"
        outcome_sym = "NOT_TOUCHED"
        rev_30 = np.nan
        rev_60 = np.nan
        touch_mod = -1

        if touched:
            touch_mod = int(mod[touch_i])
            end_i = min(len(close), touch_i + 61)
            fwd_h = high[touch_i:end_i]
            fwd_l = low[touch_i:end_i]

            if side == 1:
                hit_hold = fwd_h >= (lvl + hold_tgt)
                hit_break = fwd_l <= (lvl - break_thr)
                hit_sym_h = fwd_h >= (lvl + sym_tgt)
                hit_sym_b = fwd_l <= (lvl - sym_tgt)
            else:
                hit_hold = fwd_l <= (lvl - hold_tgt)
                hit_break = fwd_h >= (lvl + break_thr)
                hit_sym_h = fwd_l <= (lvl - sym_tgt)
                hit_sym_b = fwd_h >= (lvl + sym_tgt)

            def _resolve(hh: np.ndarray, hb: np.ndarray) -> str:
                ih = int(np.argmax(hh)) if np.any(hh) else 999999
                ib = int(np.argmax(hb)) if np.any(hb) else 999999
                if ih == 999999 and ib == 999999:
                    return "TIMEOUT"
                if ih == ib:
                    return "AMBIGUOUS"
                return "HOLD" if ih < ib else "BREAK"

            outcome = _resolve(hit_hold, hit_break)
            outcome_sym = _resolve(hit_sym_h, hit_sym_b)

            idx30 = min(len(close) - 1, touch_i + 30)
            idx60 = min(len(close) - 1, touch_i + 60)
            rev_30 = float(side * (close[idx30] - lvl))
            rev_60 = float(side * (close[idx60] - lvl))

        rows.append({
            "date": iso_date,
            "asset": asset,
            "level_label": label,
            "type": wtype,
            "width": width,
            "price": lvl,
            "opening_regime": opening_regime,
            "touched": touched,
            "approach_side": side if touched else 0,
            "touch_mod": touch_mod,
            "outcome": outcome,
            "outcome_sym": outcome_sym,
            "rev_30": rev_30,
            "rev_60": rev_60,
        })
    return rows


def compute_clean_trend_day(asset: str, m1: dict) -> dict:
    """
    Find largest Clean UP Leg and Clean DOWN Leg where max internal counter-swing
    is <= 30% of the total leg span (vectorized O(N^2) with N ~ 510 bars).
    """
    op = m1["open"]
    hi = m1["high"]
    lo = m1["low"]
    cl = m1["close"]
    mod = m1["mod"]
    n = len(cl)

    open_0900 = float(op[0])
    close_eod = float(cl[-1])
    day_high = float(np.max(hi))
    day_low = float(np.min(lo))
    day_range = day_high - day_low
    dir_eff = abs(close_eod - open_0900) / max(day_range, 1e-9)

    # Precompute running max/min over intervals [i..j]
    # For leg UP (i -> j, i < j): span = hi[j] - lo[i]
    # Internal drawdown inside [i..j]: max_{i <= a <= b <= j} (hi[a] - lo[b])
    # Exact O(N^2) DP: dd_ij[i, j] = max(dd_ij[i, j-1], run_max_hi[i, j] - lo[j])
    best_up = 0.0
    best_up_i = 0
    best_down = 0.0
    best_down_i = 0

    for i in range(n - 1):
        # UP leg starting at low[i]
        run_hi = hi[i:]
        cum_max_hi = np.maximum.accumulate(run_hi)
        pullbacks = cum_max_hi - lo[i:]
        max_pb = np.maximum.accumulate(pullbacks)
        spans_up = hi[i:] - lo[i]
        valid_up = (spans_up > 0) & (max_pb <= 0.30 * spans_up)
        valid_up[0] = False
        if np.any(valid_up):
            cand = float(np.max(spans_up[valid_up]))
            if cand > best_up:
                best_up = cand
                best_up_i = i

        # DOWN leg starting at high[i]
        run_lo = lo[i:]
        cum_min_lo = np.minimum.accumulate(run_lo)
        runups = hi[i:] - cum_min_lo
        max_ru = np.maximum.accumulate(runups)
        spans_dn = hi[i] - lo[i:]
        valid_dn = (spans_dn > 0) & (max_ru <= 0.30 * spans_dn)
        valid_dn[0] = False
        if np.any(valid_dn):
            cand = float(np.max(spans_dn[valid_dn]))
            if cand > best_down:
                best_down = cand
                best_down_i = i

    if best_up >= best_down:
        best_leg = best_up
        leg_dir = "UP"
        start_mod = int(mod[best_up_i])
    else:
        best_leg = best_down
        leg_dir = "DOWN"
        start_mod = int(mod[best_down_i])

    best_leg_pct = (best_leg / open_0900) * 100.0 if open_0900 > 0 else 0.0
    if asset == "WIN":
        is_clean_pct = best_leg_pct >= 1.00
        is_clean_pts = best_leg >= 1500.0
        is_strong_trend = (best_leg_pct >= 1.50) and (dir_eff >= 0.45)
    else:
        is_clean_pct = best_leg_pct >= 0.85
        is_clean_pts = best_leg >= 45.0
        is_strong_trend = (best_leg_pct >= 1.10) and (dir_eff >= 0.45)

    return {
        "open_0900": open_0900,
        "close_eod": close_eod,
        "day_range": day_range,
        "day_range_pct": (day_range / open_0900) * 100.0,
        "dir_efficiency": dir_eff,
        "best_clean_leg": best_leg,
        "best_clean_leg_pct": best_leg_pct,
        "clean_leg_dir": leg_dir,
        "clean_leg_early": start_mod <= 690,  # started <= 11:30
        "is_clean_trend": bool(is_clean_pct),
        "is_clean_trend_pts": bool(is_clean_pts),
        "is_strong_trend": bool(is_strong_trend),
    }


# ---------------------------------------------------------------------------
# Block 2 & Block 3 Helpers: Front-Month GEX/DEX & Delta OI per Strike
# ---------------------------------------------------------------------------
def select_ibov_front_month(df_ibov: pd.DataFrame, oi_date_str: str) -> Tuple[Optional[str], pd.DataFrame]:
    if df_ibov.empty:
        return None, df_ibov
    df_valid = df_ibov[df_ibov["expiry"] > oi_date_str]
    if df_valid.empty:
        df_valid = df_ibov[df_ibov["expiry"] >= oi_date_str]
    if df_valid.empty:
        return None, pd.DataFrame()
    all_exps = sorted(df_valid["expiry"].unique())
    front = None
    for exp in all_exps:
        sub = df_valid[df_valid["expiry"] == exp]
        if len(sub) >= 5 and sub["strike"].nunique() >= 3:
            front = exp
            break
    if front is None:
        front = df_valid.groupby("expiry").size().idxmax()
    return front, df_valid[df_valid["expiry"] == front].copy()


def select_dol_front_month(df_dol: pd.DataFrame, oi_date_str: str, session_date: datetime.date) -> Tuple[List[str], pd.DataFrame, Dict[str, float]]:
    if df_dol.empty:
        return [], pd.DataFrame(), {}
    df_valid = df_dol[df_dol["expiry"] > oi_date_str]
    if df_valid.empty:
        df_valid = df_dol[df_dol["expiry"] >= oi_date_str]
    if df_valid.empty:
        return [], pd.DataFrame(), {}
    active_contract, _ = get_b3_expected_wdo_contract(session_date)
    all_exps = sorted(df_valid["expiry"].unique())
    front = all_exps[0]
    front_sym = _wdo_symbol_for_expiry(front)
    selected = [front]
    if front_sym != active_contract and len(all_exps) > 1:
        for cand in all_exps[1:]:
            if _wdo_symbol_for_expiry(cand) == active_contract:
                selected.append(cand)
                break
    r = get_selic_for_date(session_date.isoformat())
    carry_map = {}
    for exp_val in selected:
        sym = _wdo_symbol_for_expiry(exp_val)
        carry_map[exp_val] = 1.0 if sym == active_contract else ((1.0 + r) ** (21.0 / 252.0))
    return selected, df_valid[df_valid["expiry"].isin(selected)].copy(), carry_map


def compute_gex_dex_at_open(
    asset: str,
    df_front: pd.DataFrame,
    open_price: float,
    session_date: datetime.date,
    win_factor: float,
    dol_carry_map: Optional[Dict[str, float]] = None,
) -> Tuple[float, float, float]:
    """Compute Net GEX, Net DEX, and normalized DEX ratio at 09:00 open (zero look-ahead)."""
    if df_front.empty or open_price <= 0:
        return 0.0, 0.0, 0.0

    d_iso = session_date.isoformat()
    r = get_selic_for_date(d_iso)
    iv = 0.20 if asset == "WIN" else 0.12
    mult = 1.0 if asset == "WIN" else 50.0

    k_raw = df_front["strike"].to_numpy(dtype=np.float64)
    if asset == "WIN":
        K = k_raw * win_factor
    else:
        cr = df_front["expiry"].map(lambda e: (dol_carry_map or {}).get(e, 1.0)).to_numpy(dtype=np.float64)
        K = k_raw * cr

    # Business days to expiry
    exps = df_front["expiry"].to_numpy()
    T_arr = np.array([
        max(1.0 / 252.0, int(np.busday_count(d_iso, str(e)[:10])) / 252.0)
        for e in exps
    ], dtype=np.float64)

    oi = df_front["oi"].to_numpy(dtype=np.float64)
    is_call = (df_front["type"].str.upper().to_numpy() == "CALL")

    sqrt_T = np.sqrt(T_arr)
    d1 = (np.log(open_price / K) + 0.5 * (iv ** 2) * T_arr) / (iv * sqrt_T)
    pdf_d1 = np.exp(-0.5 * (d1 ** 2)) / math.sqrt(2.0 * math.pi)
    gamma = pdf_d1 / (open_price * iv * sqrt_T)
    nd1 = _norm_cdf_vec(d1)
    disc = np.exp(-r * T_arr)
    delta = np.where(is_call, disc * nd1, disc * (nd1 - 1.0))

    gex_sign = np.where(is_call, 1.0, -1.0)
    gex_net = float(np.sum(gex_sign * oi * gamma * (open_price ** 2) * 0.01 * mult))
    dex_terms = oi * delta * open_price * mult
    dex_net = float(np.sum(dex_terms))
    dex_abs = float(np.sum(np.abs(dex_terms)))
    dex_ratio = dex_net / max(dex_abs, 1e-9)
    return gex_net, dex_net, dex_ratio


def estimate_win_factor(
    d_str: str,
    walls_day: List[dict],
    hist_factors: Dict[str, float],
    session_date: datetime.date,
) -> float:
    r = get_selic_for_date(d_str)
    _, _, win_exp_dt = get_b3_expected_win_contract(session_date)
    win_days = max(1, int(np.busday_count(d_str, win_exp_dt.isoformat())))
    theo_f = (1.0 + r) ** (win_days / 252.0)

    wp = sorted({float(w["price"]) for w in walls_day if w["type"] == "Wall" and float(w["price"]) > 0})
    if len(wp) < 2:
        return hist_factors.get(d_str, theo_f)

    wp_arr = np.array(wp, dtype=np.float64)
    cands = [theo_f]
    if d_str in hist_factors:
        cands.append(hist_factors[d_str])
    for i in range(len(wp_arr) - 1):
        diff = wp_arr[i + 1] - wp_arr[i]
        for k in (1, 2, 3, 4):
            f_cand = diff / (k * 1000.0)
            if 0.99 <= f_cand <= 1.06:
                cands.append(float(f_cand))

    best_f = theo_f
    best_err = float("inf")
    for f_cand in cands:
        strikes = np.round((wp_arr / f_cand) / 1000.0) * 1000.0
        err = float(np.mean(np.abs(wp_arr - strikes * f_cand)))
        if err < best_err:
            best_err = err
            best_f = f_cand

    strikes_best = np.round((wp_arr / best_f) / 1000.0) * 1000.0
    valid = strikes_best > 0
    if np.any(valid):
        refined = float(np.median(wp_arr[valid] / strikes_best[valid]))
        if 0.99 <= refined <= 1.06:
            return refined
    return best_f


# ---------------------------------------------------------------------------
# Main Validation Pipeline
# ---------------------------------------------------------------------------
def run_validation() -> None:
    print("=" * 70)
    print("  ESTUDO DE VALIDACAO CAUSAL 2026 - 3 BLOCOS (gex-dashboard)")
    print("=" * 70)

    # 1. Load reference historical factors (from b3_gex_history_2026.csv)
    df_hist_ref = pd.read_csv(os.path.join(GEX_DATA_DIR, "b3_gex_history_2026.csv"), sep=";")
    win_hist_factors: Dict[str, float] = {}
    for _, row in df_hist_ref.iterrows():
        s_ib = float(row["s_ibov"])
        f_wn = float(row["f_win"])
        if s_ib > 0 and f_wn > 0:
            win_hist_factors[str(row["date"])] = f_wn / s_ib

    # 2. Discover and parse all 236 B3 OI CSVs
    oi_files = discover_b3_oi_files()
    oi_dates = sorted(oi_files.keys())
    print(f"[1/5] Carregando {len(oi_dates)} arquivos B3 OI ({oi_dates[0]} .. {oi_dates[-1]})...")
    b3_cache: Dict[str, Tuple[pd.DataFrame, pd.DataFrame]] = {}
    for d_oi in oi_dates:
        dt_oi = datetime.date.fromisoformat(d_oi)
        b3_cache[d_oi] = parse_b3_csv_fast_lines(oi_files[d_oi], dt_oi)

    empty_ibov = sum(1 for d in oi_dates if b3_cache[d][0].empty)
    empty_dol = sum(1 for d in oi_dates if b3_cache[d][1].empty)
    print(f"      B3 parse concluido: IBOV vazios={empty_ibov}/{len(oi_dates)}, DOL vazios={empty_dol}/{len(oi_dates)}")

    # 3. Load M1 bars and Wall histories
    print("[2/5] Carregando barras M1 do Profit e historico oficial de Walls...")
    all_touched_rows: List[dict] = []
    all_daily_rows: List[dict] = []
    block3_stats: Dict[str, dict] = {}
    skipped_scale: Dict[str, List[str]] = {"WIN": [], "WDO": []}

    for asset in ("WIN", "WDO"):
        min_idx = _load_profit_min_index(asset)
        walls_by_day = load_walls_history(asset)
        common_days = sorted(
            d for d in min_idx.keys()
            if d.startswith("2026-")
            and d in walls_by_day
            and min_idx[d].get("m1") is not None
        )

        # Rolling buffers of causal GEX and DEX values strictly < D
        prior_gex: List[float] = []
        prior_dex: List[float] = []
        matched_walls_total = 0
        evaluated_walls_total = 0

        for d_str in common_days:
            m1 = extract_m1_session(min_idx[d_str]["m1"], d_str)
            if m1 is None:
                continue

            walls_day = walls_by_day[d_str]
            real_walls = [w for w in walls_day if w["type"] == "Wall"]
            flips = [w["price"] for w in walls_day if w["type"] == "GammaFlip"]
            if not real_walls or not flips:
                continue

            open_0900 = float(m1["open"][0])
            median_wall = float(np.median([w["price"] for w in real_walls]))
            if abs(open_0900 - median_wall) / open_0900 > 0.15:
                skipped_scale[asset].append(d_str)
                continue

            gamma_flip = float(flips[0])
            binary_regime = "POS_GAMMA" if open_0900 >= gamma_flip else "NEG_GAMMA"

            # Causal OI dates: D_oi < D and D_oi_prev < D_oi
            prior_oi_dates = [od for od in oi_dates if od < d_str]
            d_oi = prior_oi_dates[-1] if len(prior_oi_dates) >= 1 else None
            d_oi_prev = prior_oi_dates[-2] if len(prior_oi_dates) >= 2 else None
            if d_oi is not None:
                assert d_oi < d_str, f"Look-ahead violation: {d_oi} >= {d_str}"
            if d_oi_prev is not None and d_oi is not None:
                assert d_oi_prev < d_oi, f"Look-ahead violation: {d_oi_prev} >= {d_oi}"

            session_date = datetime.date.fromisoformat(d_str)
            win_factor = 1.0
            dol_carry_map: Dict[str, float] = {}
            front_exp_label = None
            df_front = pd.DataFrame()
            df_prev_same_exp = pd.DataFrame()

            if d_oi is not None:
                df_ib_curr, df_dl_curr = b3_cache[d_oi]
                if asset == "WIN":
                    win_factor = estimate_win_factor(d_str, walls_day, win_hist_factors, session_date)
                    front_exp, df_front = select_ibov_front_month(df_ib_curr, d_oi)
                    front_exp_label = front_exp
                    if d_oi_prev is not None and front_exp is not None:
                        df_ib_prev, _ = b3_cache[d_oi_prev]
                        df_prev_same_exp = df_ib_prev[df_ib_prev["expiry"] == front_exp]
                else:
                    sel_exps, df_front, dol_carry_map = select_dol_front_month(df_dl_curr, d_oi, session_date)
                    front_exp_label = sel_exps[0] if sel_exps else None
                    if d_oi_prev is not None and sel_exps:
                        _, df_dl_prev = b3_cache[d_oi_prev]
                        df_prev_same_exp = df_dl_prev[df_dl_prev["expiry"].isin(sel_exps)]

            # Compute GEX and DEX at 09:00 open
            gex_open, dex_open, dex_ratio = compute_gex_dex_at_open(
                asset, df_front, open_0900, session_date, win_factor, dol_carry_map
            )

            # Causal rolling 60-session percentile (strictly prior_gex & prior_dex)
            if len(prior_gex) >= 20:
                window = prior_gex[-60:]
                gex_pct = float(np.mean(np.array(window) <= gex_open) * 100.0)
                dex_window = prior_dex[-60:]
                dex_pct = float(np.mean(np.array(dex_window) <= dex_open) * 100.0)
                if (open_0900 < gamma_flip) and gex_pct <= 33.3:
                    traffic_light = "VERMELHO"
                elif (open_0900 >= gamma_flip) and gex_pct >= 66.7:
                    traffic_light = "VERDE"
                else:
                    traffic_light = "LARANJA"
            else:
                gex_pct = np.nan
                dex_pct = np.nan
                traffic_light = "WARMUP"

            if d_oi is not None and not df_front.empty:
                prior_gex.append(gex_open)
                prior_dex.append(dex_open)

            # Block 1: Clean Trend Day + Touched Walls
            trend_info = compute_clean_trend_day(asset, m1)
            wall_rows = evaluate_session_walls(asset, d_str, m1, walls_day, binary_regime)

            # Block 3: Map each Wall to rounded strike OI(D_oi) and OI(D_oi_prev) on SAME front_month
            strike_oi_curr: Dict[float, int] = {}
            strike_oi_prev: Dict[float, int] = {}
            if not df_front.empty:
                if asset == "WIN":
                    s_curr = (df_front["strike"] / 1000.0).round() * 1000.0
                    strike_oi_curr = df_front.assign(sr=s_curr).groupby("sr")["oi"].sum().to_dict()
                    if not df_prev_same_exp.empty:
                        s_prev = (df_prev_same_exp["strike"] / 1000.0).round() * 1000.0
                        strike_oi_prev = df_prev_same_exp.assign(sr=s_prev).groupby("sr")["oi"].sum().to_dict()
                else:
                    s_curr = (df_front["strike"] / 10.0).round() * 10.0
                    strike_oi_curr = df_front.assign(sr=s_curr).groupby("sr")["oi"].sum().to_dict()
                    if not df_prev_same_exp.empty:
                        s_prev = (df_prev_same_exp["strike"] / 10.0).round() * 10.0
                        strike_oi_prev = df_prev_same_exp.assign(sr=s_prev).groupby("sr")["oi"].sum().to_dict()

            dol_primary_carry = dol_carry_map.get(front_exp_label, 1.0) if front_exp_label else 1.0
            for wr in wall_rows:
                wr["traffic_light"] = traffic_light
                wr["gex_pct"] = gex_pct
                wr["dex_ratio"] = dex_ratio
                wr["delta_oi"] = np.nan
                wr["delta_oi_pct"] = np.nan
                wr["oi_bucket"] = "N/A"

                if wr["type"] == "Wall" and strike_oi_curr and strike_oi_prev:
                    evaluated_walls_total += 1
                    if asset == "WIN":
                        est_k = round((wr["price"] / win_factor) / 1000.0) * 1000.0
                        res_pts = abs(wr["price"] - est_k * win_factor)
                        ok_match = res_pts <= 150.0
                    else:
                        est_k = round((wr["price"] / dol_primary_carry) / 10.0) * 10.0
                        res_pts = abs(wr["price"] - est_k * dol_primary_carry)
                        ok_match = res_pts <= 4.0

                    if ok_match and est_k in strike_oi_curr:
                        matched_walls_total += 1
                        oi_c = int(strike_oi_curr.get(est_k, 0))
                        oi_p = int(strike_oi_prev.get(est_k, 0))
                        doi = oi_c - oi_p
                        wr["delta_oi"] = float(doi)
                        if oi_p > 0:
                            dpct = doi / float(oi_p)
                            wr["delta_oi_pct"] = dpct
                            if dpct >= 0.05:
                                wr["oi_bucket"] = "FRESCA"
                            elif dpct <= -0.05:
                                wr["oi_bucket"] = "DESMONTANDO"
                            else:
                                wr["oi_bucket"] = "ESTAVEL"
                        elif oi_c > 0:
                            wr["delta_oi_pct"] = 1.0
                            wr["oi_bucket"] = "FRESCA"

            all_touched_rows.extend(wall_rows)

            touched_real = [r for r in wall_rows if r["type"] == "Wall" and r["touched"]]
            n_touched_real = len(touched_real)
            n_break_real = sum(1 for r in touched_real if r["outcome"] == "BREAK")
            n_hold_real = sum(1 for r in touched_real if r["outcome"] == "HOLD")

            all_daily_rows.append({
                "date": d_str,
                "asset": asset,
                "d_oi": d_oi or "",
                "d_oi_prev": d_oi_prev or "",
                "gamma_flip": gamma_flip,
                "binary_regime": binary_regime,
                "gex_open": gex_open,
                "dex_open": dex_open,
                "dex_ratio": dex_ratio,
                "gex_pct": gex_pct,
                "dex_pct": dex_pct,
                "traffic_light": traffic_light,
                "touched_walls_cnt": n_touched_real,
                "hold_walls_cnt": n_hold_real,
                "break_walls_cnt": n_break_real,
                **trend_info,
            })

        match_rate = (matched_walls_total / evaluated_walls_total * 100.0) if evaluated_walls_total else 0.0
        block3_stats[asset] = {
            "evaluated_walls": evaluated_walls_total,
            "matched_walls": matched_walls_total,
            "match_rate_pct": round(match_rate, 2),
        }
        print(f"      {asset}: {sum(1 for r in all_daily_rows if r['asset']==asset)} sessoes | "
              f"Match Wall->Strike: {matched_walls_total}/{evaluated_walls_total} ({match_rate:.1f}%) | "
              f"Skipped scale: {len(skipped_scale[asset])}")

    df_walls = pd.DataFrame(all_touched_rows)
    df_daily = pd.DataFrame(all_daily_rows)

    df_walls.to_csv(os.path.join(OUT_DIR, "touched_walls_2026.csv"), index=False)
    df_daily.to_csv(os.path.join(OUT_DIR, "daily_regime_2026.csv"), index=False)

    # -----------------------------------------------------------------------
    # Aggregations & Statistical Tests
    # -----------------------------------------------------------------------
    print("[3/5] Agregando metricas dos Blocos 1, 2 e 3...")

    def _agg_wall_group(sub: pd.DataFrame) -> dict:
        tot = len(sub)
        t_sub = sub[sub["touched"] == True]
        nt = len(t_sub)
        if nt == 0:
            return {"total": tot, "touched": 0, "touch_pct": 0.0}
        n_hold = int((t_sub["outcome"] == "HOLD").sum())
        n_brk = int((t_sub["outcome"] == "BREAK").sum())
        n_sym_h = int((t_sub["outcome_sym"] == "HOLD").sum())
        n_sym_b = int((t_sub["outcome_sym"] == "BREAK").sum())
        decided = n_hold + n_brk
        decided_sym = n_sym_h + n_sym_b
        return {
            "total": tot,
            "touched": nt,
            "touch_pct": round(nt / tot * 100.0, 1) if tot else 0.0,
            "hold_cnt": n_hold,
            "break_cnt": n_brk,
            "hold_pct_touched": round(n_hold / nt * 100.0, 1),
            "break_pct_touched": round(n_brk / nt * 100.0, 1),
            "hold_pct_decided": round(n_hold / decided * 100.0, 1) if decided else 0.0,
            "sym_hold_pct_decided": round(n_sym_h / decided_sym * 100.0, 1) if decided_sym else 0.0,
            "mean_rev_30": round(float(t_sub["rev_30"].mean()), 2),
            "mean_rev_60": round(float(t_sub["rev_60"].mean()), 2),
        }

    block1_summary = {}
    for asset in ("WIN", "WDO"):
        sub_a = df_walls[df_walls["asset"] == asset]
        by_type = {}
        for lbl in ["Wall_W3", "Wall_W2", "Wall_W1", "MidWall", "MaxGamma", "MinGamma", "GammaFlip"]:
            by_type[lbl] = _agg_wall_group(sub_a[sub_a["level_label"] == lbl])
        by_type["ALL_WALLS"] = _agg_wall_group(sub_a[sub_a["type"] == "Wall"])
        by_regime = {
            reg: _agg_wall_group(sub_a[(sub_a["type"] == "Wall") & (sub_a["opening_regime"] == reg)])
            for reg in ("POS_GAMMA", "NEG_GAMMA")
        }
        d_a = df_daily[df_daily["asset"] == asset]
        block1_summary[asset] = {
            "sessions": int(len(d_a)),
            "clean_trend_days_pct_rule": int(d_a["is_clean_trend"].sum()),
            "clean_trend_rate_pct": round(float(d_a["is_clean_trend"].mean() * 100.0), 1),
            "strong_trend_days": int(d_a["is_strong_trend"].sum()),
            "strong_trend_rate_pct": round(float(d_a["is_strong_trend"].mean() * 100.0), 1),
            "clean_trend_days_pts_rule": int(d_a["is_clean_trend_pts"].sum()),
            "early_clean_share_pct": round(float(d_a[d_a["is_clean_trend"]]["clean_leg_early"].mean() * 100.0), 1)
            if d_a["is_clean_trend"].any() else 0.0,
            "by_level": by_type,
            "walls_by_binary_regime": by_regime,
        }

    # Block 2: Market + Real Trades Validation
    print("[4/5] Cruzando Semaforo de Risco (Bloco 2) com trades reais 2026...")
    trades_port = pd.read_csv(os.path.join(PROJECT_ROOT, "research", "div_gate", "results", "portfolio_div_trades.csv"))
    trades_oos = pd.read_csv(os.path.join(PROJECT_ROOT, "research", "div_gate", "results", "oos_trades.csv"))

    def _eval_regime_table(d_sub: pd.DataFrame, tr_sub: pd.DataFrame, col: str, vals: List[str]) -> dict:
        out = {}
        for v in vals:
            ds = d_sub[d_sub[col] == v]
            dates_set = set(ds["date"])
            ts = tr_sub[tr_sub["date"].isin(dates_set)]
            n_days = len(ds)
            n_clean = int(ds["is_clean_trend"].sum())
            n_strong = int(ds["is_strong_trend"].sum())
            w_brk = int(ds["break_walls_cnt"].sum())
            w_tch = int(ds["touched_walls_cnt"].sum())

            n_tr = len(ts)
            if n_tr > 0:
                pnl_arr = ts["brl_1c"].to_numpy(dtype=np.float64)
                tot_pnl = float(np.sum(pnl_arr))
                wr = float(np.mean(pnl_arr > 0) * 100.0)
                wins = float(np.sum(pnl_arr[pnl_arr > 0]))
                losses = float(abs(np.sum(pnl_arr[pnl_arr < 0])))
                pf = wins / losses if losses > 0 else 99.0
                exp = float(np.mean(pnl_arr))
                daily_pnl = ts.groupby("date")["brl_1c"].sum().reindex(sorted(dates_set), fill_value=0.0).to_numpy()
                eq = np.cumsum(daily_pnl)
                dd = float(np.max(np.maximum.accumulate(np.insert(eq, 0, 0.0)) - np.insert(eq, 0, 0.0)))
            else:
                tot_pnl = wr = pf = exp = dd = 0.0
                daily_pnl = np.array([], dtype=np.float64)

            out[v] = {
                "days": n_days,
                "clean_trend_days": n_clean,
                "clean_trend_pct": round(n_clean / n_days * 100.0, 1) if n_days else 0.0,
                "strong_trend_days": n_strong,
                "strong_trend_pct": round(n_strong / n_days * 100.0, 1) if n_days else 0.0,
                "mean_range_pct": round(float(ds["day_range_pct"].mean()), 2) if n_days else 0.0,
                "mean_efficiency": round(float(ds["dir_efficiency"].mean()), 3) if n_days else 0.0,
                "wall_break_pct": round(w_brk / w_tch * 100.0, 1) if w_tch else 0.0,
                "trades": n_tr,
                "win_rate_pct": round(wr, 1),
                "profit_factor": round(pf, 2),
                "expectancy_brl": round(exp, 2),
                "total_pnl_brl": round(tot_pnl, 1),
                "max_dd_brl": round(dd, 1),
                "pnl_per_day_brl": round(tot_pnl / n_days, 2) if n_days else 0.0,
                "_daily_pnl_vec": daily_pnl,
            }
        return out

    block2_summary = {}
    for asset in ("WIN", "WDO"):
        ds_a = df_daily[df_daily["asset"] == asset].copy()
        # Add causal DEX percentile split on VERMELHO days
        ds_a["tl_dex"] = np.where(
            ds_a["traffic_light"] == "VERMELHO",
            np.where(ds_a["dex_pct"] <= 33.3, "VERMELHO_DEX_BAIXO", "VERMELHO_DEX_NORMAL"),
            ds_a["traffic_light"],
        )
        tr_p_a = trades_port[trades_port["asset"] == asset]
        tr_o_a = trades_oos[trades_oos["asset"] == asset]

        tl_res = _eval_regime_table(ds_a, tr_p_a, "traffic_light", ["VERDE", "LARANJA", "VERMELHO", "WARMUP"])
        bin_res = _eval_regime_table(ds_a, tr_p_a, "binary_regime", ["POS_GAMMA", "NEG_GAMMA"])
        dex_res = _eval_regime_table(ds_a, tr_p_a, "tl_dex", ["VERMELHO_DEX_BAIXO", "VERMELHO_DEX_NORMAL"])
        tl_oos_res = _eval_regime_table(ds_a, tr_o_a, "traffic_light", ["VERDE", "LARANJA", "VERMELHO"])

        # Statistical tests VERDE vs VERMELHO
        p_clean = two_prop_pvalue(
            tl_res["VERMELHO"]["clean_trend_days"], tl_res["VERMELHO"]["days"],
            tl_res["VERDE"]["clean_trend_days"], tl_res["VERDE"]["days"],
        )
        p_strong = two_prop_pvalue(
            tl_res["VERMELHO"]["strong_trend_days"], tl_res["VERMELHO"]["days"],
            tl_res["VERDE"]["strong_trend_days"], tl_res["VERDE"]["days"],
        )
        p_t_pnl, p_u_pnl = two_sample_pvalue(
            tl_res["VERDE"]["_daily_pnl_vec"], tl_res["VERMELHO"]["_daily_pnl_vec"]
        )

        # Strip helper arrays for JSON
        for d_map in (tl_res, bin_res, dex_res, tl_oos_res):
            for k in d_map:
                d_map[k].pop("_daily_pnl_vec", None)

        # November 2026 breakdown
        nov_ds = ds_a[ds_a["date"].str.startswith("2026-11")]
        nov_tr = tr_p_a[tr_p_a["date"].str.startswith("2026-11")]
        nov_info = {
            "days": int(len(nov_ds)),
            "traffic_counts": nov_ds["traffic_light"].value_counts().to_dict(),
            "clean_trend_days": int(nov_ds["is_clean_trend"].sum()),
            "strong_trend_days": int(nov_ds["is_strong_trend"].sum()),
            "trades_nov_1_6": int(len(nov_tr)),
            "pnl_nov_1_6_brl": round(float(nov_tr["brl_1c"].sum()), 1) if len(nov_tr) else 0.0,
        }

        block2_summary[asset] = {
            "traffic_light_portfolio": tl_res,
            "binary_flip_portfolio": bin_res,
            "vermelho_dex_split": dex_res,
            "traffic_light_oos_24k": tl_oos_res,
            "p_clean_trend_verde_vs_vermelho": round(p_clean, 4) if p_clean is not None else None,
            "p_strong_trend_verde_vs_vermelho": round(p_strong, 4) if p_strong is not None else None,
            "p_daily_pnl_welch": round(p_t_pnl, 4) if p_t_pnl is not None else None,
            "p_daily_pnl_mwu": round(p_u_pnl, 4) if p_u_pnl is not None else None,
            "nov_2026": nov_info,
        }

    # Block 3: Fresh vs Old Wall (Delta OI)
    block3_summary = {}
    for asset in ("WIN", "WDO"):
        sub_w = df_walls[(df_walls["asset"] == asset) & (df_walls["type"] == "Wall") & (df_walls["oi_bucket"] != "N/A")]
        buckets = {}
        for b in ("FRESCA", "ESTAVEL", "DESMONTANDO"):
            buckets[b] = _agg_wall_group(sub_w[sub_w["oi_bucket"] == b])

        # Major walls only (W3 + W2)
        sub_maj = sub_w[sub_w["width"] >= 2]
        buckets_major = {b: _agg_wall_group(sub_maj[sub_maj["oi_bucket"] == b]) for b in ("FRESCA", "ESTAVEL", "DESMONTANDO")}

        bf = buckets["FRESCA"]
        bd = buckets["DESMONTANDO"]
        p_hold = None
        if bf.get("touched", 0) >= 5 and bd.get("touched", 0) >= 5:
            p_hold = two_prop_pvalue(bf["hold_cnt"], bf["touched"], bd["hold_cnt"], bd["touched"])

        block3_summary[asset] = {
            "mapping": block3_stats[asset],
            "all_walls": buckets,
            "major_walls_w2_w3": buckets_major,
            "p_hold_fresca_vs_desmontando": round(p_hold, 4) if p_hold is not None else None,
        }

    summary = {
        "generated_at": datetime.datetime.now().isoformat(),
        "skipped_scale_sessions": skipped_scale,
        "block1_wall_audit_and_trend": block1_summary,
        "block2_traffic_light": block2_summary,
        "block3_delta_oi_walls": block3_summary,
    }

    with open(os.path.join(OUT_DIR, "results_summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)

    # -----------------------------------------------------------------------
    # Write Concise Markdown Report
    # -----------------------------------------------------------------------
    print("[5/5] Gerando REPORT_2026.md...")
    md = []
    md.append("# Validação Causal 2026 — 3 Blocos do `gex-dashboard` (WIN & WDO)\n")
    md.append(f"Gerado em: `{summary['generated_at'][:19]}` | Zero look-ahead (`D_oi < D`, `D_oi_prev < D_oi`, percentil rolling causal de 60 sessões).\n")

    md.append("## Bloco 1 — Auditoria Honesta de Walls Tocadas & Dias de Tendência Limpa\n")
    for asset in ("WIN", "WDO"):
        b1 = block1_summary[asset]
        md.append(f"### {asset} ({b1['sessions']} sessões | Perna limpa: {b1['clean_trend_days_pct_rule']} ({b1['clean_trend_rate_pct']}%), início ≤11:30 em {b1['early_clean_share_pct']}% | **Trend Day Forte**: {b1['strong_trend_days']} = {b1['strong_trend_rate_pct']}%)\n")
        md.append("| Nível | Total | Tocadas (%) | Hold % (Tocadas) | Break % | Hold % (Decididas) | Sym 1:1 Hold % | Rev 30m | Rev 60m |")
        md.append("| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
        for lbl in ["Wall_W3", "Wall_W2", "Wall_W1", "ALL_WALLS", "MidWall", "MaxGamma", "MinGamma", "GammaFlip"]:
            r = b1["by_level"][lbl]
            if r["touched"] == 0:
                md.append(f"| {lbl} | {r['total']} | 0 (0.0%) | - | - | - | - | - | - |")
            else:
                md.append(f"| **{lbl}** | {r['total']} | {r['touched']} ({r['touch_pct']}%) | {r['hold_pct_touched']}% | {r['break_pct_touched']}% | {r['hold_pct_decided']}% | {r['sym_hold_pct_decided']}% | {r['mean_rev_30']:+.1f} | {r['mean_rev_60']:+.1f} |")
        md.append("")
        md.append(f"**Walls por Regime de Abertura ({asset}):** " +
                  " | ".join(f"`{rg}`: Hold {v['hold_pct_decided']}% (Sym {v['sym_hold_pct_decided']}%, n={v['touched']})"
                             for rg, v in b1["walls_by_binary_regime"].items()) + "\n")

    md.append("## Bloco 2 — Semáforo de Risco (Percentil GEX + DEX) vs Flip Binário\n")
    for asset in ("WIN", "WDO"):
        b2 = block2_summary[asset]
        md.append(f"### {asset} (p Clean Trend Vd vs Vm: `{b2['p_clean_trend_verde_vs_vermelho']}` | p **Trend Forte** Vd vs Vm: `{b2['p_strong_trend_verde_vs_vermelho']}` | p PnL diário MWU: `{b2['p_daily_pnl_mwu']}`)\n")
        md.append("| Filtro / Regime | Dias | Perna Limpa (%) | **Trend Forte (%)** | Range % | Break Wall % | Trades (Port.) | WR % | PF | Expect. (R$/1c) | PnL Total (R$) | Max DD (R$) |")
        md.append("| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
        for k in ("VERDE", "LARANJA", "VERMELHO", "WARMUP"):
            r = b2["traffic_light_portfolio"][k]
            md.append(f"| Semáforo **{k}** | {r['days']} | {r['clean_trend_days']} ({r['clean_trend_pct']}%) | {r['strong_trend_days']} ({r['strong_trend_pct']}%) | {r['mean_range_pct']}% | {r['wall_break_pct']}% | {r['trades']} | {r['win_rate_pct']}% | {r['profit_factor']} | {r['expectancy_brl']:+.2f} | {r['total_pnl_brl']:+.1f} | {r['max_dd_brl']:.1f} |")
        for k in ("POS_GAMMA", "NEG_GAMMA"):
            r = b2["binary_flip_portfolio"][k]
            md.append(f"| Binário `{k}` | {r['days']} | {r['clean_trend_days']} ({r['clean_trend_pct']}%) | {r['strong_trend_days']} ({r['strong_trend_pct']}%) | {r['mean_range_pct']}% | {r['wall_break_pct']}% | {r['trades']} | {r['win_rate_pct']}% | {r['profit_factor']} | {r['expectancy_brl']:+.2f} | {r['total_pnl_brl']:+.1f} | {r['max_dd_brl']:.1f} |")
        for k in ("VERMELHO_DEX_BAIXO", "VERMELHO_DEX_NORMAL"):
            r = b2["vermelho_dex_split"][k]
            md.append(f"| Split `{k}` | {r['days']} | {r['clean_trend_days']} ({r['clean_trend_pct']}%) | {r['strong_trend_days']} ({r['strong_trend_pct']}%) | {r['mean_range_pct']}% | {r['wall_break_pct']}% | {r['trades']} | {r['win_rate_pct']}% | {r['profit_factor']} | {r['expectancy_brl']:+.2f} | {r['total_pnl_brl']:+.1f} | {r['max_dd_brl']:.1f} |")
        md.append("")
        nov = b2["nov_2026"]
        md.append(f"**Novembro/2026 ({asset}):** {nov['days']} sessões no histórico M1 | Semáforo: `{nov['traffic_counts']}` | Tendência limpa: `{nov['clean_trend_days']}` dias | Trades no log (01–06/11): {nov['trades_nov_1_6']} (R$ {nov['pnl_nov_1_6_brl']:+.1f}).\n")
        md.append("**Robustez no universo OOS completo (`oos_trades.csv`, 24k trades):** " +
                  " | ".join(f"`{k}`: {v['trades']} tr, PF={v['profit_factor']}, Exp=R${v['expectancy_brl']:+.2f}"
                             for k, v in b2["traffic_light_oos_24k"].items()) + "\n")

    md.append("## Bloco 3 — Parede Fresca vs Desmontando (`ΔOI` mesmo vencimento)\n")
    for asset in ("WIN", "WDO"):
        b3 = block3_summary[asset]
        mp = b3["mapping"]
        md.append(f"### {asset} (Match Wall→Strike: {mp['matched_walls']}/{mp['evaluated_walls']} = {mp['match_rate_pct']}% | p-valor Hold Fresca vs Desmontando: `{b3['p_hold_fresca_vs_desmontando']}`)\n")
        md.append("| Grupo / Bucket ΔOI | Total Walls | Tocadas | Hold % (Toc.) | Break % | Hold % (Dec.) | Sym 1:1 Hold % | Rev 30m | Rev 60m |")
        md.append("| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
        for grp_name, grp_dict in [("Todas Walls", b3["all_walls"]), ("Majors W2/W3", b3["major_walls_w2_w3"])]:
            for b in ("FRESCA", "ESTAVEL", "DESMONTANDO"):
                r = grp_dict[b]
                if r["touched"] == 0:
                    md.append(f"| {grp_name} · {b} | {r['total']} | 0 | - | - | - | - | - | - |")
                else:
                    md.append(f"| {grp_name} · **{b}** | {r['total']} | {r['touched']} | {r['hold_pct_touched']}% | {r['break_pct_touched']}% | {r['hold_pct_decided']}% | {r['sym_hold_pct_decided']}% | {r['mean_rev_30']:+.1f} | {r['mean_rev_60']:+.1f} |")
        md.append("")

    report_path = os.path.join(OUT_DIR, "REPORT_2026.md")
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("\n".join(md))

    print("Concluido! Arquivos salvos em:", OUT_DIR)


if __name__ == "__main__":
    run_validation()
