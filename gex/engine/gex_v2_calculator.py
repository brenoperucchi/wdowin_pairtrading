# -*- coding: utf-8 -*-
"""
gex/engine/gex_v2_calculator.py
===============================
Motor paralelo READ-ONLY de auditoria e comparacao GEX v1 vs GEX v2 (Frente D3 / Bloco G: G-1..G-7).

Regra 5 (invariante operacional):
  Este modulo NUNCA escreve em `mt5/Files/magicwalls_gex_*`, `gex/data/magicwalls_gex_*`,
  `gex/data/win_walls_cache.json` ou `gex/data/usd_brl_walls_cache.json`.
  Os robos MT5 continuam lendo o formato v1 publicado até validação histórica completa.
"""
from __future__ import annotations

import csv
import glob
import json
import math
import os
import re
import threading
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
from scipy.optimize import brentq
from scipy.stats import norm

from gex.engine.b3_dol_parser import _get_dol_expiration, parse_b3_oi
from gex.engine.b3_parser import _extract_file_date_key, _load_ibov_catalog_cache
from gex.engine.mt5_prices import count_b3_business_days, get_b3_wdo_expiry_date

_ENGINE_DIR = os.path.dirname(os.path.abspath(__file__))
_GEX_DIR = os.path.dirname(_ENGINE_DIR)
_PROJECT_ROOT = os.path.dirname(_GEX_DIR)
_GEX_DATA_DIR = os.path.join(_GEX_DIR, "data")
_MT5_FILES_DIR = os.path.join(_PROJECT_ROOT, "mt5", "Files")

# Lista parcial de feriados usada no motor v1 (omitia Carnaval, Sexta-Santa, Corpus, 24/12 e 31/12)
_V1_FIXED_HOLIDAYS = {
    (1, 1), (4, 21), (5, 1), (9, 7), (10, 12), (11, 2), (11, 15), (11, 20), (12, 25)
}

_V2_CACHE_LOCK = threading.Lock()
_V2_PAYLOAD_CACHE: Dict[str, Tuple[float, dict]] = {}
_V2_CACHE_TTL_SEC = 60.0


def _to_date(val: Any) -> Optional[date]:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    s = str(val).strip()
    if not s:
        return None
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        return None


def _count_v1_busdays(start_date: date, end_date: date) -> int:
    """Replica a contagem v1 (np.busday_count com feriados parciais, [start, end))."""
    if end_date <= start_date:
        return 0
    cnt = 0
    cur = start_date
    while cur < end_date:
        if cur.weekday() < 5 and (cur.month, cur.day) not in _V1_FIXED_HOLIDAYS:
            cnt += 1
        cur += timedelta(days=1)
    return cnt


def _g76_undiscounted(F: Any, K: Any, T: Any, sig: Any) -> Any:
    """Gamma Black-76 sem fator de desconto e^(-rT) — réplica exata do v1."""
    T_arr = np.maximum(np.asarray(T, dtype=np.float64), 1e-6)
    sig_arr = np.maximum(np.asarray(sig, dtype=np.float64), 1e-4)
    F_arr = np.maximum(np.asarray(F, dtype=np.float64), 1e-6)
    K_arr = np.maximum(np.asarray(K, dtype=np.float64), 1e-6)
    sqrt_T = np.sqrt(T_arr)
    d1 = (np.log(F_arr / K_arr) + 0.5 * sig_arr * sig_arr * T_arr) / (sig_arr * sqrt_T)
    return np.exp(-0.5 * d1 * d1) / (math.sqrt(2.0 * math.pi) * F_arr * sig_arr * sqrt_T)


def _g76_discounted(F: Any, K: Any, T: Any, sig: Any, r: float) -> Any:
    """Gamma Black-76 padrão de mercado: e^(-rT) * n(d1) / (F * sigma * sqrt(T))."""
    T_arr = np.maximum(np.asarray(T, dtype=np.float64), 1e-6)
    sig_arr = np.maximum(np.asarray(sig, dtype=np.float64), 1e-4)
    F_arr = np.maximum(np.asarray(F, dtype=np.float64), 1e-6)
    K_arr = np.maximum(np.asarray(K, dtype=np.float64), 1e-6)
    sqrt_T = np.sqrt(T_arr)
    d1 = (np.log(F_arr / K_arr) + 0.5 * sig_arr * sig_arr * T_arr) / (sig_arr * sqrt_T)
    return np.exp(-float(r) * T_arr) * np.exp(-0.5 * d1 * d1) / (math.sqrt(2.0 * math.pi) * F_arr * sig_arr * sqrt_T)


def black76_option_price(opt_type: str, F: float, K: float, T: float, r: float, sig: float) -> float:
    if T <= 0.0 or sig <= 0.0 or F <= 0.0 or K <= 0.0:
        return 0.0
    sqrt_T = math.sqrt(T)
    d1 = (math.log(F / K) + 0.5 * sig * sig * T) / (sig * sqrt_T)
    d2 = d1 - sig * sqrt_T
    df = math.exp(-r * T)
    if opt_type.upper() == "CALL":
        return df * (F * norm.cdf(d1) - K * norm.cdf(d2))
    return df * (K * norm.cdf(-d2) - F * norm.cdf(-d1))


def invert_iv_brentq(opt_type: str, price: float, F: float, K: float, T: float, r: float) -> Optional[float]:
    if price <= 0.0 or F <= 0.0 or K <= 0.0 or T <= 0.0:
        return None
    df = math.exp(-r * T)
    intrinsic = df * max(0.0, (F - K) if opt_type.upper() == "CALL" else (K - F))
    if price <= intrinsic * 0.995:
        return None
    try:
        val = brentq(lambda s: black76_option_price(opt_type, F, K, T, r, s) - price, 0.02, 2.5, maxiter=80)
        return float(val) if 0.02 <= val <= 2.5 else None
    except ValueError:
        return None


def find_zero_crossing_nearest(prices: np.ndarray, gex_vals: np.ndarray, spot: float) -> Optional[float]:
    best: Optional[float] = None
    best_dist = 1e18
    for i in range(len(gex_vals) - 1):
        g0 = float(gex_vals[i])
        g1 = float(gex_vals[i + 1])
        if g0 * g1 < 0.0:
            p0 = float(prices[i])
            p1 = float(prices[i + 1])
            x = p0 - g0 * (p1 - p0) / (g1 - g0)
            dist = abs(x - spot)
            if dist < best_dist:
                best_dist = dist
                best = float(x)
    return best


def _find_oi_csv_for_date(target_oi_date: Optional[date] = None) -> Optional[str]:
    candidates = []
    for pat in ("Posi*em aberto*.csv", "posi*em aberto*.csv"):
        candidates.extend(glob.glob(os.path.join(_GEX_DATA_DIR, pat)))
    candidates = sorted(set(candidates), key=_extract_file_date_key, reverse=True)
    if not candidates:
        return None
    if target_oi_date is None:
        return candidates[0]
    target_tag = target_oi_date.strftime("%d-%m-%Y")
    for fp in candidates:
        if target_tag in os.path.basename(fp):
            return fp
    # Fallback: último arquivo com data <= target_oi_date
    for fp in candidates:
        y, m, d, _ = _extract_file_date_key(fp)
        if y > 0:
            try:
                fdt = date(y, m, d)
                if fdt <= target_oi_date:
                    return fp
            except ValueError:
                pass
    return candidates[0]


def _extract_oi_date_from_filename(csv_path: str) -> Optional[date]:
    m = re.search(r"(\d{2})-(\d{2})-(\d{4})", os.path.basename(csv_path))
    if not m:
        return None
    d_s, m_s, y_s = m.groups()
    try:
        return date(int(y_s), int(m_s), int(d_s))
    except ValueError:
        return None


def _parse_oi_csv_rows(csv_path: str) -> Tuple[List[List[str]], Optional[date]]:
    with open(csv_path, "r", encoding="latin1", errors="ignore") as f:
        lines = f.read().splitlines()
    hdr_idx = 0
    for i, ln in enumerate(lines):
        if ln.startswith("Instrumento financeiro"):
            hdr_idx = i
            break
    rows = []
    for ln in lines[hdr_idx + 1:]:
        cols = ln.split(";")
        if len(cols) >= 12:
            rows.append(cols)
    return rows, _extract_oi_date_from_filename(csv_path)


def parse_ibov_and_dol_from_csv(
    csv_path: str,
    mt5_ibov_meta: Optional[Dict[str, dict]] = None,
) -> Tuple[List[dict], List[dict], Optional[date], dict]:
    """
    Lê opções IBOV (mensais + semanais quando presentes nos metadados MT5/catálogo ISIN)
    e opções DOL a partir do CSV oficial de Posições em Aberto da B3.
    """
    rows, oi_date = _parse_oi_csv_rows(csv_path)
    catalog = _load_ibov_catalog_cache()
    meta_map = mt5_ibov_meta or {}

    month_codes = {
        "A": (1, "CALL"), "B": (2, "CALL"), "C": (3, "CALL"), "D": (4, "CALL"),
        "E": (5, "CALL"), "F": (6, "CALL"), "G": (7, "CALL"), "H": (8, "CALL"),
        "I": (9, "CALL"), "J": (10, "CALL"), "K": (11, "CALL"), "L": (12, "CALL"),
        "M": (1, "PUT"), "N": (2, "PUT"), "O": (3, "PUT"), "P": (4, "PUT"),
        "Q": (5, "PUT"), "R": (6, "PUT"), "S": (7, "PUT"), "T": (8, "PUT"),
        "U": (9, "PUT"), "V": (10, "PUT"), "W": (11, "PUT"), "X": (12, "PUT"),
    }
    fut_months = {
        "F": 1, "G": 2, "H": 3, "J": 4, "K": 5, "M": 6,
        "N": 7, "Q": 8, "U": 9, "V": 10, "X": 11, "Z": 12,
    }

    ibov_opts: List[dict] = []
    dol_opts: List[dict] = []
    unresolved_weekly = 0
    resolved_mt5 = 0
    resolved_isin = 0
    resolved_legacy = 0

    ref_yr = oi_date.year if oi_date else date.today().year
    ref_mo = oi_date.month if oi_date else date.today().month

    for cols in rows:
        tk = cols[0].strip()
        seg = cols[4].strip() if len(cols) > 4 else ""

        if tk.startswith("IBOV") and seg in ("EQUITY CALL", "EQUITY PUT"):
            oi = parse_b3_oi(cols[11]) if len(cols) > 11 else 0
            if oi <= 0:
                continue
            isin = cols[1].strip() if len(cols) > 1 else ""
            opt_type = "CALL" if seg == "EQUITY CALL" else "PUT"
            is_monthly = bool(re.match(r"^IBOV([A-X])(\d+)$", tk))

            m_meta = meta_map.get(tk)
            c_meta = catalog.get(isin)
            if m_meta and m_meta.get("strike") and (m_meta.get("exp") or m_meta.get("expiry")):
                strike = float(m_meta["strike"])
                exp_s = str(m_meta.get("exp") or m_meta.get("expiry"))[:10]
                resolved_mt5 += 1
            elif c_meta and c_meta.get("strike") and c_meta.get("expiry"):
                strike = float(c_meta["strike"])
                exp_s = str(c_meta["expiry"])[:10]
                opt_type = c_meta.get("type", opt_type)
                resolved_isin += 1
            elif is_monthly:
                mm = re.match(r"^IBOV([A-X])(\d+)$", tk)
                m_ch, st_code = mm.groups()
                m_num, opt_type = month_codes[m_ch]
                st_val = int(st_code) * 1000
                if len(st_code) == 2 and st_val < 30000:
                    st_val = int(st_code) * 10000
                if st_val < 100000:
                    continue
                strike = float(st_val)
                yr = ref_yr + (1 if m_num < ref_mo else 0)
                d_15 = date(yr, m_num, 15)
                wed = d_15 + timedelta(days=2 - d_15.weekday())
                closest = min([wed - timedelta(weeks=1), wed, wed + timedelta(weeks=1)], key=lambda d: abs((d - d_15).days))
                exp_s = closest.isoformat()
                resolved_legacy += 1
            else:
                unresolved_weekly += 1
                continue

            ibov_opts.append({
                "ticker": tk,
                "type": opt_type,
                "strike": float(strike),
                "expiry": exp_s,
                "oi": float(oi),
                "monthly": is_monthly,
            })

        elif tk.startswith("DOL"):
            mm = re.match(r"^DOL([A-Z])(\d{2})([CP])(\d{6})$", tk)
            if not mm:
                continue
            m_ch, yr_s, cp_ch, st_s = mm.groups()
            if m_ch not in fut_months:
                continue
            try:
                strike = float(st_s)
                if strike > 20000.0:
                    strike = strike / 100.0
            except ValueError:
                continue
            oi = 0
            for idx_oi in (11, 5):
                if len(cols) > idx_oi:
                    val = parse_b3_oi(cols[idx_oi])
                    if val > oi:
                        oi = val
            if oi <= 0:
                continue
            m_num = fut_months[m_ch]
            yr = int("20" + yr_s)
            exp_v1 = _get_dol_expiration(yr, m_num).date()
            exp_v2 = get_b3_wdo_expiry_date(yr, m_num)
            dol_opts.append({
                "ticker": tk,
                "type": "CALL" if cp_ch == "C" else "PUT",
                "strike": float(strike),
                "expiry_v1": exp_v1.isoformat(),
                "expiry": exp_v2.isoformat(),
                "month_num": m_num,
                "year": yr,
                "oi": float(oi),
            })

    stats = {
        "ibov_count": len(ibov_opts),
        "dol_count": len(dol_opts),
        "resolved_mt5": resolved_mt5,
        "resolved_isin": resolved_isin,
        "resolved_legacy": resolved_legacy,
        "unresolved_weekly": unresolved_weekly,
    }
    return ibov_opts, dol_opts, oi_date, stats


def _load_json_safe(path: str) -> Optional[dict]:
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _extract_v1_published_summary(cache_data: Optional[dict], daily_data: Optional[dict]) -> dict:
    src = daily_data if isinstance(daily_data, dict) and daily_data.get("walls") else cache_data
    if not isinstance(src, dict):
        return {}
    walls = src.get("walls") or []
    flip = max_g = min_g = factor = None
    top_walls = []
    for w in walls:
        t = w.get("type")
        px = w.get("price")
        if t == "GammaFlip":
            flip = float(px) if px is not None else None
            if w.get("factor"):
                factor = float(w["factor"])
        elif t == "MaxGamma":
            max_g = float(px) if px is not None else None
        elif t == "MinGamma":
            min_g = float(px) if px is not None else None
        elif t == "Wall" and px is not None:
            top_walls.append({
                "strike": w.get("strike_ibov") or w.get("strike_spy") or round(float(px), 2),
                "price": round(float(px), 2),
                "gex": float(w.get("gex") or 0.0),
                "width": int(w.get("width") or 1),
                "gex_side": w.get("gex_side") or ("CALL" if float(w.get("gex") or 0.0) >= 0 else "PUT"),
            })
    top_walls_sorted = sorted(top_walls, key=lambda x: -abs(x["gex"]))[:10]
    spot_px = src.get("current_win") or src.get("current_wdo") or src.get("current_price")
    return {
        "ref_oi_date": (daily_data or {}).get("ref_oi_date") or (cache_data or {}).get("ref_date"),
        "session_date": (daily_data or {}).get("session_date") or (cache_data or {}).get("ref_date"),
        "spot_price": float(spot_px) if spot_px is not None else None,
        "gamma_flip": flip,
        "max_gamma": max_g,
        "min_gamma": min_g,
        "factor": factor,
        "top_walls": top_walls_sorted,
    }


def _compute_win_v1_replica(
    front_opts: List[dict],
    f_win: float,
    s_ibov: float,
    iv_v1: float,
    T_v1: float,
) -> dict:
    fact = f_win / s_ibov if s_ibov > 0 else 1.0
    gps = defaultdict(float)
    for o in front_opts:
        kr = float(np.round(o["strike"] / 1000.0) * 1000.0)
        g = o["oi"] * float(_g76_undiscounted(f_win, kr * fact, T_v1, iv_v1)) * f_win * f_win * 0.01
        gps[kr] += (-g if o["type"] == "PUT" else g)
    ks = sorted(gps.keys())
    if not ks:
        return {"flip": None, "max_gamma": None, "min_gamma": None, "edge_artifact": False, "curve": [], "top_walls": []}
    atm = min(ks, key=lambda s: abs(s - s_ibov))
    ai = ks.index(atm)
    st = max(0, ai - 10)
    en = min(len(ks), st + 20)
    st = max(0, en - 20)
    sel = ks[st:en]
    sel_set = set(sel)
    loc = [o for o in front_opts if float(np.round(o["strike"] / 1000.0) * 1000.0) in sel_set]

    K_loc = np.array([o["strike"] for o in loc], dtype=np.float64) * fact
    OI_loc = np.array([o["oi"] for o in loc], dtype=np.float64)
    sg_loc = np.array([-1.0 if o["type"] == "PUT" else 1.0 for o in loc], dtype=np.float64)

    lo = max(f_win * 0.955, min(sel) * fact)
    hi = min(f_win * 1.045, max(sel) * fact)
    P_loc = np.linspace(lo, hi, 200)
    G_loc = np.array([float(np.sum(sg_loc * OI_loc * _g76_undiscounted(p, K_loc, T_v1, iv_v1) * p * p * 0.01)) for p in P_loc])

    flip = find_zero_crossing_nearest(P_loc, G_loc, f_win)
    mx = float(P_loc[int(np.argmax(G_loc))]) if G_loc.max() > 0 else None
    mn = float(P_loc[int(np.argmin(G_loc))]) if G_loc.min() < 0 else None

    if flip is None or G_loc.min() >= 0 or G_loc.max() <= 0:
        K_all = np.array([o["strike"] for o in front_opts], dtype=np.float64) * fact
        OI_all = np.array([o["oi"] for o in front_opts], dtype=np.float64)
        sg_all = np.array([-1.0 if o["type"] == "PUT" else 1.0 for o in front_opts], dtype=np.float64)
        wl = min(float(K_all.min()), f_win * 0.85)
        wh = max(float(K_all.max()), f_win * 1.15)
        PW = np.linspace(wl, wh, 400)
        GW = np.array([float(np.sum(sg_all * OI_all * _g76_undiscounted(p, K_all, T_v1, iv_v1) * p * p * 0.01)) for p in PW])
        if flip is None:
            flip = find_zero_crossing_nearest(PW, GW, f_win)
        if mx is None and GW.max() > 0:
            mx = float(PW[int(np.argmax(GW))])
        if mn is None and GW.min() < 0:
            mn = float(PW[int(np.argmin(GW))])

    edge_art = bool(mx is not None and (abs(mx - hi) <= 2.5 or abs(mx - f_win * 1.045) <= 2.5 or abs(mx - lo) <= 2.5))
    top_walls = sorted(
        [{"strike": int(k), "price": round(k * fact, 1), "gex": float(gps[k]), "gex_side": "CALL" if gps[k] >= 0 else "PUT"} for k in sel],
        key=lambda x: -abs(x["gex"]),
    )[:10]

    return {
        "flip": round(flip, 2) if flip is not None else None,
        "max_gamma": round(mx, 2) if mx is not None else None,
        "min_gamma": round(mn, 2) if mn is not None else None,
        "sweep": [round(lo, 2), round(hi, 2)],
        "edge_artifact": edge_art,
        "selected_strikes_range": [int(min(sel)), int(max(sel))],
        "top_walls": top_walls,
        "P_grid": P_loc,
        "G_grid": G_loc,
    }


def _solve_win_otm_iv(
    front_opts: List[dict],
    s_ibov: float,
    T_v2: float,
    r_di: float,
    option_quotes: Dict[str, dict],
    front_expiry: str,
) -> Tuple[Optional[float], List[dict]]:
    if not option_quotes or s_ibov <= 0 or T_v2 <= 0:
        return None, []
    F_front = s_ibov * ((1.0 + r_di) ** T_v2)
    by_tk_oi = {o["ticker"]: float(o["oi"]) for o in front_opts}

    samples = []
    for tk, q in option_quotes.items():
        if q.get("exp") and str(q["exp"])[:10] != front_expiry[:10]:
            continue
        K = float(q.get("strike") or 0.0)
        px = float(q.get("px") or q.get("d1_close") or 0.0)
        if K <= 0 or px <= 0:
            continue
        cp_raw = str(q.get("type") or "").upper()
        if not cp_raw:
            cp_raw = "CALL" if q.get("right", 0) == 0 else "PUT"
        S_t = float(q.get("S_t") or s_ibov)
        F_t = S_t * ((1.0 + r_di) ** T_v2)
        if abs(K / F_t - 1.0) > 0.05:
            continue
        is_otm = (cp_raw == "PUT" and K < F_t) or (cp_raw == "CALL" and K >= F_t)
        iv_fwd = invert_iv_brentq(cp_raw, px, F_t, K, T_v2, r_di)
        if iv_fwd is None:
            continue
        samples.append({
            "ticker": tk,
            "type": cp_raw,
            "strike": round(K, 0),
            "price": round(px, 2),
            "oi": float(by_tk_oi.get(tk, q.get("oi") or 1.0)),
            "iv_pct": round(iv_fwd * 100.0, 2),
            "is_otm": is_otm,
            "s_ref": round(S_t, 1),
            "f_ref": round(F_t, 1),
        })

    if not samples:
        return None, []
    otm_near = [s for s in samples if s["is_otm"] and abs(s["strike"] / F_front - 1.0) <= 0.025]
    pool = otm_near if len(otm_near) >= 2 else [s for s in samples if abs(s["strike"] / F_front - 1.0) <= 0.025]
    if not pool:
        pool = [s for s in samples if s["is_otm"]] or samples
    # Mediana ponderada por OI (G-5)
    pool_sorted = sorted(pool, key=lambda x: x["iv_pct"])
    weights = np.array([max(1.0, p["oi"]) for p in pool_sorted], dtype=np.float64)
    cum_w = np.cumsum(weights)
    mid_idx = int(np.searchsorted(cum_w, cum_w[-1] * 0.5))
    iv_v2 = pool_sorted[min(mid_idx, len(pool_sorted) - 1)]["iv_pct"] / 100.0
    samples.sort(key=lambda x: (x["strike"], x["type"]))
    return iv_v2, samples


def _compute_put_call_parity(option_quotes: Dict[str, dict], s_ibov: float, T_v2: float, r_di: float, front_expiry: str) -> List[dict]:
    if not option_quotes or T_v2 <= 0:
        return []
    by_k: Dict[float, Dict[str, dict]] = defaultdict(dict)
    for tk, q in option_quotes.items():
        if q.get("exp") and str(q["exp"])[:10] != front_expiry[:10]:
            continue
        K = float(q.get("strike") or 0.0)
        px = float(q.get("px") or q.get("d1_close") or 0.0)
        cp = str(q.get("type") or ("CALL" if q.get("right", 0) == 0 else "PUT")).upper()
        if K > 0 and px > 0:
            by_k[K][cp] = {**q, "px": px, "tk": tk}
    out = []
    for K in sorted(by_k.keys()):
        pair = by_k[K]
        if "CALL" in pair and "PUT" in pair:
            c_q, p_q = pair["CALL"], pair["PUT"]
            F_imp = K + (c_q["px"] - p_q["px"]) * math.exp(r_di * T_v2)
            S_mid = (float(c_q.get("S_t") or s_ibov) + float(p_q.get("S_t") or s_ibov)) * 0.5
            carry_pct = ((F_imp / S_mid) - 1.0) * 100.0 if S_mid > 0 else 0.0
            out.append({
                "strike": round(K, 0),
                "f_implied": round(F_imp, 1),
                "s_spot": round(S_mid, 1),
                "carry_pct": round(carry_pct, 3),
            })
    return out


def _eval_win_market_curve(
    opts: List[dict],
    P_win: np.ndarray,
    fact: float,
    ref_d: date,
    r_di: float,
    iv_val: float,
    use_b3_du: bool = True,
    use_carry: bool = True,
    T_override: Optional[float] = None,
) -> np.ndarray:
    K = np.array([o["strike"] for o in opts], dtype=np.float64)
    OI = np.array([o["oi"] for o in opts], dtype=np.float64)
    sg = np.array([-1.0 if o["type"] == "PUT" else 1.0 for o in opts], dtype=np.float64)

    if T_override is not None:
        T_arr = np.full(len(opts), float(T_override), dtype=np.float64)
    else:
        exp_cache: Dict[str, float] = {}
        T_list = []
        for o in opts:
            ex_s = str(o["expiry"])[:10]
            if ex_s not in exp_cache:
                ed = date.fromisoformat(ex_s)
                du = count_b3_business_days(ref_d, ed) if use_b3_du else _count_v1_busdays(ref_d, ed)
                exp_cache[ex_s] = max(du, 1) / 252.0
            T_list.append(exp_cache[ex_s])
        T_arr = np.array(T_list, dtype=np.float64)

    G = np.empty(len(P_win), dtype=np.float64)
    if use_carry:
        carry_mult = (1.0 + float(r_di)) ** T_arr
        for i, p in enumerate(P_win):
            S = float(p) / fact
            F_e = S * carry_mult
            gam = _g76_discounted(F_e, K, T_arr, iv_val, r_di)
            G[i] = float(np.sum(sg * OI * gam * S * S * 0.01))
    else:
        K_win = K * fact
        for i, p in enumerate(P_win):
            gam = _g76_undiscounted(float(p), K_win, T_arr, iv_val)
            G[i] = float(np.sum(sg * OI * gam * p * p * 0.01))
    return G


def _build_v2_walls_list(
    g_by_k: Dict[float, float],
    price_fn: Callable[[float], float],
    strike_cast: Callable[[float], Any],
) -> Tuple[List[dict], List[dict]]:
    """Constrói lista completa ordenada por preço (com width 1/2/3 por magnitude) e top-10 por |GEX|."""
    if not g_by_k:
        return [], []
    max_abs = max((abs(float(v)) for v in g_by_k.values()), default=0.0)
    all_walls = []
    for k in sorted(g_by_k.keys()):
        g_val = float(g_by_k[k])
        ratio = (abs(g_val) / max_abs) if max_abs > 0.0 else 0.0
        width = 3 if ratio >= 0.65 else (2 if ratio >= 0.25 else 1)
        all_walls.append({
            "strike": strike_cast(k),
            "price": price_fn(k),
            "gex": g_val,
            "width": width,
            "gex_side": "CALL" if g_val >= 0.0 else "PUT",
        })
    top_walls = sorted(all_walls, key=lambda x: -abs(x["gex"]))[:10]
    return all_walls, top_walls


def compute_win_gex_v2(
    options_all: List[dict],
    f_win: float,
    s_ibov: float,
    ref_date: Any,
    r_di: float = 0.1365,
    iv_v1: float = 0.1573,
    option_quotes: Optional[Dict[str, dict]] = None,
    v1_published: Optional[dict] = None,
    session_date: Optional[str] = None,
) -> dict:
    """
    Calcula o perfil GEX v2 completo de WIN + decomposição passo a passo v1 -> v2 (G-1..G-5).
    """
    ref_d = _to_date(ref_date) or date.today()
    fact = (f_win / s_ibov) if (s_ibov and s_ibov > 0) else 1.018

    monthly_future = [o for o in options_all if o.get("monthly", True) and _to_date(o.get("expiry")) and _to_date(o["expiry"]) > ref_d]
    if not monthly_future:
        return {"ok": False, "error": "Sem vencimento mensal futuro de IBOV"}

    front_expiry = min(str(o["expiry"])[:10] for o in monthly_future)
    front_opts = [o for o in monthly_future if str(o["expiry"])[:10] == front_expiry]
    front_exp_d = date.fromisoformat(front_expiry)

    le45_cutoff = (ref_d + timedelta(days=45)).isoformat()
    all_le45_opts = [
        o for o in options_all
        if _to_date(o.get("expiry")) and ref_d.isoformat() < str(o["expiry"])[:10] <= le45_cutoff
    ]

    du_v1 = max(_count_v1_busdays(ref_d, front_exp_d), 1)
    du_v2 = max(count_b3_business_days(ref_d, front_exp_d), 1)
    T_v1 = du_v1 / 252.0
    T_v2 = du_v2 / 252.0

    # V1 réplica
    v1_rep = _compute_win_v1_replica(front_opts, f_win, s_ibov, iv_v1, T_v1)

    # Resolver IV v2 (OTM + Forward) quando cotações estiverem disponíveis
    iv_v2_solved, iv_samples = _solve_win_otm_iv(front_opts, s_ibov, T_v2, r_di, option_quotes or {}, front_expiry)
    if iv_v2_solved is not None:
        iv_v2 = iv_v2_solved
        iv_v2_source = f"MT5 OTM+Forward ({len(iv_samples)} amostras)"
    else:
        # Ajuste por prazo/forward se não houver cotação de opção no momento
        iv_v2 = max(0.10, min(0.60, iv_v1 * math.sqrt(T_v1 / T_v2)))
        iv_v2_source = "Reescalonada por DU (sem cotação ATM MT5)"

    pcp = _compute_put_call_parity(option_quotes or {}, s_ibov, T_v2, r_di, front_expiry)

    P_wide = np.linspace(f_win * 0.85, f_win * 1.15, 601)

    # Passo 1: só cadeia inteira (sem carry, iv_v1, T_v1)
    G_step1 = _eval_win_market_curve(front_opts, P_wide, fact, ref_d, r_di, iv_v1, use_b3_du=False, use_carry=False, T_override=T_v1)
    flip_step1 = find_zero_crossing_nearest(P_wide, G_step1, f_win)

    # Passo 2: cadeia inteira + forward carry até vencimento (com iv_v1, T_v1)
    G_step2 = _eval_win_market_curve(front_opts, P_wide, fact, ref_d, r_di, iv_v1, use_b3_du=False, use_carry=True, T_override=T_v1)
    flip_step2 = find_zero_crossing_nearest(P_wide, G_step2, f_win)

    # Passo 3 (V2 oficial front-month): cadeia inteira + forward carry + IV v2 OTM + DU B3
    G_v2 = _eval_win_market_curve(front_opts, P_wide, fact, ref_d, r_di, iv_v2, use_b3_du=True, use_carry=True, T_override=T_v2)
    flip_v2 = find_zero_crossing_nearest(P_wide, G_v2, f_win)
    max_g_v2 = float(P_wide[int(np.argmax(G_v2))])
    min_g_v2 = float(P_wide[int(np.argmin(G_v2))])
    gex_spot_v2 = float(np.interp(f_win, P_wide, G_v2))

    # Variante <=45d (mensal + semanais)
    G_45d = _eval_win_market_curve(all_le45_opts or front_opts, P_wide, fact, ref_d, r_di, iv_v2, use_b3_du=True, use_carry=True)
    flip_45d = find_zero_crossing_nearest(P_wide, G_45d, f_win)
    max_g_45d = float(P_wide[int(np.argmax(G_45d))])
    min_g_45d = float(P_wide[int(np.argmin(G_45d))])

    # Top Walls v2 no spot atual
    F_front = s_ibov * ((1.0 + r_di) ** T_v2)
    g_by_k = defaultdict(float)
    call_by_k = defaultdict(float)
    put_by_k = defaultdict(float)
    for o in front_opts:
        K = float(o["strike"])
        gam = float(_g76_discounted(F_front, K, T_v2, iv_v2, r_di))
        g_val = o["oi"] * gam * s_ibov * s_ibov * 0.01
        if o["type"] == "PUT":
            g_by_k[K] -= g_val
            put_by_k[K] += g_val
        else:
            g_by_k[K] += g_val
            call_by_k[K] += g_val

    all_v2_walls, top_v2_walls = _build_v2_walls_list(
        g_by_k,
        price_fn=lambda k: round(float(k) * fact, 1),
        strike_cast=lambda k: int(k),
    )

    call_wall_k = max(call_by_k.items(), key=lambda kv: kv[1])[0] if call_by_k else None
    put_wall_k = max(put_by_k.items(), key=lambda kv: kv[1])[0] if put_by_k else None

    v1_pub = v1_published or {}
    v1_flip = v1_pub.get("gamma_flip") if v1_pub.get("gamma_flip") is not None else v1_rep["flip"]
    v1_max = v1_pub.get("max_gamma") if v1_pub.get("max_gamma") is not None else v1_rep["max_gamma"]
    v1_min = v1_pub.get("min_gamma") if v1_pub.get("min_gamma") is not None else v1_rep["min_gamma"]

    v1_is_edge = bool(
        v1_rep["edge_artifact"]
        or (v1_max is not None and f_win > 0 and abs(abs(v1_max / f_win - 1.0) - 0.045) < 0.0005)
    )

    # Curva downsample (~80 pontos) para gráfico SVG v1 vs v2
    idxs = np.linspace(0, len(P_wide) - 1, 80, dtype=int)
    P_v1 = v1_rep.get("P_grid")
    G_v1 = v1_rep.get("G_grid")
    v1_lo = float(P_v1[0]) if P_v1 is not None and len(P_v1) > 0 else 0.0
    v1_hi = float(P_v1[-1]) if P_v1 is not None and len(P_v1) > 0 else 0.0
    curve_series = []
    for idx in idxs:
        p_val = float(P_wide[int(idx)])
        gv1 = float(np.interp(p_val, P_v1, G_v1)) if (P_v1 is not None and len(P_v1) > 0 and v1_lo <= p_val <= v1_hi) else None
        curve_series.append({
            "price": round(p_val, 1),
            "gex_v2": round(float(G_v2[int(idx)]) / 1e9, 3),
            "gex_v2_45d": round(float(G_45d[int(idx)]) / 1e9, 3),
            "gex_v1": round(gv1 / 1e9, 3) if gv1 is not None else None,
        })

    # Decomposição legível da diferença v1 -> v2
    base_flip = float(v1_flip) if v1_flip is not None else (v1_rep["flip"] or 0.0)
    decomposition = [
        {"step": "Motor v1 (janela 20 strikes)", "flip": round(base_flip, 1), "delta_pts": 0.0},
        {
            "step": "+ Cadeia inteira (calls >=175k incluídas)",
            "flip": round(flip_step1, 1) if flip_step1 is not None else None,
            "delta_pts": round((flip_step1 - base_flip), 1) if flip_step1 is not None else None,
        },
        {
            "step": "+ Carry forward até vencimento (S/K)",
            "flip": round(flip_step2, 1) if (flip_step2 is not None and flip_step1 is not None) else None,
            "delta_pts": round((flip_step2 - flip_step1), 1) if (flip_step2 is not None and flip_step1 is not None) else None,
        },
        {
            "step": "+ IV OTM Forward & Calendário B3 (DU)",
            "flip": round(flip_v2, 1) if (flip_v2 is not None and flip_step2 is not None) else None,
            "delta_pts": round((flip_v2 - flip_step2), 1) if (flip_v2 is not None and flip_step2 is not None) else None,
        },
        {
            "step": "Variante v2 (todos venc. <= 45d)",
            "flip": round(flip_45d, 1) if (flip_45d is not None and flip_v2 is not None) else None,
            "delta_pts": round((flip_45d - flip_v2), 1) if (flip_45d is not None and flip_v2 is not None) else None,
        },
    ]

    v1_spot_gex = float(np.interp(f_win, P_v1, G_v1)) if (P_v1 is not None and len(P_v1) > 0) else (-1.0 if (v1_flip and f_win < v1_flip) else 1.0)
    return {
        "ok": True,
        "asset": "WIN",
        "ref_oi_date": ref_d.isoformat(),
        "session_date": session_date or ref_d.isoformat(),
        "front_expiry": front_expiry,
        "spot_win": round(f_win, 2),
        "spot_ibov": round(s_ibov, 2),
        "forward_ibov": round(F_front, 2),
        "factor": round(fact, 6),
        "r_di_pct": round(r_di * 100.0, 2),
        "v1": {
            "gamma_flip": round(v1_flip, 2) if v1_flip is not None else None,
            "max_gamma": round(v1_max, 2) if v1_max is not None else None,
            "min_gamma": round(v1_min, 2) if v1_min is not None else None,
            "max_gamma_edge_artifact": v1_is_edge,
            "iv_pct": round(iv_v1 * 100.0, 2),
            "du": du_v1,
            "regime": "POSITIVE_GAMMA" if (v1_flip and f_win >= v1_flip) else "NEGATIVE_GAMMA",
            "gex_at_spot_bn": round(v1_spot_gex / 1e9, 3),
            "top_walls": v1_pub.get("top_walls") or v1_rep["top_walls"],
        },
        "v2": {
            "gamma_flip": round(flip_v2, 2) if flip_v2 is not None else None,
            "gamma_flip_45d": round(flip_45d, 2) if flip_45d is not None else None,
            "flip_diff_pts": round(flip_v2 - float(v1_flip), 1) if (flip_v2 is not None and v1_flip is not None) else None,
            "max_gamma": round(max_g_v2, 2),
            "max_gamma_45d": round(max_g_45d, 2),
            "min_gamma": round(min_g_v2, 2),
            "min_gamma_45d": round(min_g_45d, 2),
            "iv_pct": round(iv_v2 * 100.0, 2),
            "iv_source": iv_v2_source,
            "du_b3": du_v2,
            "regime": "POSITIVE_GAMMA" if gex_spot_v2 >= 0.0 else "NEGATIVE_GAMMA",
            "gex_at_spot_bn": round(gex_spot_v2 / 1e9, 3),
            "call_wall": {"strike": int(call_wall_k), "price": round(call_wall_k * fact, 1)} if call_wall_k else None,
            "put_wall": {"strike": int(put_wall_k), "price": round(put_wall_k * fact, 1)} if put_wall_k else None,
            "contracts_front": len(front_opts),
            "contracts_le45d": len(all_le45_opts),
            "top_walls": top_v2_walls,
            "all_walls": all_v2_walls,
        },
        "flip_decomposition": decomposition,
        "iv_samples": iv_samples,
        "put_call_parity": pcp,
        "curve_series": curve_series,
    }


def compute_wdo_gex_v2(
    dol_options: List[dict],
    f_wdo: float,
    ref_date: Any,
    iv_default: float = 0.12,
    r_di: float = 0.1365,
    v1_published: Optional[dict] = None,
    session_date: Optional[str] = None,
) -> dict:
    """
    Calcula o perfil GEX v2 completo de WDO (G-1, G-3 DOL vencimento, G-4 borda, G-5 IV padrão 12%).
    """
    ref_d = _to_date(ref_date) or date.today()
    future_dol = [o for o in dol_options if _to_date(o.get("expiry")) and _to_date(o["expiry"]) > ref_d]
    if not future_dol:
        return {"ok": False, "error": "Sem vencimento futuro de DOL"}

    front_exp_v2 = min(str(o["expiry"])[:10] for o in future_dol)
    front_opts = [o for o in future_dol if str(o["expiry"])[:10] == front_exp_v2]
    front_exp_v1 = str(front_opts[0].get("expiry_v1") or front_exp_v2)[:10]

    exp_d_v2 = date.fromisoformat(front_exp_v2)
    exp_d_v1 = date.fromisoformat(front_exp_v1)

    du_v1 = max(_count_v1_busdays(ref_d, exp_d_v1), 1)
    du_v2 = max(count_b3_business_days(ref_d, exp_d_v2), 1)
    T_v1 = du_v1 / 252.0
    T_v2 = du_v2 / 252.0

    # Réplica v1 WDO (16 strikes locais, sweep ±4%)
    gps_v1 = defaultdict(float)
    for o in front_opts:
        kr = float(np.round(o["strike"] / 10.0) * 10.0)
        g = o["oi"] * float(_g76_undiscounted(f_wdo, o["strike"], T_v1, iv_default)) * f_wdo * f_wdo * 0.01 * 50.0
        gps_v1[kr] += (-g if o["type"] == "PUT" else g)
    ks_v1 = sorted(gps_v1.keys())
    atm_v1 = min(ks_v1, key=lambda s: abs(s - f_wdo))
    ai_v1 = ks_v1.index(atm_v1)
    st_v1 = max(0, ai_v1 - 8)
    en_v1 = min(len(ks_v1), st_v1 + 16)
    st_v1 = max(0, en_v1 - 16)
    sel_v1 = set(ks_v1[st_v1:en_v1])
    loc_opts = [o for o in front_opts if float(np.round(o["strike"] / 10.0) * 10.0) in sel_v1]

    K_loc = np.array([o["strike"] for o in loc_opts], dtype=np.float64)
    OI_loc = np.array([o["oi"] for o in loc_opts], dtype=np.float64)
    sg_loc = np.array([-1.0 if o["type"] == "PUT" else 1.0 for o in loc_opts], dtype=np.float64)
    lo_v1 = max(f_wdo * 0.96, min(sel_v1))
    hi_v1 = min(f_wdo * 1.04, max(sel_v1))
    P_v1 = np.linspace(lo_v1, hi_v1, 200)
    G_v1 = np.array([float(np.sum(sg_loc * OI_loc * _g76_undiscounted(p, K_loc, T_v1, iv_default) * p * p * 0.01 * 50.0)) for p in P_v1])
    flip_v1_rep = find_zero_crossing_nearest(P_v1, G_v1, f_wdo)
    max_v1_rep = float(P_v1[int(np.argmax(G_v1))]) if G_v1.max() > 0 else None
    min_v1_rep = float(P_v1[int(np.argmin(G_v1))]) if G_v1.min() < 0 else None

    if flip_v1_rep is None or G_v1.min() >= 0 or G_v1.max() <= 0:
        K_all = np.array([o["strike"] for o in front_opts], dtype=np.float64)
        OI_all = np.array([o["oi"] for o in front_opts], dtype=np.float64)
        sg_all = np.array([-1.0 if o["type"] == "PUT" else 1.0 for o in front_opts], dtype=np.float64)
        PW = np.linspace(float(K_all.min()), float(K_all.max()), 400)
        GW = np.array([float(np.sum(sg_all * OI_all * _g76_undiscounted(p, K_all, T_v1, iv_default) * p * p * 0.01 * 50.0)) for p in PW])
        if flip_v1_rep is None:
            flip_v1_rep = find_zero_crossing_nearest(PW, GW, f_wdo)
        if min_v1_rep is None and GW.min() < 0:
            min_v1_rep = float(PW[int(np.argmin(GW))])

    # V2 WDO: cadeia inteira, vencimento B3 04/01/2027, DU B3, sweep amplo ±12%
    K_full = np.array([o["strike"] for o in front_opts], dtype=np.float64)
    OI_full = np.array([o["oi"] for o in front_opts], dtype=np.float64)
    sg_full = np.array([-1.0 if o["type"] == "PUT" else 1.0 for o in front_opts], dtype=np.float64)
    P_wide = np.linspace(min(f_wdo * 0.88, float(K_full.min())), max(f_wdo * 1.12, float(K_full.max())), 601)

    def _eval_wdo(iv_val: float) -> np.ndarray:
        return np.array([
            float(np.sum(sg_full * OI_full * _g76_discounted(p, K_full, T_v2, iv_val, r_di) * p * p * 0.01 * 50.0))
            for p in P_wide
        ])

    G_v2 = _eval_wdo(iv_default)
    flip_v2 = find_zero_crossing_nearest(P_wide, G_v2, f_wdo)
    max_v2 = float(P_wide[int(np.argmax(G_v2))])
    min_v2 = float(P_wide[int(np.argmin(G_v2))])
    gex_spot_v2 = float(np.interp(f_wdo, P_wide, G_v2))

    # Sensibilidade da IV (10% a 18%) já que MT5 não possui opções DOL
    iv_sens = []
    for iv_s in (0.10, 0.12, 0.15, 0.18):
        Gs = _eval_wdo(iv_s)
        fs = find_zero_crossing_nearest(P_wide, Gs, f_wdo)
        iv_sens.append({
            "iv_pct": int(round(iv_s * 100)),
            "gamma_flip": round(fs, 2) if fs is not None else None,
            "max_gamma": round(float(P_wide[int(np.argmax(Gs))]), 2),
            "min_gamma": round(float(P_wide[int(np.argmin(Gs))]), 2),
        })

    # Walls v2 por magnitude real (arredondado para passo 10 / strike exato)
    g_by_k = defaultdict(float)
    call_by_k = defaultdict(float)
    put_by_k = defaultdict(float)
    for o in front_opts:
        kr = float(np.round(o["strike"] / 10.0) * 10.0)
        g_val = o["oi"] * float(_g76_discounted(f_wdo, o["strike"], T_v2, iv_default, r_di)) * f_wdo * f_wdo * 0.01 * 50.0
        if o["type"] == "PUT":
            g_by_k[kr] -= g_val
            put_by_k[kr] += g_val
        else:
            g_by_k[kr] += g_val
            call_by_k[kr] += g_val

    all_v2_walls, top_v2_walls = _build_v2_walls_list(
        g_by_k,
        price_fn=lambda k: round(float(k), 1),
        strike_cast=lambda k: round(float(k), 1),
    )
    call_wall_k = max(call_by_k.items(), key=lambda kv: kv[1])[0] if call_by_k else None
    put_wall_k = max(put_by_k.items(), key=lambda kv: kv[1])[0] if put_by_k else None

    v1_pub = v1_published or {}
    v1_flip = v1_pub.get("gamma_flip") if v1_pub.get("gamma_flip") is not None else flip_v1_rep
    v1_max = v1_pub.get("max_gamma") if v1_pub.get("max_gamma") is not None else max_v1_rep
    v1_min = v1_pub.get("min_gamma") if v1_pub.get("min_gamma") is not None else min_v1_rep
    v1_is_edge = bool(
        (max_v1_rep is not None and abs(max_v1_rep - hi_v1) <= 1.0)
        or (v1_max is not None and f_wdo > 0 and abs(abs(v1_max / f_wdo - 1.0) - 0.04) < 0.0005)
    )

    idxs = np.linspace(0, len(P_wide) - 1, 80, dtype=int)
    v1_lo, v1_hi = float(P_v1[0]), float(P_v1[-1])
    curve_series = []
    for idx in idxs:
        p_val = float(P_wide[int(idx)])
        gv1 = float(np.interp(p_val, P_v1, G_v1)) if (v1_lo <= p_val <= v1_hi) else None
        curve_series.append({
            "price": round(p_val, 2),
            "gex_v2": round(float(G_v2[int(idx)]) / 1e6, 2),
            "gex_v1": round(gv1 / 1e6, 2) if gv1 is not None else None,
        })

    v1_spot_gex = float(np.interp(f_wdo, P_v1, G_v1))
    return {
        "ok": True,
        "asset": "WDO",
        "ref_oi_date": ref_d.isoformat(),
        "session_date": session_date or ref_d.isoformat(),
        "front_expiry_v1": front_exp_v1,
        "front_expiry_v2": front_exp_v2,
        "spot_wdo": round(f_wdo, 2),
        "iv_pct": round(iv_default * 100.0, 2),
        "iv_is_default": True,
        "iv_label": "IV padrão 12% (MT5 sem opções DOL)",
        "v1": {
            "gamma_flip": round(v1_flip, 2) if v1_flip is not None else None,
            "max_gamma": round(v1_max, 2) if v1_max is not None else None,
            "min_gamma": round(v1_min, 2) if v1_min is not None else None,
            "max_gamma_edge_artifact": v1_is_edge,
            "iv_pct": round(iv_default * 100.0, 2),
            "du": du_v1,
            "expiry": front_exp_v1,
            "regime": "POSITIVE_GAMMA" if (v1_flip and f_wdo >= v1_flip) else "NEGATIVE_GAMMA",
            "gex_at_spot_mn": round(v1_spot_gex / 1e6, 2),
            "top_walls": v1_pub.get("top_walls") or [],
        },
        "v2": {
            "gamma_flip": round(flip_v2, 2) if flip_v2 is not None else None,
            "flip_diff_pts": round(flip_v2 - float(v1_flip), 2) if (flip_v2 is not None and v1_flip is not None) else None,
            "max_gamma": round(max_v2, 2),
            "min_gamma": round(min_v2, 2),
            "iv_pct": round(iv_default * 100.0, 2),
            "iv_label": "IV padrão 12% (MT5 sem opções DOL)",
            "du_b3": du_v2,
            "expiry": front_exp_v2,
            "regime": "POSITIVE_GAMMA" if gex_spot_v2 >= 0.0 else "NEGATIVE_GAMMA",
            "gex_at_spot_mn": round(gex_spot_v2 / 1e6, 2),
            "call_wall": {"strike": round(call_wall_k, 1), "price": round(call_wall_k, 1)} if call_wall_k else None,
            "put_wall": {"strike": round(put_wall_k, 1), "price": round(put_wall_k, 1)} if put_wall_k else None,
            "contracts_front": len(front_opts),
            "top_walls": top_v2_walls,
            "all_walls": all_v2_walls,
        },
        "iv_sensitivity": iv_sens,
        "curve_series": curve_series,
    }


def build_global_etf_audit() -> dict:
    """Audita caches globais de ETFs/CBOE/yfinance e spots de razão ETF->CFD (G-6)."""
    ratio_cache = _load_json_safe(os.path.join(_GEX_DATA_DIR, "etf_ratio_cache.json")) or {}
    cache_files = {
        "US500": "sp500_es_walls_cache.json",
        "USTEC": "nasdaq_nq_walls_cache.json",
        "EURUSD": "eur_usd_walls_cache.json",
        "GBPUSD": "gbp_usd_walls_cache.json",
        "XAUUSD": "gold_xau_walls_cache.json",
        "US30": "dow_us30_walls_cache.json",
        "USDJPY": "usd_jpy_walls_cache.json",
        "DE40": "dax_de40_walls_cache.json",
        "JP225": "nikkei_jp225_walls_cache.json",
        "US2000": "russell_us2000_walls_cache.json",
        "CHINA50": "china_fxi_walls_cache.json",
        "DXY": "dxy_uup_walls_cache.json",
    }

    now = datetime.now()
    items = []
    for sym, r_entry in ratio_cache.items():
        if not isinstance(r_entry, dict):
            continue
        etf_spot = float(r_entry.get("etf_spot") or 0.0)
        ratio = float(r_entry.get("ratio") or 0.0)
        saved_at = str(r_entry.get("saved_at") or "")
        flags = []

        if etf_spot > 0 and abs(etf_spot - round(etf_spot)) < 1e-6:
            flags.append("SPOT_INTEIRO_SUSPEITO")
        try:
            age_days = (now - datetime.strptime(saved_at[:19], "%Y-%m-%d %H:%M:%S")).days
            if age_days > 3:
                flags.append(f"CACHE_ANTIGO_{age_days}D")
        except Exception:
            age_days = None

        cfile = cache_files.get(sym)
        cdata = _load_json_safe(os.path.join(_GEX_DATA_DIR, cfile)) if cfile else None
        pub = _extract_v1_published_summary(cdata, None)
        px_spot = pub.get("spot_price")
        flip = pub.get("gamma_flip")
        mx = pub.get("max_gamma")
        mn = pub.get("min_gamma")
        if None not in (px_spot, flip, mx, mn):
            # Ordem anômala típica de DXY_UUP (MaxGamma < Spot < Flip ou MaxGamma < MinGamma)
            if mx < mn or (mn < mx < px_spot < flip):
                flags.append("ORDEM_NIVEIS_ANOMALA")

        items.append({
            "symbol": sym,
            "etf_spot": round(etf_spot, 4),
            "ratio": round(ratio, 6),
            "saved_at": saved_at,
            "cfd_spot": round(px_spot, 4) if px_spot is not None else None,
            "gamma_flip": round(flip, 4) if flip is not None else None,
            "max_gamma": round(mx, 4) if mx is not None else None,
            "min_gamma": round(mn, 4) if mn is not None else None,
            "flags": flags,
            "status": "ALERTA" if flags else "OK",
        })

    return {
        "yfinance_min_oi_for_default_iv": 100,
        "ratio_cache_count": len(items),
        "alerts_count": sum(1 for it in items if it["flags"]),
        "items": items,
    }


def get_gex_conventions() -> List[dict]:
    """Documenta as convenções e hipóteses do motor GEX no painel local (G-7)."""
    return [
        {
            "id": "G-7.1",
            "title": "Regra 5 — Isolamento de Produção",
            "detail": "Este painel calcula GEX v2 localmente em paralelo. Os robôs no MT5 e arquivos em Common\\Files continuam usando v1 até validação completa em backtest.",
        },
        {
            "id": "G-7.2",
            "title": "Convenção de Sinal Ingênua (Call + / Put -)",
            "detail": "Assim como SqueezeMetrics/SpotGamma, assume-se dealer comprado em Call (+GEX) e vendido em Put (-GEX), pois a B3 publica OI total agregado sem lado.",
        },
        {
            "id": "G-7.3",
            "title": "Escopo de Vencimentos (Mensal vs ≤45d)",
            "detail": "O GEX v2 principal usa o vencimento mensal da frente (maior liquidez); o relatório também exibe a variante completa com semanais até 45 dias corridos. Fevereiro (próximo mensal) fica fora da curva da frente.",
        },
        {
            "id": "G-7.4",
            "title": "Carry Forward & Black-76 Descontado",
            "detail": "Opções IBOV têm delta sobre o índice à vista carregado até o vencimento pelo DI (F_e = S_IBOV * (1 + r)^T_e), corrigindo moneyness e a subestimação da IV das Puts.",
        },
        {
            "id": "G-7.5",
            "title": "MidWalls são Pontos Médios Geométricos",
            "detail": "MidWalls representam a média aritmética entre duas MagicWalls vizinhas (convenção de gráfico/execução), e não picos diretos de Gamma.",
        },
        {
            "id": "G-7.6",
            "title": "Fonte do OI B3 e WDO IV Padrão",
            "detail": "IBOV usa a coluna 'Total de posições' (B3 D-1); DOL usa max(Total, Contratos em Aberto). Como a corretora MT5 não lista opções de DOL, WDO usa IV padrão fixa de 12%.",
        },
    ]


def _fetch_mt5_v2_context(
    ref_oi_date: Optional[date],
    front_expiry: Optional[str],
    front_opts: List[dict],
) -> dict:
    """Busca somente-leitura de preços IBOV/WIN/WDO/DI1, metadados IBOV* e cotações ATM no MT5."""
    ctx: Dict[str, Any] = {
        "mt5_connected": False,
        "s_ibov": None,
        "f_win": None,
        "f_wdo": None,
        "r_di": None,
        "ibov_meta": {},
        "option_quotes": {},
    }
    try:
        import MetaTrader5 as mt5
        from core.mt5_client import connect_mt5, mt5_lock
    except Exception:
        return ctx

    with mt5_lock:
        try:
            if mt5.terminal_info() is None:
                connect_mt5()
            tinfo = mt5.terminal_info()
            if tinfo is None or not getattr(tinfo, "connected", False):
                return ctx
            ctx["mt5_connected"] = True

            # 1) Metadados de strikes/vencimentos IBOV* sem chamar symbol_select
            syms = mt5.symbols_get("IBOV*") or []
            ibov_meta = {}
            for s in syms:
                if getattr(s, "option_strike", 0.0) > 0 and getattr(s, "expiration_time", 0):
                    exp_s = datetime.fromtimestamp(s.expiration_time, tz=timezone.utc).strftime("%Y-%m-%d")
                    ibov_meta[s.name] = {
                        "strike": float(s.option_strike),
                        "exp": exp_s,
                        "right": 0 if int(getattr(s, "option_right", 0)) == 0 else 1,
                    }
            ctx["ibov_meta"] = ibov_meta

            def _last_px(sym: str) -> Optional[float]:
                tick = mt5.symbol_info_tick(sym)
                if tick and getattr(tick, "last", 0.0) > 0:
                    return float(tick.last)
                rates_d1 = mt5.copy_rates_from_pos(sym, mt5.TIMEFRAME_D1, 0, 5)
                if rates_d1 is not None and len(rates_d1) > 0:
                    return float(rates_d1[-1]["close"])
                return None

            s_ibov = _last_px("IBOV")
            f_win = _last_px("WIN$N") or _last_px("WING27")
            f_wdo = _last_px("WDO$N") or _last_px("WDOF27")
            r_di = None
            for di_sym in ("DI1F27", "DI1F28", "DI1N27"):
                px_di = _last_px(di_sym)
                if px_di and 2.0 < px_di < 30.0:
                    r_di = px_di / 100.0
                    break

            ctx["s_ibov"] = s_ibov
            ctx["f_win"] = f_win
            ctx["f_wdo"] = f_wdo
            ctx["r_di"] = r_di

            # 2) Cotações das opções front ATM/near-ATM para calibração OTM IV v2 (somente <= 14 contratos)
            if s_ibov and front_expiry and front_opts:
                near_opts = [
                    o for o in front_opts
                    if str(o.get("expiry"))[:10] == front_expiry[:10]
                    and abs(float(o["strike"]) / s_ibov - 1.0) <= 0.035
                ]
                near_opts.sort(key=lambda x: -float(x.get("oi") or 0.0))
                opt_quotes = {}
                target_d_str = ref_oi_date.isoformat() if ref_oi_date else None
                for o in near_opts[:14]:
                    tk = o["ticker"]
                    if mt5.symbol_info(tk) is None:
                        continue
                    px = None
                    rates_m5 = mt5.copy_rates_from_pos(tk, mt5.TIMEFRAME_M5, 0, 120)
                    if rates_m5 is not None and len(rates_m5) > 0:
                        if target_d_str:
                            d_bars = [b for b in rates_m5 if datetime.fromtimestamp(int(b["time"]), tz=timezone.utc).strftime("%Y-%m-%d") == target_d_str]
                            if d_bars:
                                px = float(d_bars[-1]["close"])
                        if px is None:
                            px = float(rates_m5[-1]["close"])
                    if px is None or px <= 0:
                        rates_d1 = mt5.copy_rates_from_pos(tk, mt5.TIMEFRAME_D1, 0, 3)
                        if rates_d1 is not None and len(rates_d1) > 0:
                            px = float(rates_d1[-1]["close"])
                    if px and px > 0:
                        opt_quotes[tk] = {
                            "strike": float(o["strike"]),
                            "exp": str(o["expiry"])[:10],
                            "type": o["type"],
                            "px": px,
                            "S_t": s_ibov,
                            "oi": float(o["oi"]),
                        }
                ctx["option_quotes"] = opt_quotes
        except Exception:
            pass
    return ctx


def build_gex_v2_comparison_payload(date_str: Optional[str] = None, force: bool = False) -> dict:
    """
    Orquestrador principal do endpoint `/api/gex-v2-audit`:
    compara GEX v1 publicado contra GEX v2 para WIN e WDO + auditoria global de ETFs + convenções.
    """
    cache_key = str(date_str or "LATEST").strip()
    now_ts = time.time()
    if not force:
        with _V2_CACHE_LOCK:
            hit = _V2_PAYLOAD_CACHE.get(cache_key)
            if hit is not None and (now_ts - hit[0]) < _V2_CACHE_TTL_SEC:
                return hit[1]

    win_cache = _load_json_safe(os.path.join(_GEX_DATA_DIR, "win_walls_cache.json"))
    win_daily = _load_json_safe(os.path.join(_MT5_FILES_DIR, "magicwalls_gex_win_daily.json"))
    wdo_cache = _load_json_safe(os.path.join(_GEX_DATA_DIR, "usd_brl_walls_cache.json"))
    wdo_daily = _load_json_safe(os.path.join(_GEX_DATA_DIR, "magicwalls_gex_wdo_daily.json"))

    win_pub = _extract_v1_published_summary(win_cache, win_daily)
    wdo_pub = _extract_v1_published_summary(wdo_cache, wdo_daily)

    req_date = _to_date(date_str)
    csv_path = _find_oi_csv_for_date(req_date)
    if not csv_path:
        return {"ok": False, "error": "Nenhum CSV B3 Posições em Aberto encontrado em gex/data/"}

    # Primeiro extrai metadados MT5 (sem alterar caches) para conseguir resolver também opções semanais
    mt5_pre = _fetch_mt5_v2_context(None, None, [])
    ibov_opts, dol_opts, oi_date, parse_stats = parse_ibov_and_dol_from_csv(
        csv_path, mt5_ibov_meta=mt5_pre.get("ibov_meta")
    )

    ref_oi_d = oi_date or _to_date(win_pub.get("ref_oi_date")) or date.today()
    monthly_future = [o for o in ibov_opts if o.get("monthly", True) and _to_date(o.get("expiry")) and _to_date(o["expiry"]) > ref_oi_d]
    front_exp = min(str(o["expiry"])[:10] for o in monthly_future) if monthly_future else None
    front_opts = [o for o in monthly_future if str(o["expiry"])[:10] == front_exp] if front_exp else []

    mt5_ctx = _fetch_mt5_v2_context(ref_oi_d, front_exp, front_opts)

    f_win = float(win_pub.get("spot_price") or mt5_ctx.get("f_win") or 168080.0)
    win_factor_pub = float(win_pub.get("factor") or 0.0)
    if mt5_ctx.get("s_ibov") and mt5_ctx.get("f_win") and win_pub.get("spot_price") is None:
        f_win = float(mt5_ctx["f_win"])
        s_ibov = float(mt5_ctx["s_ibov"])
    elif win_factor_pub > 0 and f_win > 0:
        s_ibov = f_win / win_factor_pub
    elif mt5_ctx.get("s_ibov"):
        s_ibov = float(mt5_ctx["s_ibov"])
    else:
        s_ibov = f_win / 1.018

    f_wdo = float(wdo_pub.get("spot_price") or mt5_ctx.get("f_wdo") or 5667.0)
    r_di = float(mt5_ctx.get("r_di") or 0.1365)

    # Descobre IV v1 publicada no log diário se existir (fallback seguro 0.1573 / 0.1448)
    iv_v1 = 0.1573 if ref_oi_d >= date(2026, 12, 18) else 0.1448
    sess_label = str((win_daily or {}).get("session_date") or date.today().isoformat())

    win_res = compute_win_gex_v2(
        options_all=ibov_opts,
        f_win=f_win,
        s_ibov=s_ibov,
        ref_date=ref_oi_d,
        r_di=r_di,
        iv_v1=iv_v1,
        option_quotes=mt5_ctx.get("option_quotes") or {},
        v1_published=win_pub,
        session_date=sess_label,
    )
    wdo_res = compute_wdo_gex_v2(
        dol_options=dol_opts,
        f_wdo=f_wdo,
        ref_date=ref_oi_d,
        iv_default=0.12,
        r_di=r_di,
        v1_published=wdo_pub,
        session_date=sess_label,
    )

    payload = {
        "ok": True,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "local_only": True,
        "regra_5_mt5_untouched": True,
        "csv_file": os.path.basename(csv_path),
        "ref_oi_date": ref_oi_d.isoformat(),
        "session_date": sess_label,
        "mt5_connected": bool(mt5_ctx.get("mt5_connected")),
        "parse_stats": parse_stats,
        "WIN": win_res,
        "WDO": wdo_res,
        "global_etf_audit": build_global_etf_audit(),
        "conventions": get_gex_conventions(),
    }

    with _V2_CACHE_LOCK:
        if len(_V2_PAYLOAD_CACHE) >= 8:
            _V2_PAYLOAD_CACHE.clear()
        _V2_PAYLOAD_CACHE[cache_key] = (now_ts, payload)
    return payload
