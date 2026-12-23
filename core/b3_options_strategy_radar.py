# -*- coding: utf-8 -*-
"""
core/b3_options_strategy_radar.py
=================================
Radar de Estratégias de Opções B3 (adaptado de 85599/options-strategy-radar).

Cobre os 10 ativos de maior liquidez em opções na B3:
PETR4, VALE3, BOVA11, BBAS3, BBDC4, ITUB4, B3SA3, MGLU3, ABEV3 e CSAN3
(além de qualquer ativo B3 consultado).

Arquitetura de dados em 3 níveis:
  1. MT5_LIVE        — book bid/ask em tempo real via MetaTrader 5 durante o pregão B3
  2. MT5_EOD         — fechamento D1 oficial via MT5 fora do pregão / sem book ativo
  3. B3_EOD_FALLBACK — fallback offline/cloud via Yahoo Finance (.SA) + catálogo/quotes em cache
                       + TradeInformationConsolidatedFile B3 + Black-Scholes teórico se necessário

Posições em aberto (OI, variação D-1 vs D-2, coberto vs descoberto) vêm dos arquivos
oficiais `gex/data/Posi*.csv` baixados da API da B3.
"""

from __future__ import annotations

import csv
import glob
import hashlib
import io
import json
import math
import os
import re
import threading
import time
from contextlib import contextmanager, nullcontext
from functools import lru_cache


@contextmanager
def _acquire_lock_timeout(lock, timeout: float = 2.0):
    """Adquire `lock` com timeout para nunca travar endpoints HTTP se o MT5 estiver anexando."""
    if lock is None:
        yield True
        return
    acquire_fn = getattr(lock, "acquire", None)
    release_fn = getattr(lock, "release", None)
    if callable(acquire_fn) and callable(release_fn):
        try:
            acquired = bool(acquire_fn(timeout=timeout))
        except TypeError:
            acquired = bool(acquire_fn())
        if not acquired:
            yield False
            return
        try:
            yield True
        finally:
            release_fn()
    else:
        with lock:
            yield True
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import requests

try:
    import MetaTrader5 as mt5
except ImportError:  # pragma: no cover
    mt5 = None

from core.config import MT5_PATH

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GEX_DATA_DIR = os.path.join(PROJECT_ROOT, "gex", "data")
DATA_DIR = os.path.join(PROJECT_ROOT, "data")
CATALOG_CACHE_PATH = os.path.join(DATA_DIR, "b3_options_catalog_cache.json")
QUOTES_CACHE_PATH = os.path.join(DATA_DIR, "b3_options_quotes_cache.json")
TRADE_INFO_CACHE_PATH = os.path.join(DATA_DIR, "b3_trade_info_cache.json")
IV_HISTORY_PATH = os.path.join(DATA_DIR, "b3_iv_history_60d.json")
BOVA_SKEW_HISTORY_PATH = os.path.join(DATA_DIR, "b3_bova_skew_history_60d.json")
EQUITY_CURVES_PATH = os.path.join(DATA_DIR, "reports", "b3_options_validated_equity_curves.json")

DEFAULT_SYMBOLS = [
    "PETR4",
    "VALE3",
    "BOVA11",
    "BBAS3",
    "BBDC4",
    "ITUB4",
    "B3SA3",
    "MGLU3",
    "ABEV3",
    "CSAN3",
]
VALIDATED_SETUP_PRIORITY = {
    "BT_BULL_CALL_ITM_15DU": 1,
    "BT_LONG_STRADDLE_35DU": 2,
    "BT_BEAR_PUT_ITM_5DU": 3,
    "BT_BULL_CALL_ATM_5DU": 4,
    "BT_BULL_CALL_OTM_15_35DU": 5,
}
SYMBOL_LIQUIDITY_PRIORITY = {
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
DEFAULT_LOT = 100
SELIC_RATE = float(os.getenv("B3_SELIC_RATE", "0.1475"))
TRADING_DAYS_YEAR = 252.0
BRT = ZoneInfo("America/Sao_Paulo")
SQRT2PI = math.sqrt(2.0 * math.pi)

B3_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Referer": "https://arquivos.b3.com.br/bdi/tabelas?lang=pt-BR",
}
YAHOO_HEADERS = {"User-Agent": B3_HEADERS["User-Agent"]}

_DATE_RE = re.compile(r"(\d{2})-(\d{2})-(\d{4})\.csv$", re.IGNORECASE)


# ─── Matemática & Indicadores ─────────────────────────────────────────────────

def norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def norm_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / SQRT2PI


def _easter_sunday(year: int) -> date:
    """Algoritmo gregoriano de Meeus/Jones/Butcher para o Domingo de Páscoa."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


@lru_cache(maxsize=32)
def b3_national_holidays(year: int) -> frozenset[date]:
    """Feriados nacionais oficiais B3/ANBIMA para o ano informado."""
    easter = _easter_sunday(year)
    hols = {
        date(year, 1, 1),    # Confraternização Universal
        date(year, 4, 21),   # Tiradentes
        date(year, 5, 1),    # Dia do Trabalho
        date(year, 9, 7),    # Independência do Brasil
        date(year, 10, 12),  # Nossa Senhora Aparecida
        date(year, 11, 2),   # Finados
        date(year, 11, 15),  # Proclamação da República
        date(year, 12, 24),  # Véspera de Natal (sem pregão B3)
        date(year, 12, 25),  # Natal
        date(year, 12, 31),  # Véspera de Ano Novo (sem pregão B3)
        easter - timedelta(days=48),  # Carnaval (segunda)
        easter - timedelta(days=47),  # Carnaval (terça)
        easter - timedelta(days=2),   # Sexta-Feira Santa
        easter + timedelta(days=60),  # Corpus Christi
    }
    if year >= 2024:
        hols.add(date(year, 11, 20))  # Dia Nacional de Zumbi e da Consciência Negra
    return frozenset(hols)


def _b3_holiday_iso_list(start_year: int, end_year: int) -> list[str]:
    out: list[str] = []
    for yr in range(min(start_year, end_year), max(start_year, end_year) + 1):
        for dt in b3_national_holidays(yr):
            out.append(dt.isoformat())
    return sorted(out)


def is_b3_business_day(d: date) -> bool:
    """Retorna True se `d` for dia útil de pregão B3 (seg-sex, excluindo feriados nacionais/24-12/31-12)."""
    return d.weekday() < 5 and d not in b3_national_holidays(d.year)


def is_iv_history_recording_window(dt_now: datetime) -> bool:
    """Janela válida para gravar histórico diário de IV/skew (dia útil B3, 11:00–16:00 BRT)."""
    if not is_b3_business_day(dt_now.date()):
        return False
    hm = dt_now.hour * 60 + dt_now.minute
    return (11 * 60) <= hm <= (16 * 60)


def business_days_between(start_dt: date, end_dt: date) -> int:
    if end_dt <= start_dt:
        return 0
    hols = _b3_holiday_iso_list(start_dt.year, end_dt.year)
    return int(np.busday_count(start_dt.isoformat(), end_dt.isoformat(), holidays=hols))


def subtract_business_days(end_dt: date, n: int) -> date:
    """Subtrai `n` dias úteis B3 (segunda a sexta, excluindo feriados nacionais) de `end_dt`."""
    cur = end_dt
    rem = max(0, int(n))
    hol_cache: dict[int, frozenset[date]] = {}
    while rem > 0:
        cur = cur - timedelta(days=1)
        if cur.weekday() < 5:
            hols = hol_cache.get(cur.year)
            if hols is None:
                hols = b3_national_holidays(cur.year)
                hol_cache[cur.year] = hols
            if cur not in hols:
                rem -= 1
    return cur


def bs_greeks(
    spot: float,
    strike: float,
    t_years: float,
    vol_pct: float,
    typ: str,
    r: float = SELIC_RATE,
) -> dict:
    """
    Black-Scholes padrão B3 (base 252 dias úteis, Selic anualizada).
    `vol_pct` em % (ex.: 32.5 para 32,5%).
    Retorna delta, gamma, theta (R$/dia útil), vega (por +1% de IV) e bs_price.
    """
    is_call = str(typ).upper() == "CE"
    if t_years <= 0.0 or vol_pct <= 0.0 or spot <= 0.0 or strike <= 0.0:
        intr = max(spot - strike, 0.0) if is_call else max(strike - spot, 0.0)
        delta = (1.0 if spot > strike else 0.0) if is_call else (-1.0 if spot < strike else 0.0)
        return {"delta": delta, "gamma": 0.0, "theta": 0.0, "vega": 0.0, "bs_price": intr}

    v = vol_pct / 100.0
    sq = math.sqrt(t_years)
    d1 = (math.log(spot / strike) + (r + 0.5 * v * v) * t_years) / (v * sq)
    d2 = d1 - v * sq
    pdf1 = norm_pdf(d1)
    disc = math.exp(-r * t_years)
    gamma = pdf1 / (spot * v * sq)
    vega = spot * pdf1 * sq / 100.0

    if is_call:
        nd1 = norm_cdf(d1)
        nd2 = norm_cdf(d2)
        delta = nd1
        theta = (-spot * pdf1 * v / (2.0 * sq) - r * strike * disc * nd2) / TRADING_DAYS_YEAR
        price = spot * nd1 - strike * disc * nd2
    else:
        n_md1 = norm_cdf(-d1)
        n_md2 = norm_cdf(-d2)
        delta = norm_cdf(d1) - 1.0
        theta = (-spot * pdf1 * v / (2.0 * sq) + r * strike * disc * n_md2) / TRADING_DAYS_YEAR
        price = strike * disc * n_md2 - spot * n_md1

    return {
        "delta": delta,
        "gamma": gamma,
        "theta": theta,
        "vega": vega,
        "bs_price": price,
    }


def implied_vol_bs(
    target_price: float,
    spot: float,
    strike: float,
    t_years: float,
    is_call: bool,
    r: float = SELIC_RATE,
) -> float:
    """
    Inverte Black-Scholes via Newton-Raphson + bisseção híbrida.
    Retorna IV em percentual (ex.: 32.5) ou 0.0 se preço <= intrínseco / inválido.
    """
    if target_price <= 0.0 or spot <= 0.0 or strike <= 0.0 or t_years <= 1e-4:
        return 0.0

    typ = "CE" if is_call else "PE"
    disc = math.exp(-r * t_years)
    intrinsic = max(0.0, (spot - strike * disc) if is_call else (strike * disc - spot))
    if target_price <= intrinsic + 0.004:
        return 0.0

    low_vol, high_vol = 4.0, 200.0
    sigma = 32.0

    for _ in range(18):
        g = bs_greeks(spot, strike, t_years, sigma, typ, r=r)
        diff = g["bs_price"] - target_price
        if abs(diff) < 1e-4:
            return round(sigma, 2)
        if diff > 0:
            high_vol = sigma
        else:
            low_vol = sigma

        vega_1pct = g["vega"]
        if vega_1pct > 1e-5:
            cand = sigma - diff / vega_1pct
            if low_vol < cand < high_vol:
                sigma = cand
            else:
                sigma = 0.5 * (low_vol + high_vol)
        else:
            sigma = 0.5 * (low_vol + high_vol)

    return round(sigma, 2)


def ema(vals: list[float], n: int) -> float | None:
    if len(vals) < n:
        return None
    k = 2.0 / (n + 1.0)
    e = sum(vals[:n]) / n
    for v in vals[n:]:
        e = v * k + e * (1.0 - k)
    return e


def rsi(vals: list[float], n: int = 14) -> float | None:
    if len(vals) < n + 1:
        return None
    gains = 0.0
    losses = 0.0
    for i in range(1, n + 1):
        d = vals[i] - vals[i - 1]
        gains += max(d, 0.0)
        losses += max(-d, 0.0)
    ag, al = gains / n, losses / n
    for i in range(n + 1, len(vals)):
        d = vals[i] - vals[i - 1]
        ag = (ag * (n - 1) + max(d, 0.0)) / n
        al = (al * (n - 1) + max(-d, 0.0)) / n
    if al == 0:
        return 100.0
    return 100.0 - 100.0 / (1.0 + ag / al)


def realized_vol_pct(closes: list[float], window: int = 20) -> float:
    if len(closes) < 5:
        return 30.0
    sl = closes[-(window + 1):]
    rets = [math.log(sl[i] / sl[i - 1]) for i in range(1, len(sl)) if sl[i - 1] > 0 and sl[i] > 0]
    if len(rets) < 3:
        return 30.0
    mu = sum(rets) / len(rets)
    var = sum((r - mu) ** 2 for r in rets) / max(len(rets) - 1, 1)
    rv = math.sqrt(var * TRADING_DAYS_YEAR) * 100.0
    return max(12.0, min(95.0, round(rv, 2)))


def is_monthly_expiry(exp_dt: date) -> bool:
    """3ª sexta-feira do mês na B3 (dia 15..21), ou quinta 14..20 se a 3ª sexta for feriado."""
    if exp_dt.weekday() == 4 and 15 <= exp_dt.day <= 21:
        return True
    if exp_dt.weekday() == 3 and 14 <= exp_dt.day <= 20:
        return True
    return False


def expiry_kind_label(exp_dt: date) -> str:
    return "Mensal" if is_monthly_expiry(exp_dt) else "Semanal"


def is_b3_live_hours(now_brt: datetime | None = None) -> bool:
    dt = now_brt or datetime.now(BRT)
    if dt.weekday() >= 5 or dt.date() in b3_national_holidays(dt.year):
        return False
    hm = dt.hour * 60 + dt.minute
    return (9 * 60 + 55) <= hm <= (18 * 60 + 5)


def _decode_mt5_tick_brt(tick_ts: int | float | None) -> datetime | None:
    """
    No servidor XP MT5 B3, `tick.time` armazena o horário local de Brasília
    em formato epoch-UTC (wall-clock BRT lido como UTC).
    Retorna datetime naive em horário BRT para comparação segura com `datetime.now(BRT)`.
    """
    try:
        ts = int(tick_ts or 0)
    except (TypeError, ValueError):
        return None
    if ts <= 0:
        return None
    return datetime.fromtimestamp(ts, tz=timezone.utc).replace(tzinfo=None)


def _compute_book_audit(
    legs: list[dict],
    data_source: str,
    unit: str = "DEBIT",
    max_spread_pct: float = 15.0,
) -> dict:
    """Avalia liquidez real de book nas 2 pontas e custo efetivo de spread de uma estrutura."""
    if not legs:
        return {
            "book_status": "SEM_BOOK",
            "book_executable": False,
            "book_reason": "Estrutura sem pernas montadas",
            "net_exec": 0.0,
            "net_mid": 0.0,
            "spread_cost_unit": 0.0,
            "max_leg_spread_pct": None,
            "slippage_vs_mid_pct": None,
        }

    raw_exec = sum(float(l.get("price") or 0.0) * (1.0 if l.get("action") == "SELL" else -1.0) for l in legs)
    raw_mid = sum(float(l.get("mid") or l.get("price") or 0.0) * (1.0 if l.get("action") == "SELL" else -1.0) for l in legs)
    net_exec = round(max(raw_exec, 0.01) if unit == "CREDIT" else max(-raw_exec, 0.01), 2)
    net_mid = round(max(raw_mid, 0.01) if unit == "CREDIT" else max(-raw_mid, 0.01), 2)

    spread_cost = 0.0
    valid_spreads: list[float] = []
    non_live_tickers: list[str] = []
    for l in legs:
        qs = l.get("quote_status")
        b = float(l.get("bid") or 0.0)
        a = float(l.get("ask") or 0.0)
        if b > 0.0 and a >= b:
            spread_cost += max(0.0, a - b)
        sp = l.get("spread_pct")
        if sp is not None:
            valid_spreads.append(float(sp))
        if qs != "LIVE_BOOK":
            non_live_tickers.append(str(l.get("ticker") or "?"))

    max_leg_spread = round(max(valid_spreads), 1) if valid_spreads else None
    slippage_pct = round((abs(net_exec - net_mid) / max(net_mid, 0.01)) * 100.0, 2) if net_mid > 0 else None

    if data_source != "MT5_LIVE":
        book_status = "EOD_REF"
        book_executable = False
        book_reason = "Mercado fechado / referência EOD B3 (confirmar book na abertura)"
    elif non_live_tickers:
        book_status = "SEM_BOOK"
        book_executable = False
        book_reason = f"Sem book 2 pontas vivo em {', '.join(non_live_tickers[:3])}"
    elif max_leg_spread is not None and max_leg_spread > max_spread_pct:
        book_status = "SPREAD_LARGO"
        book_executable = False
        book_reason = f"Spread máximo {max_leg_spread:.1f}% > {max_spread_pct:.0f}%"
    else:
        book_status = "BOOK_OK"
        book_executable = True
        sp_txt = f"{max_leg_spread:.1f}%" if max_leg_spread is not None else "0.0%"
        book_reason = f"Book 2 pontas ativo (spread máx {sp_txt})"

    return {
        "book_status": book_status,
        "book_executable": book_executable,
        "book_reason": book_reason,
        "net_exec": net_exec,
        "net_mid": net_mid,
        "spread_cost_unit": round(spread_cost, 4),
        "max_leg_spread_pct": max_leg_spread,
        "slippage_vs_mid_pct": slippage_pct,
    }


def build_label(oi: float, chg: float, pct: float) -> str:
    if abs(chg) < max(0.02 * oi, 100.0):
        return "—"
    if chg > 0:
        return "Long Buildup" if pct >= 0 else "Short Buildup"
    return "Short Covering" if pct >= 0 else "Long Unwinding"


# ─── Helpers de Disco / JSON ──────────────────────────────────────────────────

def _read_json(path: str) -> dict:
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_json(path: str, payload: dict) -> None:
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f"{path}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except Exception:
        pass


def _to_float_br(val) -> float:
    if val is None:
        return 0.0
    if isinstance(val, (int, float)):
        return 0.0 if math.isnan(float(val)) else float(val)
    s = str(val).strip()
    if not s or s == "-":
        return 0.0
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return 0.0


# ─── Motor Principal ──────────────────────────────────────────────────────────

class B3OptionsStrategyRadar:
    def __init__(self):
        self._lock = threading.Lock()
        self._oi_lock = threading.Lock()
        self._oi_sig: tuple | None = None
        self._oi_cache: dict = {}
        self._cache: dict[str, tuple[float, dict]] = {}
        self._screener_cache: tuple[float, dict] | None = None
        self._quotes_cache: dict[str, tuple[float, dict]] = {}
        self._win_ctx_cache: tuple[float, dict] | None = None
        self._equity_curves_cache: tuple[float, dict] | None = None
        self._disk_lock = threading.Lock()

    # ── Open Interest B3 (gex/data/Posi*.csv) ────────────────────────────────
    def _find_latest_oi_files(self) -> list[tuple[date, str]]:
        pattern = os.path.join(GEX_DATA_DIR, "Posi*.csv")
        found: list[tuple[date, str]] = []
        for path in glob.glob(pattern):
            m = _DATE_RE.search(os.path.basename(path))
            if not m:
                continue
            d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
            try:
                dt = date(y, mo, d)
                found.append((dt, path))
            except ValueError:
                continue
        found.sort(key=lambda x: x[0], reverse=True)
        return found

    @staticmethod
    def _parse_oi_csv(path: str) -> dict[str, dict]:
        usecols = [
            "Instrumento financeiro",
            "Ativo",
            "Segmento",
            "Quantidade coberta",
            "Quantidade descoberta",
            "Total de posições",
        ]
        try:
            df = pd.read_csv(
                path,
                sep=";",
                skiprows=2,
                encoding="latin1",
                usecols=usecols,
                low_memory=False,
            )
        except Exception:
            return {}

        df = df[df["Segmento"].isin(["EQUITY CALL", "EQUITY PUT"])].copy()
        if df.empty:
            return {}

        df["oi"] = pd.to_numeric(df["Total de posições"], errors="coerce").fillna(0.0)
        df["cov"] = pd.to_numeric(df["Quantidade coberta"], errors="coerce").fillna(0.0)
        df["uncov"] = pd.to_numeric(df["Quantidade descoberta"], errors="coerce").fillna(0.0)

        out: dict[str, dict] = {}
        for row in df.itertuples(index=False):
            tk = str(row[0]).strip().upper()
            ativo = str(row[1]).strip().upper()
            seg = str(row[2]).strip().upper()
            if not tk:
                continue
            out[tk] = {
                "ativo": ativo,
                "typ": "CE" if "CALL" in seg else "PE",
                "oi": float(row.oi),
                "cov": float(row.cov),
                "uncov": float(row.uncov),
            }
        return out

    def _load_b3_oi_maps(self) -> dict:
        files = self._find_latest_oi_files()
        if not files:
            return {"by_ticker": {}, "by_prefix": {}, "oi_date": None, "oi_prev_date": None}

        top2 = files[:2]
        sig = tuple((p, os.path.getmtime(p)) for _, p in top2)
        with self._oi_lock:
            if self._oi_sig == sig and self._oi_cache:
                return self._oi_cache

        cur_dt, cur_path = top2[0]
        cur_map = self._parse_oi_csv(cur_path)
        prev_dt, prev_map = (top2[1][0], self._parse_oi_csv(top2[1][1])) if len(top2) > 1 else (None, {})

        by_ticker: dict[str, dict] = {}
        by_prefix: dict[str, dict[str, dict]] = {}
        for tk, info in cur_map.items():
            prev_oi = prev_map.get(tk, {}).get("oi", info["oi"])
            rec = {
                "ativo": info["ativo"],
                "typ": info["typ"],
                "oi": info["oi"],
                "oi_covered": info["cov"],
                "oi_uncovered": info["uncov"],
                "oi_chg": info["oi"] - prev_oi,
            }
            by_ticker[tk] = rec
            by_prefix.setdefault(info["ativo"], {})[tk] = rec

        result = {
            "by_ticker": by_ticker,
            "by_prefix": by_prefix,
            "oi_date": cur_dt.isoformat(),
            "oi_prev_date": prev_dt.isoformat() if prev_dt else None,
        }
        with self._oi_lock:
            self._oi_sig = sig
            self._oi_cache = result
        return result

    # ── MT5 Helpers ──────────────────────────────────────────────────────────
    @staticmethod
    def _ensure_mt5(allow_init: bool = True) -> bool:
        if mt5 is None:
            return False
        if mt5.terminal_info() is not None:
            return True
        if not allow_init:
            return False
        if MT5_PATH and os.path.exists(MT5_PATH):
            if mt5.initialize(MT5_PATH):
                return True
        return bool(mt5.initialize())

    @staticmethod
    def _mt5_spot_and_history(symbol: str) -> tuple[float, list[float], bool]:
        mt5.symbol_select(symbol, True)
        rates = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_D1, 0, 140)
        closes: list[float] = []
        if rates is not None and len(rates) > 0:
            closes = [float(r["close"]) for r in rates if float(r["close"]) > 0]
        d1_close = closes[-1] if closes else 0.0

        now_brt = datetime.now(BRT)
        live_hours = is_b3_live_hours(now_brt)
        tick = mt5.symbol_info_tick(symbol)
        is_live_spot = False
        spot = d1_close

        if live_hours and tick is not None and float(getattr(tick, "last", 0.0) or 0.0) > 0:
            tick_dt = _decode_mt5_tick_brt(getattr(tick, "time", 0))
            if tick_dt is not None and tick_dt.date() == now_brt.date():
                spot = float(tick.last)
                is_live_spot = True

        if spot <= 0.0:
            raise RuntimeError(f"Cotação indisponível no MT5 para {symbol}")

        if is_live_spot and closes:
            if abs(closes[-1] - spot) / max(spot, 1e-6) < 0.001:
                closes_live = closes
            else:
                closes_live = closes + [spot]
        else:
            closes_live = closes if closes else [spot]

        return spot, closes_live, is_live_spot

    @staticmethod
    def _fetch_mt5_book_top(tickers: list[str]) -> dict[str, dict]:
        """Lê topo do book (bid/ask e lotes) no MT5 em lotes pequenos com polling rápido."""
        if mt5 is None or not tickers:
            return {}
        unique_tks: list[str] = []
        seen: set[str] = set()
        for t in tickers:
            tk = str(t or "").strip().upper()
            if tk and tk not in seen:
                seen.add(tk)
                unique_tks.append(tk)
            if len(unique_tks) >= 24:
                break
        if not unique_tks:
            return {}

        out: dict[str, dict] = {}
        buy_tp = getattr(mt5, "BOOK_TYPE_BUY", 2)
        sell_tp = getattr(mt5, "BOOK_TYPE_SELL", 1)
        batch_size = 6

        for i in range(0, len(unique_tks), batch_size):
            batch = unique_tks[i : i + batch_size]
            added: list[str] = []
            try:
                for tk in batch:
                    try:
                        mt5.symbol_select(tk, True)
                        if mt5.market_book_add(tk):
                            added.append(tk)
                    except Exception:
                        continue
                if not added:
                    continue

                raw_entries: dict[str, list] = {tk: [] for tk in added}
                pending = list(added)
                for sleep_sec in (0.12, 0.10, 0.10, 0.10):
                    if not pending:
                        break
                    time.sleep(sleep_sec)
                    next_pending: list[str] = []
                    for tk in pending:
                        try:
                            entries = list(mt5.market_book_get(tk) or [])
                        except Exception:
                            entries = []
                        if entries:
                            raw_entries[tk] = entries
                        else:
                            next_pending.append(tk)
                    pending = next_pending

                for tk in added:
                    try:
                        entries = raw_entries.get(tk) or []
                        bids = [
                            e for e in entries
                            if int(getattr(e, "type", -1)) == buy_tp and float(getattr(e, "price", 0.0) or 0.0) > 0
                        ]
                        asks = [
                            e for e in entries
                            if int(getattr(e, "type", -1)) == sell_tp and float(getattr(e, "price", 0.0) or 0.0) > 0
                        ]
                        best_bid = max(bids, key=lambda x: float(x.price)) if bids else None
                        best_ask = min(asks, key=lambda x: float(x.price)) if asks else None
                        out[tk] = {
                            "bid": round(float(best_bid.price), 4) if best_bid else 0.0,
                            "ask": round(float(best_ask.price), 4) if best_ask else 0.0,
                            "bid_qty": int(getattr(best_bid, "volume", 0) or 0) if best_bid else 0,
                            "ask_qty": int(getattr(best_ask, "volume", 0) or 0) if best_ask else 0,
                            "bid_levels": len(bids),
                            "ask_levels": len(asks),
                            "has_book": bool(len(entries) > 0),
                        }
                    except Exception:
                        continue
            finally:
                for tk in added:
                    try:
                        mt5.market_book_release(tk)
                    except Exception:
                        pass
        return out

    def _update_catalog_cache(self, symbol: str, catalog_rows: list[dict]) -> None:
        if not catalog_rows:
            return
        # PERF (auditoria 22/12): o catálogo quase não muda no pregão; só regrava o JSON
        # (~1,7 MB, dentro do lock do MT5) quando a lista de contratos do ativo mudou.
        digest = hashlib.sha1(
            json.dumps(catalog_rows, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
        ).hexdigest()
        seen = getattr(self, "_catalog_digest", None)
        if seen is None:
            seen = self._catalog_digest = {}
        if seen.get(symbol) == digest:
            return
        with self._disk_lock:
            cache = _read_json(CATALOG_CACHE_PATH)
            cache[symbol] = catalog_rows
            cache["_updated_at"] = datetime.now(BRT).isoformat()
            _write_json(CATALOG_CACHE_PATH, cache)
        seen[symbol] = digest

    def _update_quotes_cache(self, symbol: str, quotes_by_ticker: dict[str, dict]) -> None:
        if not quotes_by_ticker:
            return
        with self._disk_lock:
            cache = _read_json(QUOTES_CACHE_PATH)
            sym_box = cache.get(symbol)
            if not isinstance(sym_box, dict):
                sym_box = {}
            sym_box.update(quotes_by_ticker)
            cache[symbol] = sym_box
            cache["_updated_at"] = datetime.now(BRT).isoformat()
            _write_json(QUOTES_CACHE_PATH, cache)

    def _fetch_mt5_chain(
        self,
        symbol: str,
        expiry: str | None,
        lite: bool,
        oi_data: dict,
        mt5_lock=None,
    ) -> dict:
        with _acquire_lock_timeout(mt5_lock, timeout=2.0) as ok_lock:
            if not ok_lock:
                raise RuntimeError("MT5 ocupado")
            if not self._ensure_mt5(allow_init=(mt5_lock is None)):
                raise RuntimeError("MT5 indisponível")

            spot, closes, is_live_spot = self._mt5_spot_and_history(symbol)
            prefix = symbol[:4]
            raw_syms = mt5.symbols_get(f"{prefix}*") or []
            today_brt = datetime.now(BRT).date()
            today_start_utc = int(
                datetime(today_brt.year, today_brt.month, today_brt.day, tzinfo=timezone.utc).timestamp()
            )

            contracts: list[dict] = []
            sym_meta_map: dict[str, dict] = {}
            for s in raw_syms:
                if str(getattr(s, "basis", "")).upper() != symbol:
                    continue
                strike = float(getattr(s, "option_strike", 0.0) or 0.0)
                exp_ts = int(getattr(s, "expiration_time", 0) or 0)
                if strike <= 0.0 or exp_ts < today_start_utc:
                    continue
                exp_dt = datetime.fromtimestamp(exp_ts, tz=timezone.utc).date()
                if exp_dt < today_brt:
                    continue
                typ = "CE" if int(getattr(s, "option_right", 0)) == 0 else "PE"
                american = int(getattr(s, "option_mode", 0)) == 1
                tk_name = str(s.name).upper()
                contracts.append(
                    {
                        "ticker": tk_name,
                        "strike": round(strike, 4),
                        "type": typ,
                        "american": american,
                        "expiry": exp_dt.isoformat(),
                    }
                )
                sym_meta_map[tk_name] = {
                    "selected": bool(getattr(s, "select", False)),
                    "last": float(getattr(s, "last", 0.0) or 0.0),
                    "session_close": float(getattr(s, "session_close", 0.0) or 0.0),
                    "volume": int(
                        getattr(s, "session_volume", 0)
                        or getattr(s, "volume_real", 0)
                        or getattr(s, "session_deals", 0)
                        or 0
                    ),
                }

            if not contracts:
                raise RuntimeError(f"Nenhuma opção ativa encontrada no MT5 para {symbol}")

            self._update_catalog_cache(symbol, contracts)

            exp_dates = sorted({c["expiry"] for c in contracts})
            near = expiry if expiry in exp_dates else exp_dates[0]
            near_dt = date.fromisoformat(near)
            dte_cal = max((near_dt - today_brt).days, 0)
            bdays = business_days_between(today_brt, near_dt)
            t_years = max(bdays, 0.5) / TRADING_DAYS_YEAR

            oi_prefix_map = oi_data.get("by_prefix", {}).get(prefix, {})

            def select_contracts_for_exp(exp_iso: str, max_count: int = (80 if lite else 110)) -> list[dict]:
                cands = [c for c in contracts if c["expiry"] == exp_iso]
                if len(cands) <= max_count:
                    return cands
                # Prioriza strikes dentro de ±22% do spot e também os de maior OI B3
                scored = []
                for c in cands:
                    dist_pct = abs(c["strike"] - spot) / max(spot, 1e-6)
                    oi_val = oi_prefix_map.get(c["ticker"], {}).get("oi", 0.0)
                    in_band = 0 if dist_pct <= 0.22 else 1
                    scored.append((in_band, dist_pct, -oi_val, c))
                scored.sort(key=lambda x: (x[0], x[1], x[2]))
                return [x[3] for x in scored[:max_count]]

            now_brt_dt = datetime.now(BRT)
            now_brt_naive = now_brt_dt.replace(tzinfo=None)
            live_hours = is_b3_live_hours(now_brt_dt)
            quote_cache_batch: dict[str, dict] = {}
            qcache_raw = _read_json(QUOTES_CACHE_PATH)
            qcache_sym = qcache_raw.get(symbol, {}) if isinstance(qcache_raw, dict) else {}
            if not isinstance(qcache_sym, dict):
                qcache_sym = {}
            live_book_hits = 0
            priced_hits = 0

            def build_grid(exp_iso: str, t_yr: float) -> dict[float, dict]:
                nonlocal live_book_hits, priced_hits
                selected = select_contracts_for_exp(exp_iso)
                grid: dict[float, dict] = {}
                candidates_by_key: dict[tuple[float, str], list[dict]] = {}

                for c in selected:
                    tk = c["ticker"]
                    smeta = sym_meta_map.get(tk, {})
                    if live_hours and not smeta.get("selected"):
                        mt5.symbol_select(tk, True)
                        smeta["selected"] = True
                    tick = mt5.symbol_info_tick(tk)
                    if tick is None and not smeta.get("selected"):
                        mt5.symbol_select(tk, True)
                        smeta["selected"] = True
                        tick = mt5.symbol_info_tick(tk)

                    s_last = float(smeta.get("last") or 0.0)
                    s_close = float(smeta.get("session_close") or 0.0)
                    if s_last <= 0.0 and s_close <= 0.0:
                        info_now = mt5.symbol_info(tk)
                        if info_now is not None:
                            s_last = float(getattr(info_now, "last", 0.0) or 0.0)
                            s_close = float(getattr(info_now, "session_close", 0.0) or 0.0)
                            if int(smeta.get("volume") or 0) <= 0:
                                smeta["volume"] = int(
                                    getattr(info_now, "session_volume", 0)
                                    or getattr(info_now, "volume_real", 0)
                                    or getattr(info_now, "session_deals", 0)
                                    or 0
                                )

                    q_entry = qcache_sym.get(tk)
                    cached_last = float(q_entry.get("last") or 0.0) if isinstance(q_entry, dict) else 0.0
                    d1_close = s_last if s_last > 0.0 else (s_close if s_close > 0.0 else cached_last)
                    prev_close = s_close if s_close > 0.0 else d1_close

                    tick_dt = _decode_mt5_tick_brt(getattr(tick, "time", 0)) if tick is not None else None
                    is_today = bool(tick_dt is not None and tick_dt.date() == today_brt)
                    tick_age_sec = max(0, int((now_brt_naive - tick_dt).total_seconds())) if is_today else None
                    tick_time_str = (
                        tick_dt.strftime("%H:%M:%S")
                        if is_today
                        else (tick_dt.strftime("%Y-%m-%d %H:%M") if tick_dt is not None else None)
                    )

                    bid = ask = last = mid_px = 0.0
                    quote_status = "NONE"
                    is_live_q = False
                    spread_pct: float | None = None

                    if live_hours and tick is not None and is_today:
                        tb = float(getattr(tick, "bid", 0.0) or 0.0)
                        ta = float(getattr(tick, "ask", 0.0) or 0.0)
                        tl = float(getattr(tick, "last", 0.0) or 0.0)
                        if tb > 0.0 and ta > 0.0 and ta >= tb:
                            bid, ask = tb, ta
                            mid_px = round((tb + ta) / 2.0, 4)
                            last = tl if tl > 0.0 else mid_px
                            quote_status = "LIVE_BOOK"
                            is_live_q = True
                            spread_pct = round(((ta - tb) / mid_px) * 100.0, 1) if mid_px > 0 else None
                        elif tl > 0.0:
                            bid = tb if tb > 0.0 else 0.0
                            ask = ta if ta > 0.0 else 0.0
                            last = tl
                            mid_px = tl
                            quote_status = "LAST_ONLY"
                        elif d1_close > 0.0:
                            last = mid_px = d1_close
                            quote_status = "EOD_STALE"
                    else:
                        hist_tl = float(getattr(tick, "last", 0.0) or 0.0) if tick is not None else 0.0
                        ref_px = d1_close if d1_close > 0.0 else hist_tl
                        if ref_px > 0.0:
                            last = mid_px = ref_px
                            quote_status = "EOD_STALE"

                    if is_today and last > 0.0 and prev_close > 0.0:
                        pct_chg = ((last / prev_close) - 1.0) * 100.0
                    elif prev_close > 0.0 and d1_close > 0.0:
                        pct_chg = ((d1_close / prev_close) - 1.0) * 100.0
                    else:
                        pct_chg = 0.0

                    iv = implied_vol_bs(mid_px, spot, c["strike"], t_yr, c["type"] == "CE") if mid_px > 0 else 0.0

                    oi_rec = oi_prefix_map.get(tk, {})
                    oi_val = float(oi_rec.get("oi", 0.0))
                    vol_d1 = int(smeta.get("volume") or 0)
                    if vol_d1 <= 0 and tick is not None:
                        vol_d1 = int(getattr(tick, "volume_real", 0) or getattr(tick, "volume", 0) or 0)

                    side_obj = {
                        "ticker": tk,
                        "strike": c["strike"],
                        "type": c["type"],
                        "american": c["american"],
                        "buyPrice1": round(bid, 2) if bid > 0 else 0.0,
                        "sellPrice1": round(ask, 2) if ask > 0 else 0.0,
                        "lastPrice": round(last, 2) if last > 0 else 0.0,
                        "midPrice": round(mid_px, 2) if mid_px > 0 else 0.0,
                        "spread_pct": spread_pct,
                        "quote_status": quote_status,
                        "tick_time": tick_time_str,
                        "tick_age_sec": tick_age_sec,
                        "bid_qty": 0,
                        "ask_qty": 0,
                        "impliedVolatility": iv,
                        "openInterest": oi_val,
                        "changeinOpenInterest": float(oi_rec.get("oi_chg", 0.0)),
                        "oiCovered": float(oi_rec.get("oi_covered", 0.0)),
                        "oiUncovered": float(oi_rec.get("oi_uncovered", 0.0)),
                        "PChange": round(pct_chg, 2),
                        "volume": vol_d1,
                        "is_live": is_live_q,
                    }
                    if mid_px > 0:
                        priced_hits += 1
                        if quote_status == "LIVE_BOOK":
                            live_book_hits += 1
                        quote_cache_batch[tk] = {
                            "bid": side_obj["buyPrice1"],
                            "ask": side_obj["sellPrice1"],
                            "last": side_obj["lastPrice"],
                            "pct": side_obj["PChange"],
                            "iv": iv,
                            "quote_status": quote_status,
                            "date": today_brt.isoformat(),
                        }

                    candidates_by_key.setdefault((c["strike"], c["type"]), []).append(side_obj)

                for (k, typ), items in candidates_by_key.items():
                    items.sort(
                        key=lambda x: (
                            2 if x["quote_status"] == "LIVE_BOOK" else (1 if x["midPrice"] > 0 else 0),
                            x["openInterest"],
                            x["volume"],
                        ),
                        reverse=True,
                    )
                    best = items[0]
                    slot = grid.setdefault(k, {"ce": {}, "pe": {}})
                    slot["ce" if typ == "CE" else "pe"] = best
                return grid

            grid = build_grid(near, t_years)

            # Estrutura a termo: próximo vencimento mensal com >= 10 dias úteis
            term_iv = None
            if not lite:
                monthly_cands = []
                for e in exp_dates:
                    if e == near:
                        continue
                    edt = date.fromisoformat(e)
                    b_m = business_days_between(today_brt, edt)
                    if is_monthly_expiry(edt) and b_m >= 10:
                        monthly_cands.append((e, b_m))
                if not monthly_cands:
                    for e in exp_dates:
                        if e == near:
                            continue
                        edt = date.fromisoformat(e)
                        b_m = business_days_between(today_brt, edt)
                        if b_m > bdays + 5:
                            monthly_cands.append((e, b_m))
                            break
                if monthly_cands:
                    mo_iso, mo_bd = monthly_cands[0]
                    gm = build_grid(mo_iso, max(mo_bd, 1) / TRADING_DAYS_YEAR)
                    ms = sorted(gm)
                    if ms:
                        atm_m = min(ms, key=lambda x: abs(x - spot))
                        iv_c = gm[atm_m]["ce"].get("impliedVolatility", 0.0)
                        iv_p = gm[atm_m]["pe"].get("impliedVolatility", 0.0)
                        vals = [v for v in (iv_c, iv_p) if v > 0]
                        if vals:
                            term_iv = round(sum(vals) / len(vals), 2)

            self._update_quotes_cache(symbol, quote_cache_batch)

            data_source = (
                "MT5_LIVE"
                if (is_live_spot and live_book_hits >= 1)
                else "MT5_EOD"
            )

            return {
                "symbol": symbol,
                "spot": spot,
                "closes": closes,
                "exp_dates": exp_dates,
                "near": near,
                "dte_cal": dte_cal,
                "bdays": bdays,
                "t_years": t_years,
                "grid": grid,
                "term_iv": term_iv,
                "data_source": data_source,
                "timestamp": datetime.now(BRT).strftime("%d/%m/%Y %H:%M:%S BRT"),
            }

    # ── Fallback Offline / B3 EOD ────────────────────────────────────────────
    @staticmethod
    def _yahoo_closes(symbol: str) -> list[float]:
        ys = f"{symbol}.SA"
        r = requests.get(
            f"https://query1.finance.yahoo.com/v8/finance/chart/{ys}",
            params={"range": "6mo", "interval": "1d"},
            headers=YAHOO_HEADERS,
            timeout=15,
        )
        r.raise_for_status()
        res = r.json()["chart"]["result"][0]
        closes = [float(c) for c in res["indicators"]["quote"][0]["close"] if c is not None and c > 0]
        return closes

    @staticmethod
    def _latest_b3_workday() -> str | None:
        try:
            r = requests.get("https://arquivos.b3.com.br/bdi/table/workday?", headers=B3_HEADERS, timeout=8)
            if r.status_code == 200:
                return r.json().strip('"').split("T")[0]
        except Exception:
            pass
        return None

    def _load_b3_trade_info(self, tickers_needed: set[str]) -> dict[str, dict]:
        if not tickers_needed:
            return {}
        wd = self._latest_b3_workday()
        cache = _read_json(TRADE_INFO_CACHE_PATH)
        if wd and cache.get("date") == wd and isinstance(cache.get("quotes"), dict):
            existing = cache["quotes"]
            if all(t in existing for t in list(tickers_needed)[:10]):
                return existing

        if not wd:
            return cache.get("quotes", {}) if isinstance(cache.get("quotes"), dict) else {}

        try:
            r1 = requests.get(
                "https://arquivos.b3.com.br/api/download/requestname",
                params={"fileName": "TradeInformationConsolidatedFile", "date": wd},
                headers=B3_HEADERS,
                timeout=15,
            )
            if r1.status_code != 200:
                return cache.get("quotes", {})
            tok = (r1.json() or {}).get("token")
            if not tok:
                return cache.get("quotes", {})
            r2 = requests.get(
                "https://arquivos.b3.com.br/api/download/",
                params={"token": tok},
                headers=B3_HEADERS,
                timeout=35,
            )
            if r2.status_code != 200:
                return cache.get("quotes", {})
            lines = r2.content.decode("latin1", errors="ignore").splitlines()
            hdr_idx = None
            for i, ln in enumerate(lines[:6]):
                if "TckrSymb" in ln and "LastPric" in ln:
                    hdr_idx = i
                    break
            if hdr_idx is None:
                return cache.get("quotes", {})

            quotes: dict[str, dict] = dict(cache.get("quotes") or {})
            reader = csv.DictReader(io.StringIO("\n".join(lines[hdr_idx:])), delimiter=";")
            for rec in reader:
                tk = (rec.get("TckrSymb") or "").strip().upper()
                seg = (rec.get("SgmtNm") or "").strip().upper()
                if "OPTION" not in seg and "CALL" not in seg and "PUT" not in seg:
                    continue
                px = _to_float_br(rec.get("LastPric")) or _to_float_br(rec.get("RefPric")) or _to_float_br(rec.get("TradAvrgPric"))
                if px <= 0:
                    continue
                quotes[tk] = {
                    "last": px,
                    "pct": _to_float_br(rec.get("OscnPctg")),
                    "volume": int(_to_float_br(rec.get("FinInstrmQty"))),
                }
            with self._disk_lock:
                _write_json(TRADE_INFO_CACHE_PATH, {"date": wd, "quotes": quotes})
            return quotes
        except Exception:
            return cache.get("quotes", {}) if isinstance(cache.get("quotes"), dict) else {}

    def _fetch_b3_instruments_fallback(self, symbol: str) -> list[dict]:
        """Tenta baixar catálogo InstrumentsConsolidatedFile da B3 se não houver cache local."""
        today = datetime.now(BRT).date()
        for delta in range(0, 6):
            d_iso = (today - timedelta(days=delta)).isoformat()
            try:
                r1 = requests.get(
                    "https://arquivos.b3.com.br/api/download/requestname",
                    params={"fileName": "InstrumentsConsolidatedFile", "date": d_iso},
                    headers=B3_HEADERS,
                    timeout=12,
                )
                if r1.status_code != 200:
                    continue
                tok = (r1.json() or {}).get("token")
                if not tok:
                    continue
                r2 = requests.get(
                    "https://arquivos.b3.com.br/api/download/",
                    params={"token": tok},
                    headers=B3_HEADERS,
                    timeout=45,
                )
                if r2.status_code != 200 or len(r2.content) < 10000:
                    continue
                lines = r2.content.decode("latin1", errors="ignore").splitlines()
                hdr_idx = None
                for i, ln in enumerate(lines[:10]):
                    if "TckrSymb" in ln and "ExrcPric" in ln:
                        hdr_idx = i
                        break
                if hdr_idx is None:
                    continue
                pfx = symbol[:4]
                rows = []
                reader = csv.DictReader(io.StringIO("\n".join(lines[hdr_idx:])), delimiter=";")
                for rec in reader:
                    tk = (rec.get("TckrSymb") or "").strip().upper()
                    cat = (rec.get("SctyCtgyNm") or "").strip().upper()
                    if not tk.startswith(pfx) or "OPTION ON EQUIT" not in cat:
                        continue
                    strike = _to_float_br(rec.get("ExrcPric"))
                    exp_dt = (rec.get("XprtnDt") or "").strip()[:10]
                    opt_tp = (rec.get("OptnTp") or "").strip().upper()
                    typ = "CE" if opt_tp == "CALL" else ("PE" if opt_tp == "PUT" else "")
                    style = (rec.get("OptnStyle") or "").strip().upper()
                    if strike > 0 and exp_dt and typ:
                        rows.append(
                            {
                                "ticker": tk,
                                "strike": strike,
                                "type": typ,
                                "american": "AMER" in style,
                                "expiry": exp_dt,
                            }
                        )
                if rows:
                    self._update_catalog_cache(symbol, rows)
                    return rows
            except Exception:
                continue
        return []

    def _fetch_eod_fallback_chain(
        self,
        symbol: str,
        expiry: str | None,
        lite: bool,
        oi_data: dict,
    ) -> dict:
        closes: list[float] = []
        try:
            closes = self._yahoo_closes(symbol)
        except Exception:
            closes = []

        if not closes:
            raise RuntimeError(f"Fallback EOD indisponível: sem histórico de preços para {symbol}")

        spot = closes[-1]
        today_brt = datetime.now(BRT).date()
        cat_cache = _read_json(CATALOG_CACHE_PATH)
        contracts = cat_cache.get(symbol) if isinstance(cat_cache.get(symbol), list) else []
        contracts = [c for c in contracts if c.get("expiry", "") >= today_brt.isoformat()]
        if not contracts:
            contracts = self._fetch_b3_instruments_fallback(symbol)
            contracts = [c for c in contracts if c.get("expiry", "") >= today_brt.isoformat()]

        if not contracts:
            raise RuntimeError(f"Sem catálogo de opções em cache ou B3 para {symbol}")

        exp_dates = sorted({c["expiry"] for c in contracts})
        near = expiry if expiry in exp_dates else exp_dates[0]
        near_dt = date.fromisoformat(near)
        dte_cal = max((near_dt - today_brt).days, 0)
        bdays = business_days_between(today_brt, near_dt)
        t_years = max(bdays, 0.5) / TRADING_DAYS_YEAR

        prefix = symbol[:4]
        oi_prefix_map = oi_data.get("by_prefix", {}).get(prefix, {})
        quotes_cache = _read_json(QUOTES_CACHE_PATH).get(symbol, {})
        if not isinstance(quotes_cache, dict):
            quotes_cache = {}

        needed_tickers = {
            c["ticker"]
            for c in contracts
            if c["expiry"] == near and abs(c["strike"] - spot) / max(spot, 1e-6) <= 0.25
        }
        b3_trade = self._load_b3_trade_info(needed_tickers) if not lite else {}
        rv = realized_vol_pct(closes, 20)

        def build_eod_grid(exp_iso: str, t_yr: float) -> dict[float, dict]:
            cands = [
                c
                for c in contracts
                if c["expiry"] == exp_iso and abs(c["strike"] - spot) / max(spot, 1e-6) <= 0.25
            ]
            if len(cands) < 10:
                cands = sorted(
                    [c for c in contracts if c["expiry"] == exp_iso],
                    key=lambda x: abs(x["strike"] - spot),
                )[:80]

            candidates_by_key: dict[tuple[float, str], list[dict]] = {}
            for c in cands:
                tk = c["ticker"]
                qc = quotes_cache.get(tk) or {}
                bt = b3_trade.get(tk) or {}

                px = float(bt.get("last") or qc.get("last") or 0.0)
                bid = float(qc.get("bid") or 0.0)
                ask = float(qc.get("ask") or 0.0)
                pct = float(bt.get("pct") or qc.get("pct") or 0.0)
                synthetic = False
                if px <= 0.0 and bid <= 0.0 and ask <= 0.0:
                    theo = bs_greeks(spot, c["strike"], t_yr, rv, c["type"])["bs_price"]
                    px = round(max(theo, 0.01), 2)
                    bid = ask = 0.0
                    iv = rv
                    synthetic = True
                    q_status = "BS_THEORETICAL"
                    mid_px = px
                else:
                    mid_px = round((bid + ask) / 2.0, 4) if (bid > 0 and ask >= bid) else (px or max(bid, ask))
                    iv = implied_vol_bs(mid_px, spot, c["strike"], t_yr, c["type"] == "CE") or float(qc.get("iv") or rv)
                    q_status = "EOD_STALE"

                spread_pct = round(((ask - bid) / mid_px) * 100.0, 1) if (bid > 0 and ask >= bid and mid_px > 0) else None
                oi_rec = oi_prefix_map.get(tk, {})
                side_obj = {
                    "ticker": tk,
                    "strike": c["strike"],
                    "type": c["type"],
                    "american": bool(c.get("american", False)),
                    "buyPrice1": round(bid, 2),
                    "sellPrice1": round(ask, 2),
                    "lastPrice": round(px or mid_px, 2),
                    "midPrice": round(mid_px, 2),
                    "spread_pct": spread_pct,
                    "quote_status": q_status,
                    "tick_time": None,
                    "tick_age_sec": None,
                    "bid_qty": 0,
                    "ask_qty": 0,
                    "impliedVolatility": round(iv, 2),
                    "openInterest": float(oi_rec.get("oi", 0.0)),
                    "changeinOpenInterest": float(oi_rec.get("oi_chg", 0.0)),
                    "oiCovered": float(oi_rec.get("oi_covered", 0.0)),
                    "oiUncovered": float(oi_rec.get("oi_uncovered", 0.0)),
                    "PChange": round(pct, 2),
                    "volume": int(bt.get("volume") or 0),
                    "is_live": False,
                    "is_synthetic": synthetic,
                }
                candidates_by_key.setdefault((c["strike"], c["type"]), []).append(side_obj)

            grid: dict[float, dict] = {}
            for (k, typ), items in candidates_by_key.items():
                items.sort(
                    key=lambda x: (0 if x.get("is_synthetic") else 1, x["openInterest"]),
                    reverse=True,
                )
                slot = grid.setdefault(k, {"ce": {}, "pe": {}})
                slot["ce" if typ == "CE" else "pe"] = items[0]
            return grid

        grid = build_eod_grid(near, t_years)

        term_iv = None
        if not lite:
            for e in exp_dates:
                if e == near:
                    continue
                edt = date.fromisoformat(e)
                b_m = business_days_between(today_brt, edt)
                if is_monthly_expiry(edt) and b_m >= 10:
                    gm = build_eod_grid(e, b_m / TRADING_DAYS_YEAR)
                    ms = sorted(gm)
                    if ms:
                        atm_m = min(ms, key=lambda x: abs(x - spot))
                        vals = [
                            v
                            for v in (
                                gm[atm_m]["ce"].get("impliedVolatility", 0.0),
                                gm[atm_m]["pe"].get("impliedVolatility", 0.0),
                            )
                            if v > 0
                        ]
                        if vals:
                            term_iv = round(sum(vals) / len(vals), 2)
                    break

        return {
            "symbol": symbol,
            "spot": spot,
            "closes": closes,
            "exp_dates": exp_dates,
            "near": near,
            "dte_cal": dte_cal,
            "bdays": bdays,
            "t_years": t_years,
            "grid": grid,
            "term_iv": term_iv,
            "data_source": "B3_EOD_FALLBACK",
            "timestamp": datetime.now(BRT).strftime("%d/%m/%Y %H:%M:%S BRT"),
        }

    # ── Análise Completa & 12 Estratégias ────────────────────────────────────
    def analyze(
        self,
        symbol: str = "PETR4",
        expiry: str | None = None,
        lite: bool = False,
        force: bool = False,
        force_fallback: bool = False,
        mt5_lock=None,
    ) -> dict:
        sym = (symbol or "PETR4").upper().strip()
        exp_key = (expiry or "").strip() or None
        ckey = f"{sym}|{exp_key}|{int(lite)}|{int(force_fallback)}"

        now_ts = time.time()
        cache_ttl = 45.0 if is_b3_live_hours() else 1800.0
        if not force:
            with self._lock:
                hit = self._cache.get(ckey)
                if hit and (now_ts - hit[0] < cache_ttl):
                    return hit[1]

        oi_data = self._load_b3_oi_maps()
        errs: list[str] = []
        raw = None

        if not force_fallback:
            try:
                raw = self._fetch_mt5_chain(sym, exp_key, lite, oi_data, mt5_lock=mt5_lock)
            except Exception as exc:
                errs.append(f"MT5: {exc}")

        if raw is None:
            raw = self._fetch_eod_fallback_chain(sym, exp_key, lite, oi_data)

        result = self._build_analysis_payload(raw, oi_data, errs)
        if result.get("data_source") == "MT5_LIVE" and not force_fallback and mt5 is not None:
            self._enrich_analysis_book_depth(result, lite=lite, mt5_lock=mt5_lock)
        with self._lock:
            self._cache[ckey] = (time.time(), result)
        return result

    def _enrich_analysis_book_depth(self, result: dict, lite: bool = False, mt5_lock=None) -> None:
        """
        Consulta `market_book_get` apenas para os tickers selecionados nos setups validados
        (e top estratégias se `not lite`), atualizando `bid_qty`/`ask_qty` e confirmando
        book real nas 2 pontas.
        """
        cand_tickers: list[str] = []
        seen: set[str] = set()

        def _collect(legs_list: list[dict]) -> None:
            for l in legs_list or []:
                tk = str(l.get("ticker") or "").upper()
                if tk and tk not in seen and l.get("quote_status") == "LIVE_BOOK":
                    seen.add(tk)
                    cand_tickers.append(tk)

        for vs in result.get("validated_setups") or []:
            if vs.get("legs") and vs.get("status") in ("ACTIVE", "WATCH"):
                _collect(vs["legs"])
        if not lite:
            for st in (result.get("strategies") or [])[:8]:
                _collect(st.get("legs") or [])

        if not cand_tickers:
            return
        cand_tickers = cand_tickers[:20]

        try:
            with _acquire_lock_timeout(mt5_lock, timeout=2.0) as ok_lock:
                if not ok_lock or not self._ensure_mt5(allow_init=(mt5_lock is None)):
                    return
                book_map = self._fetch_mt5_book_top(cand_tickers)
        except Exception:
            return

        if not book_map:
            return

        data_source = str(result.get("data_source") or "MT5_LIVE")

        def _apply_book_to_legs(legs_list: list[dict]) -> bool:
            changed = False
            for l in legs_list or []:
                tk = str(l.get("ticker") or "").upper()
                bk = book_map.get(tk)
                if not bk:
                    continue
                b_px = float(bk.get("bid") or 0.0)
                a_px = float(bk.get("ask") or 0.0)
                b_qty = int(bk.get("bid_qty") or 0)
                a_qty = int(bk.get("ask_qty") or 0)
                l["bid_qty"] = b_qty
                l["ask_qty"] = a_qty
                if bk.get("bid_levels", 0) > 0 and bk.get("ask_levels", 0) > 0 and b_px > 0.0 and a_px >= b_px:
                    l["bid"] = round(b_px, 2)
                    l["ask"] = round(a_px, 2)
                    mid_v = round((b_px + a_px) / 2.0, 2)
                    l["mid"] = mid_v
                    l["price"] = round(a_px if l.get("action") == "BUY" else b_px, 2)
                    l["spread_pct"] = round(((a_px - b_px) / mid_v) * 100.0, 1) if mid_v > 0 else 0.0
                    l["quote_status"] = "LIVE_BOOK"
                    changed = True
                elif bk.get("has_book") and l.get("quote_status") == "LIVE_BOOK" and (bk.get("bid_levels", 0) == 0 or bk.get("ask_levels", 0) == 0):
                    # Book real respondeu sem duas pontas ativas no momento
                    l["bid"] = round(b_px, 2)
                    l["ask"] = round(a_px, 2)
                    l["spread_pct"] = None
                    l["quote_status"] = "LAST_ONLY" if float(l.get("last") or 0.0) > 0 else "NONE"
                    changed = True
            return changed

        for st in result.get("strategies") or []:
            legs = st.get("legs") or []
            if _apply_book_to_legs(legs):
                audit = _compute_book_audit(legs, data_source, unit=st.get("unit", "DEBIT"))
                st.update(audit)

        for vs in result.get("validated_setups") or []:
            legs = vs.get("legs") or []
            if not legs:
                continue
            _apply_book_to_legs(legs)
            audit = _compute_book_audit(legs, data_source, unit="DEBIT")
            vs["book_status"] = audit["book_status"]
            vs["book_executable"] = audit["book_executable"]
            vs["book_reason"] = audit["book_reason"]
            vs["net_mid"] = audit["net_mid"]
            vs["spread_cost_unit"] = audit["spread_cost_unit"]
            vs["slippage_vs_mid_pct"] = audit["slippage_vs_mid_pct"]
            vs["max_leg_spread_pct"] = float(audit["max_leg_spread_pct"] or 0.0)
            vs["debit"] = audit["net_exec"]
            vs["maxLoss"] = audit["net_exec"]
            if vs.get("id") == "BT_BULL_CALL_OTM_15_35DU":
                w_v = float(vs.get("width") or 0.0)
                if w_v > 0:
                    vs["maxProfit"] = round(max(w_v - audit["net_exec"], 0.0), 2)
                    vs["rr_ratio"] = round(vs["maxProfit"] / max(audit["net_exec"], 0.01), 2)
                vs["tp_target_debit"] = round(
                    min(audit["net_exec"] * 2.00, max(w_v - 0.01, audit["net_exec"] * 1.10)),
                    2,
                )
                vs["sl_target_debit"] = round(audit["net_exec"] * 0.50, 2)
            elif vs.get("width") and vs["width"] > 0 and vs.get("id") != "BT_LONG_STRADDLE_35DU":
                vs["maxProfit"] = round(max(float(vs["width"]) - audit["net_exec"], 0.0), 2)
                vs["rr_ratio"] = round(vs["maxProfit"] / max(audit["net_exec"], 0.01), 2)
                vs["tp_target_debit"] = round(audit["net_exec"] + 0.50 * vs["maxProfit"], 2)
                if vs.get("id") == "BT_BULL_CALL_ATM_5DU":
                    vs["sl_target_debit"] = round(audit["net_exec"] * 0.50, 2)
            elif vs.get("id") == "BT_LONG_STRADDLE_35DU":
                vs["tp_target_debit"] = round(audit["net_exec"] * 1.50, 2)
            for c in vs.get("criteria") or []:
                if c.get("label") == "Book 2 pontas ativo":
                    c["ok"] = bool(audit["book_executable"])
                    c["actual"] = audit["book_status"]
            all_crit_ok = all(c.get("ok") for c in (vs.get("criteria") or []))
            if vs.get("status") != "OTHER_DTE":
                vs["status"] = "ACTIVE" if all_crit_ok else "WATCH"
            vs["missing_criteria_count"] = sum(1 for c in (vs.get("criteria") or []) if not c.get("ok"))

        result["validated_active_count"] = sum(
            1 for vs in (result.get("validated_setups") or []) if vs.get("status") == "ACTIVE"
        )

    def _build_analysis_payload(
        self,
        raw: dict,
        oi_data: dict,
        errs: list[str],
        scoring_mode: str = "legacy_nse",
    ) -> dict:
        symbol = raw["symbol"]
        s = float(raw["spot"])
        closes = raw["closes"]
        grid = raw["grid"]
        strikes = sorted(grid.keys())
        if not strikes:
            raise RuntimeError(f"Cadeia de opções vazia para {symbol}")

        near = raw["near"]
        dte = raw["dte_cal"]
        bdays = raw["bdays"]
        t_years = raw["t_years"]
        term_iv = raw["term_iv"]

        # ── Posicionamento (OI & Walls) ──────────────────────────────────────
        tot_ce = sum(g["ce"].get("openInterest", 0.0) for g in grid.values())
        tot_pe = sum(g["pe"].get("openInterest", 0.0) for g in grid.values())
        pcr = round(tot_pe / tot_ce, 3) if tot_ce > 0 else None

        ch_ce = sum(g["ce"].get("changeinOpenInterest", 0.0) for g in grid.values())
        ch_pe = sum(g["pe"].get("changeinOpenInterest", 0.0) for g in grid.values())
        pcr_chg = round(ch_pe / ch_ce, 2) if abs(ch_ce) > 0 else None

        uncov_ce = sum(g["ce"].get("oiUncovered", 0.0) for g in grid.values())
        uncov_pe = sum(g["pe"].get("oiUncovered", 0.0) for g in grid.values())
        ce_uncovered_pct = round((uncov_ce / tot_ce) * 100.0, 1) if tot_ce > 0 else None
        pe_uncovered_pct = round((uncov_pe / tot_pe) * 100.0, 1) if tot_pe > 0 else None

        sup = max(strikes, key=lambda k: grid[k]["pe"].get("openInterest", 0.0))
        res = max(strikes, key=lambda k: grid[k]["ce"].get("openInterest", 0.0))
        lower = [k for k in strikes if k < sup]
        upper = [k for k in strikes if k > res]
        sup2 = max(lower, key=lambda k: grid[k]["pe"].get("openInterest", 0.0)) if lower else None
        res2 = max(upper, key=lambda k: grid[k]["ce"].get("openInterest", 0.0)) if upper else None

        # ── Preços e filtro de liquidez ──────────────────────────────────────
        def _mid(side: dict) -> float:
            if not side:
                return 0.0
            b = float(side.get("buyPrice1") or 0.0)
            a = float(side.get("sellPrice1") or 0.0)
            if b > 0 and a > 0:
                return round((b + a) / 2.0, 2)
            return round(float(side.get("lastPrice") or max(b, a)), 2)

        def _ask(side: dict) -> float:
            if not side:
                return 0.0
            a = float(side.get("sellPrice1") or 0.0)
            return a if a > 0 else float(side.get("lastPrice") or _mid(side))

        def _bid(side: dict) -> float:
            if not side:
                return 0.0
            b = float(side.get("buyPrice1") or 0.0)
            return b if b > 0 else float(side.get("lastPrice") or _mid(side))

        data_source = raw["data_source"]

        def _has_price(k: float, typ: str) -> bool:
            side = grid.get(k, {}).get("ce" if typ == "CE" else "pe", {})
            return _mid(side) > 0.0

        def _pick_strike(cands: list[float], target: float, typ: str | None = None, exclude: set = ()) -> float:
            pool = [k for k in cands if k not in exclude] or list(cands)
            if typ is not None:
                key_t = "ce" if typ == "CE" else "pe"
                priced = [k for k in pool if _has_price(k, typ)]
                if priced:
                    live_priced = [k for k in priced if grid[k][key_t].get("quote_status") == "LIVE_BOOK"]
                    best_priced = min(priced, key=lambda x: abs(x - target))
                    search_pool = priced
                    if live_priced:
                        best_live = min(live_priced, key=lambda x: abs(x - target))
                        if abs(best_live - best_priced) <= max(s * 0.025, 0.50):
                            search_pool = live_priced
                    # Prefere strikes com algum OI quando estiverem muito perto do alvo
                    with_oi = [k for k in search_pool if grid[k][key_t].get("openInterest", 0.0) > 0]
                    if with_oi:
                        best_oi = min(with_oi, key=lambda x: abs(x - target))
                        best_any = min(search_pool, key=lambda x: abs(x - target))
                        if abs(best_oi - best_any) <= max(s * 0.015, 0.25):
                            return best_oi
                    return min(search_pool, key=lambda x: abs(x - target))
            return min(pool, key=lambda x: abs(x - target))

        valid_atm_cands = [k for k in strikes if _has_price(k, "CE") and _has_price(k, "PE")] or strikes
        atm = min(valid_atm_cands, key=lambda x: abs(x - s))
        iv_vals = [
            v
            for v in (
                grid[atm]["ce"].get("impliedVolatility", 0.0),
                grid[atm]["pe"].get("impliedVolatility", 0.0),
            )
            if v and v > 0
        ]
        atm_iv = round(sum(iv_vals) / len(iv_vals), 2) if iv_vals else realized_vol_pct(closes, 20)

        straddle_ask = float(_ask(grid[atm]["ce"])) + float(_ask(grid[atm]["pe"]))
        if straddle_ask <= 0:
            straddle_ask = bs_greeks(s, atm, t_years, atm_iv, "CE")["bs_price"] + bs_greeks(
                s, atm, t_years, atm_iv, "PE"
            )["bs_price"]
        em_frac = straddle_ask / s if s > 0 else 0.0

        # ── Tendência Diária ─────────────────────────────────────────────────
        trend = {"available": False}
        if len(closes) >= 2:
            prev_close = closes[-2]
            e20 = ema(closes, 20)
            e20_5d = ema(closes[:-5], 20) if len(closes) >= 25 else None
            e50 = ema(closes, 50)
            r14 = rsi(closes, 14)
            slope5 = (
                ((e20 / e20_5d) - 1.0) * 100.0
                if (e20 is not None and e20_5d is not None and e20_5d > 0)
                else None
            )
            trend = {
                "available": True,
                "close": round(s, 2),
                "ema20": round(e20, 2) if e20 is not None else None,
                "ema20_5d": round(e20_5d, 2) if e20_5d is not None else None,
                "ema50": round(e50, 2) if e50 is not None else None,
                "slope5": round(slope5, 4) if slope5 is not None else None,
                "rsi14": round(r14, 1) if r14 is not None else None,
                "chg1d": round(((s / prev_close) - 1.0) * 100.0, 2) if prev_close > 0 else 0.0,
            }

        # ── Scores & Classificação de Regime ─────────────────────────────────
        dir_score = 0.0
        why: list[str] = []

        if scoring_mode in ("legacy_nse", "legacy_hygiene"):
            if pcr is not None:
                if pcr >= 1.30:
                    dir_score += 2.0
                    why.append(f"PCR {pcr:.2f}: vendedores de Put dominam o OI (viés altista)")
                elif pcr >= 1.10:
                    dir_score += 1.0
                    why.append(f"PCR {pcr:.2f}: posicionamento levemente altista")
                elif pcr <= 0.70:
                    dir_score -= 2.0
                    why.append(f"PCR {pcr:.2f}: vendedores de Call dominam o OI (viés baixista)")
                elif pcr <= 0.90:
                    dir_score -= 1.0
                    why.append(f"PCR {pcr:.2f}: posicionamento levemente baixista")

            if res > sup:
                pos = (s - sup) / (res - sup)
                if pos > 0.82:
                    dir_score -= 1.0
                    why.append(f"Spot próximo da Call Wall (resistência) em R$ {res:.2f}")
                elif pos < 0.18:
                    dir_score += 1.0
                    why.append(f"Spot próximo da Put Wall (suporte) em R$ {sup:.2f}")

            if trend["available"]:
                px = trend["close"]
                e20 = trend["ema20"]
                e50 = trend["ema50"]
                if e20 and e50 and px > e20 > e50:
                    dir_score += 2.0
                    why.append("Preço acima das médias EMA 20 e EMA 50 — tendência de alta intacta")
                elif e20 and e50 and px < e20 < e50:
                    dir_score -= 2.0
                    why.append("Preço abaixo das médias EMA 20 e EMA 50 — tendência de baixa intacta")
                elif e50 and px > e50:
                    dir_score += 1.0
                    why.append("Preço sustentado acima da EMA 50")
                elif e50 and px < e50:
                    dir_score -= 1.0
                    why.append("Preço trabalhando abaixo da EMA 50")

                r14 = trend["rsi14"]
                if r14 is not None:
                    if r14 >= 68:
                        dir_score -= 0.5
                        why.append(f"RSI {r14}: sobrecomprado, risco de exaustão na compra")
                    elif r14 >= 55:
                        dir_score += 0.5
                        why.append(f"RSI {r14}: momentum comprador positivo")
                    elif r14 <= 32:
                        dir_score += 0.5
                        why.append(f"RSI {r14}: sobrevendido, venda agressiva arriscada")
                    elif r14 <= 45:
                        dir_score -= 0.5
                        why.append(f"RSI {r14}: momentum vendedor")

                c1d = trend.get("chg1d")
                if c1d is not None:
                    if c1d <= -1.5:
                        dir_score -= 1.5
                        why.append(f"Variação diária {c1d:+.2f}%: pressão vendedora forte no pregão")
                    elif c1d <= -0.6:
                        dir_score -= 1.0
                        why.append(f"Variação diária {c1d:+.2f}%: inclinação negativa no dia")
                    elif c1d >= 1.5:
                        dir_score += 1.5
                        why.append(f"Variação diária {c1d:+.2f}%: impulso comprador forte no pregão")
                    elif c1d >= 0.6:
                        dir_score += 1.0
                        why.append(f"Variação diária {c1d:+.2f}%: inclinação positiva no dia")
        else:
            # Modo B3 equilibrado (v2_hygiene): mantém equilíbrio Tendência/RSI/PCR + correção de Walls e higiene 4-pernas
            pcr_uncov = round(uncov_pe / uncov_ce, 3) if (uncov_ce > 0 and uncov_pe > 0) else None
            pcr_eff = pcr_uncov if pcr_uncov is not None else pcr
            pcr_lbl = "PCR descoberto" if pcr_uncov is not None else "PCR"
            if pcr_eff is not None:
                if pcr_eff >= 1.25:
                    dir_score += 1.5
                    why.append(f"{pcr_lbl} {pcr_eff:.2f}: vendedores de Put dominam posição líquida (viés altista)")
                elif pcr_eff >= 1.00:
                    dir_score += 0.75
                    why.append(f"{pcr_lbl} {pcr_eff:.2f}: posicionamento moderadamente altista")
                elif pcr_eff <= 0.50:
                    dir_score -= 1.5
                    why.append(f"{pcr_lbl} {pcr_eff:.2f}: forte concentração de Calls (viés baixista)")
                elif pcr_eff <= 0.70:
                    dir_score -= 0.75
                    why.append(f"{pcr_lbl} {pcr_eff:.2f}: posicionamento moderadamente baixista")

            if s > res * 1.005:
                dir_score += 0.5
                why.append(f"Spot rompeu acima da Call Wall (R$ {res:.2f}) — pressão de squeeze altista")
            elif s < sup * 0.995:
                dir_score -= 0.5
                why.append(f"Spot perdeu a Put Wall (R$ {sup:.2f}) — rompimento baixista")
            elif res > sup:
                pos = (s - sup) / (res - sup)
                if pos >= 0.82:
                    dir_score -= 0.75
                    why.append(f"Spot próximo da Call Wall (resistência) em R$ {res:.2f}")
                elif pos <= 0.18:
                    dir_score += 0.75
                    why.append(f"Spot próximo da Put Wall (suporte) em R$ {sup:.2f}")

            if trend["available"]:
                px = trend["close"]
                e20 = trend["ema20"]
                e50 = trend["ema50"]
                if e20 and e50 and px > e20 > e50:
                    dir_score += 2.0
                    why.append("Preço acima das médias EMA 20 e EMA 50 — tendência de alta intacta")
                elif e20 and e50 and px < e20 < e50:
                    dir_score -= 2.0
                    why.append("Preço abaixo das médias EMA 20 e EMA 50 — tendência de baixa intacta")
                elif e50 and px > e50:
                    dir_score += 1.0
                    why.append("Preço sustentado acima da EMA 50")
                elif e50 and px < e50:
                    dir_score -= 1.0
                    why.append("Preço trabalhando abaixo da EMA 50")

                r14 = trend["rsi14"]
                if r14 is not None:
                    if r14 >= 68:
                        dir_score -= 0.5
                        why.append(f"RSI {r14}: sobrecomprado, risco de exaustão na compra")
                    elif r14 >= 55:
                        dir_score += 0.5
                        why.append(f"RSI {r14}: momentum comprador positivo")
                    elif r14 <= 32:
                        dir_score += 0.5
                        why.append(f"RSI {r14}: sobrevendido, venda agressiva arriscada")
                    elif r14 <= 45:
                        dir_score -= 0.5
                        why.append(f"RSI {r14}: momentum vendedor")

                c1d = trend.get("chg1d")
                if c1d is not None:
                    if c1d >= 1.5:
                        dir_score += 0.75
                        why.append(f"Variação diária {c1d:+.2f}%: impulso comprador forte no pregão")
                    elif c1d >= 0.6:
                        dir_score += 0.5
                        why.append(f"Variação diária {c1d:+.2f}%: inclinação positiva no dia")
                    elif c1d <= -1.5:
                        dir_score -= 0.75
                        why.append(f"Variação diária {c1d:+.2f}%: pressão vendedora forte no pregão")
                    elif c1d <= -0.6:
                        dir_score -= 0.5
                        why.append(f"Variação diária {c1d:+.2f}%: inclinação negativa no dia")

        # Score de volatilidade
        vol_score = 0.0
        event = False
        if atm_iv and term_iv and term_iv > 0:
            ratio = atm_iv / term_iv
            if ratio >= 1.18:
                vol_score += 2.0
                event = True
                why.append(f"IV curta ({atm_iv:.1f}%) acima da mensal ({term_iv:.1f}%) — prêmio caro / evento")
            elif ratio >= 1.06:
                vol_score += 1.0
                why.append(f"IV do vencimento ({atm_iv:.1f}%) levemente acima da mensal ({term_iv:.1f}%)")
            elif ratio <= 0.88:
                vol_score -= 2.0
                why.append(f"IV curta ({atm_iv:.1f}%) bem abaixo da mensal ({term_iv:.1f}%) — opções baratas")
            elif ratio <= 0.95:
                vol_score -= 1.0
                why.append(f"IV do vencimento ({atm_iv:.1f}%) descontada frente à mensal ({term_iv:.1f}%)")

        if bdays <= 2:
            vol_score += 1.0
            event = True
            why.append(f"Apenas {bdays} du até o vencimento — risco elevado de gama (gamma risk)")
        elif atm_iv >= 42.0:
            vol_score += 1.0
            why.append(f"IV ATM elevada ({atm_iv:.1f}%) — favorece estruturas vendedoras de prêmio")
        elif atm_iv <= 20.0:
            vol_score -= 1.0
            why.append(f"IV ATM comprimida ({atm_iv:.1f}%) — favorece compra de volatilidade")

        if pcr_chg is not None:
            if 0 < pcr_chg <= 0.6 and ch_ce > 0:
                why.append("Aumento recente de OI concentrado em Calls (D-1 vs D-2)")
            elif pcr_chg >= 1.6 and ch_pe > 0:
                why.append("Aumento recente de OI concentrado em Puts (D-1 vs D-2)")

        iv_high = vol_score >= 1.5
        iv_low = vol_score <= -1.0
        dir_norm = max(min(dir_score / 4.5, 1.0), -1.0)

        if iv_low and abs(dir_score) <= 1.5:
            view = "volatile"
            view_label = "Volátil / Breakout (opções baratas)" if event else "Volátil — IV baixa favorece compra de vol"
        elif dir_score >= 1.8:
            view, view_label = "bullish", "Altista"
        elif dir_score <= -1.8:
            view, view_label = "bearish", "Baixista"
        elif iv_high:
            view, view_label = "neutral", "Neutro / Lateral com prêmio caro"
        elif dir_score > 0.4:
            view, view_label = "bullish", "Altista moderado"
        elif dir_score < -0.4:
            view, view_label = "bearish", "Baixista moderado"
        else:
            view, view_label = "neutral", "Neutro / Sinais mistos"

        confidence = (
            round(min(abs(vol_score) / 3.0, 1.0) * 100)
            if view == "volatile"
            else round(min(abs(dir_score) / 4.5, 1.0) * 100)
        )

        # ── Montagem das 12 Estratégias ──────────────────────────────────────
        near_strikes = [k for k in strikes if abs(k - s) <= max(s * 0.04, 0.5)]
        diffs = [
            round(near_strikes[i + 1] - near_strikes[i], 4)
            for i in range(len(near_strikes) - 1)
            if (near_strikes[i + 1] - near_strikes[i]) > 0.01
        ]
        step = float(np.median(diffs)) if diffs else max(round(s * 0.015, 2), 0.25)
        off = max(step, round((s * 0.02) / step) * step)
        em_pts = em_frac * s
        wing = max(step, round((em_pts * 0.65) / step) * step)

        def make_leg(strike: float, typ: str, action: str) -> dict:
            side = grid.get(strike, {}).get("ce" if typ == "CE" else "pe", {})
            q_status = side.get("quote_status") or ("BS_THEORETICAL" if not side else ("LIVE_BOOK" if side.get("is_live") else "EOD_STALE"))
            bid = float(side.get("buyPrice1") or 0.0)
            ask = float(side.get("sellPrice1") or 0.0)
            last_v = float(side.get("lastPrice") or 0.0)
            mid_v = _mid(side)

            if q_status == "LIVE_BOOK" and bid > 0.0 and ask >= bid:
                px = ask if action == "BUY" else bid
                if mid_v <= 0.0:
                    mid_v = round((bid + ask) / 2.0, 2)
                spread_pct = round(((ask - bid) / mid_v) * 100.0, 1) if mid_v > 0 else 0.0
            else:
                px = _ask(side) if action == "BUY" else _bid(side)
                if px <= 0.0:
                    px = round(max(bs_greeks(s, strike, t_years, atm_iv, typ)["bs_price"], 0.01), 2)
                    q_status = "BS_THEORETICAL"
                    bid = 0.0
                    ask = 0.0
                    last_v = 0.0
                    mid_v = float(px)
                    spread_pct = None
                else:
                    if mid_v <= 0.0:
                        mid_v = float(px)
                    spread_pct = side.get("spread_pct")

            return {
                "action": action,
                "type": typ,
                "ticker": side.get("ticker") or f"{symbol[:4]}{typ}",
                "american": bool(side.get("american", False)),
                "strike": round(float(strike), 2),
                "price": round(float(px), 2),
                "bid": round(bid, 2),
                "ask": round(ask, 2),
                "last": round(last_v, 2),
                "mid": round(float(mid_v), 2),
                "bid_qty": int(side.get("bid_qty") or 0),
                "ask_qty": int(side.get("ask_qty") or 0),
                "spread_pct": spread_pct,
                "quote_status": q_status,
                "tick_time": side.get("tick_time"),
                "tick_age_sec": side.get("tick_age_sec"),
                "oi": int(side.get("openInterest", 0.0)),
                "oi_uncovered": int(side.get("oiUncovered", 0.0)),
                "iv": round(float(side.get("impliedVolatility") or atm_iv), 2),
            }

        def z_prob(breakevens: list[float], above: bool = False, between: bool = False) -> float | None:
            if em_frac <= 0 or not breakevens or any(b <= 0 for b in breakevens):
                return None
            z = [math.log(b / s) / em_frac for b in breakevens]
            if between and len(z) == 2:
                return (norm_cdf(z[1]) - norm_cdf(z[0])) * 100.0
            if above:
                return (1.0 - norm_cdf(z[0])) * 100.0
            return norm_cdf(z[0]) * 100.0

        strats: list[dict] = []

        def add_strat(key: str, name: str, group: str, legs: list[dict], kind: str, why_txt: str):
            g = {"delta": 0.0, "gamma": 0.0, "theta": 0.0, "vega": 0.0}
            for l in legs:
                gl = bs_greeks(s, l["strike"], t_years, l["iv"] or atm_iv, l["type"])
                sign = 1.0 if l["action"] == "BUY" else -1.0
                for k2 in g:
                    g[k2] += sign * gl[k2]

            net = sum(l["price"] * (1.0 if l["action"] == "SELL" else -1.0) for l in legs)
            st: dict = {
                "key": key,
                "name": name,
                "group": group,
                "why": why_txt,
                "legs": legs,
                "defined_risk": kind not in ("credit",) or key == "covered_call",
                "greeks": {
                    "delta": round(g["delta"], 3),
                    "gamma": round(g["gamma"], 5),
                    "theta": round(g["theta"], 4),
                    "vega": round(g["vega"], 4),
                },
            }

            if kind == "debit":
                debit = round(max(-net, 0.01), 2)
                st.update(unit="DEBIT", net=debit, maxLoss=debit, maxProfit=None, maxLossNote=None)
                a0 = legs[0]["strike"]
                if key == "long_call":
                    be = a0 + debit
                    st.update(maxProfitNote="Ilimitado", breakevens=[round(be, 2)], pop=z_prob([be], above=True))
                elif key in ("long_put", "protective_put"):
                    be = max(a0 - debit, 0.01)
                    st.update(maxProfitNote="Ilimitado até zero", breakevens=[round(be, 2)], pop=z_prob([be]))
                else:
                    a1 = legs[1]["strike"]
                    w = abs(a1 - a0)
                    if key == "bull_call_spread":
                        be = a0 + debit
                        st.update(
                            maxProfit=round(max(w - debit, 0.0), 2),
                            breakevens=[round(be, 2)],
                            pop=z_prob([be], above=True),
                        )
                    else:
                        be = max(a0 - debit, 0.01)
                        st.update(
                            maxProfit=round(max(w - debit, 0.0), 2),
                            breakevens=[round(be, 2)],
                            pop=z_prob([be]),
                        )
            elif kind == "credit":
                credit = round(max(net, 0.01), 2)
                st.update(
                    unit="CREDIT",
                    net=credit,
                    maxProfit=credit,
                    maxLoss=None,
                    maxLossNote="Só custo de oportunidade" if key == "covered_call" else "Ilimitado",
                )
                if key == "covered_call":
                    sk = legs[0]["strike"]
                    st.update(
                        breakevens=[round(max(s - credit, 0.01), 2)],
                        maxProfit=round(credit + max(0.0, sk - s), 2),
                        pop=z_prob([sk], above=False),
                    )
                else:
                    lows = sorted(l["strike"] for l in legs)
                    bd, bu = lows[0], lows[-1]
                    be1, be2 = max(bd - credit, 0.01), bu + credit
                    st.update(breakevens=[round(be1, 2), round(be2, 2)], pop=z_prob([be1, be2], between=True))
            elif kind == "credit_vertical":
                credit = round(max(net, 0.01), 2)
                w = abs(legs[1]["strike"] - legs[0]["strike"])
                be = legs[0]["strike"] + credit
                st.update(
                    unit="CREDIT",
                    net=credit,
                    maxProfit=credit,
                    maxLoss=round(max(w - credit, 0.01), 2),
                    maxLossNote=None,
                    breakevens=[round(be, 2)],
                    pop=z_prob([be]),
                )
            elif kind == "iron":
                credit = round(max(net, 0.01), 2)
                w_dn = abs(legs[1]["strike"] - legs[0]["strike"])
                w_up = abs(legs[3]["strike"] - legs[2]["strike"])
                be1 = max(legs[1]["strike"] - credit, 0.01)
                be2 = legs[2]["strike"] + credit
                st.update(
                    unit="CREDIT",
                    net=credit,
                    maxProfit=credit,
                    maxLoss=round(max(max(w_dn, w_up) - credit, 0.01), 2),
                    maxLossNote=None,
                    breakevens=[round(be1, 2), round(be2, 2)],
                    pop=z_prob([be1, be2], between=True),
                )
            elif kind == "butterfly":
                credit = round(max(net, 0.01), 2)
                w_wing = max(
                    abs(legs[1]["strike"] - legs[0]["strike"]),
                    abs(legs[3]["strike"] - legs[2]["strike"]),
                )
                center = legs[1]["strike"]
                be1, be2 = max(center - credit, 0.01), center + credit
                st.update(
                    unit="CREDIT",
                    net=credit,
                    maxProfit=credit,
                    maxLoss=round(max(w_wing - credit, 0.01), 2),
                    maxLossNote=None,
                    breakevens=[round(be1, 2), round(be2, 2)],
                    pop=z_prob([be1, be2], between=True),
                )
            elif kind == "long_vol":
                debit = round(max(-net, 0.01), 2)
                lo = min(l["strike"] for l in legs)
                hi = max(l["strike"] for l in legs)
                be1, be2 = max(lo - debit, 0.01), hi + debit
                st.update(
                    unit="DEBIT",
                    net=debit,
                    maxLoss=debit,
                    maxProfit=None,
                    maxProfitNote="Ilimitado dos dois lados",
                    breakevens=[round(be1, 2), round(be2, 2)],
                )
                if em_frac > 0:
                    zp = 1.0 - norm_cdf(math.log(be2 / s) / em_frac)
                    st["pop"] = min(100.0, zp * 2.0 * 100.0)

            if st.get("pop") is not None:
                st["pop"] = max(0, min(100, round(st["pop"])))

            audit = _compute_book_audit(legs, data_source, unit=st.get("unit", "DEBIT"))
            st.update(audit)

            # Alertas específicos B3
            alerts: list[str] = []
            if not st["defined_risk"]:
                alerts.append("Risco ilimitado: exige margem e stop rigoroso")
            if any(
                l["action"] == "SELL" and l["type"] == "CE" and l["american"] and l["strike"] <= s * 1.015
                for l in legs
            ):
                alerts.append("Call americana ITM/ATM vendida: atenção a exercício antecipado e dividendos/JCP")
            if audit["book_status"] == "SEM_BOOK":
                alerts.append(audit["book_reason"])
            elif any(
                (l.get("spread_pct") is None)
                or float(l.get("spread_pct") or 0.0) > 15.0
                or l["oi"] < 500
                for l in legs
            ):
                alerts.append("Spread bid-ask largo (>15%) ou OI reduzido em pelo menos uma perna")
            st["alerts"] = alerts

            strats.append(st)

        # Bullish
        c1 = _pick_strike(strikes, s, "CE")
        c2 = _pick_strike([k for k in strikes if k > c1] or strikes, c1 + off, "CE", exclude={c1})
        add_strat(
            "bull_call_spread",
            "Trava de Alta (Bull Call Spread)",
            "bullish",
            [make_leg(c1, "CE", "BUY"), make_leg(c2, "CE", "SELL")],
            "debit",
            "Alta com risco travado: compra Call ATM e vende Call OTM, barateando o prêmio e reduzindo o impacto de theta.",
        )
        add_strat(
            "long_call",
            "Compra de Call a Seco",
            "bullish",
            [make_leg(atm, "CE", "BUY")],
            "debit",
            "Alta explosiva com ganho ilimitado; ideal quando a IV está descontada." if iv_low else
            "Sofre forte desgaste de theta/IV; usar apenas para movimento direcional rápido.",
        )
        cov_cands = [k for k in strikes if k >= s + off * 0.7] or strikes
        cc_k = _pick_strike(cov_cands, s + off, "CE")
        add_strat(
            "covered_call",
            "Lançamento Coberto (Financing)",
            "bullish",
            [make_leg(cc_k, "CE", "SELL")],
            "credit",
            "Gera renda vendendo Call OTM contra posição comprada no ativo-objeto; limita o ganho acima do strike vendido.",
        )

        # Bearish
        p1 = _pick_strike(strikes, s, "PE")
        p2 = _pick_strike([k for k in strikes if k < p1] or strikes, p1 - off, "PE", exclude={p1})
        add_strat(
            "bear_put_spread",
            "Trava de Baixa (Bear Put Spread)",
            "bearish",
            [make_leg(p1, "PE", "BUY"), make_leg(p2, "PE", "SELL")],
            "debit",
            "Queda com risco definido: compra Put ATM e vende Put OTM para financiar parte do custo.",
        )
        q1_cands = [k for k in strikes if k > s] or strikes
        q1 = _pick_strike(q1_cands, s + wing, "CE")
        q2_cands = [k for k in strikes if k > q1] or strikes
        q2 = _pick_strike(q2_cands, q1 + off, "CE", exclude={q1})
        add_strat(
            "bear_call_spread",
            "Trava de Crédito de Call",
            "bearish",
            [make_leg(q1, "CE", "SELL"), make_leg(q2, "CE", "BUY")],
            "credit_vertical",
            "Recebe crédito vendendo Call OTM próxima da resistência com proteção comprada acima.",
        )
        pp_cands = [k for k in strikes if k < s] or strikes
        pp_k = _pick_strike(pp_cands, s - wing, "PE")
        add_strat(
            "protective_put",
            "Put Protetora (Seguro)",
            "bearish",
            [make_leg(pp_k, "PE", "BUY")],
            "debit",
            "Seguro para carteira comprada no ativo abaixo do suporte de Put Wall, com custo máximo conhecido.",
        )

        # Neutral
        n_pe = _pick_strike([k for k in strikes if k <= s] or strikes, s - wing, "PE")
        n_pe_w = _pick_strike([k for k in strikes if k < n_pe] or strikes, n_pe - off, "PE", exclude={n_pe})
        n_ce = _pick_strike([k for k in strikes if k >= s] or strikes, s + wing, "CE")
        n_ce_w = _pick_strike([k for k in strikes if k > n_ce] or strikes, n_ce + off, "CE", exclude={n_ce})
        add_strat(
            "iron_condor",
            "Iron Condor",
            "neutral",
            [
                make_leg(n_pe_w, "PE", "BUY"),
                make_leg(n_pe, "PE", "SELL"),
                make_leg(n_ce, "CE", "SELL"),
                make_leg(n_ce_w, "CE", "BUY"),
            ],
            "iron",
            f"Captura passagem do tempo dentro da faixa R$ {n_pe:.2f}–R$ {n_ce:.2f} com perda máxima travada pelas asas.",
        )
        add_strat(
            "short_strangle",
            "Short Strangle (Venda de Vol)",
            "neutral",
            [make_leg(n_pe, "PE", "SELL"), make_leg(n_ce, "CE", "SELL")],
            "credit",
            "Crédito elevado fora do dinheiro, porém com risco ilimitado dos dois lados.",
        )
        ib_wing = off if scoring_mode == "legacy_nse" else max(wing, off * 1.5)
        ib_pe_w = _pick_strike([k for k in strikes if k < atm] or strikes, atm - ib_wing, "PE", exclude={atm})
        ib_ce_w = _pick_strike([k for k in strikes if k > atm] or strikes, atm + ib_wing, "CE", exclude={atm})
        add_strat(
            "iron_butterfly",
            "Iron Butterfly (Borboleta de Ferro)",
            "neutral",
            [
                make_leg(ib_pe_w, "PE", "BUY"),
                make_leg(atm, "PE", "SELL"),
                make_leg(atm, "CE", "SELL"),
                make_leg(ib_ce_w, "CE", "BUY"),
            ],
            "butterfly",
            "Crédito máximo no ATM quando a IV está esticada e o mercado tende a consolidar no strike central.",
        )
        add_strat(
            "short_straddle",
            "Short Straddle",
            "neutral",
            [make_leg(atm, "CE", "SELL"), make_leg(atm, "PE", "SELL")],
            "credit",
            "Maior prêmio líquido possível no ATM, com risco ilimitado e gama alta perto do vencimento.",
        )

        # Volatile
        add_strat(
            "long_straddle",
            "Long Straddle (Compra de Vol ATM)",
            "volatile",
            [make_leg(atm, "CE", "BUY"), make_leg(atm, "PE", "BUY")],
            "long_vol",
            "Compra de explosão bidirecional no ATM; lucra se o ativo romper além do movimento esperado.",
        )
        ls_pe = _pick_strike([k for k in strikes if k < s] or strikes, s - off, "PE")
        ls_ce = _pick_strike([k for k in strikes if k > s] or strikes, s + off, "CE")
        add_strat(
            "long_strangle",
            "Long Strangle (Compra de Vol OTM)",
            "volatile",
            [make_leg(ls_pe, "PE", "BUY"), make_leg(ls_ce, "CE", "BUY")],
            "long_vol",
            "Desembolso menor que o Straddle para capturar movimentos fortes ou rompimento de evento.",
        )

        # Ranqueamento de encaixe
        if view == "volatile":
            primary, secondary, opposite = "volatile", None, "neutral"
        elif view == "bullish":
            primary, secondary, opposite = "bullish", ("neutral" if iv_high else None), "bearish"
        elif view == "bearish":
            primary, secondary, opposite = "bearish", ("neutral" if iv_high else None), "bullish"
        else:
            primary, secondary, opposite = "neutral", ("volatile" if iv_low else None), None

        fit_order = {"recommended": 0, "viable": 1, "caution": 2, "avoid": 3}

        def suit(st: dict) -> tuple[str, str]:
            k = st["key"]
            if k in ("short_strangle", "short_straddle"):
                if view == "neutral" and iv_high and not event:
                    return "caution", "IV elevada e cenário lateral, mas risco é ilimitado"
                return "avoid", "Risco ilimitado desfavorável ao cenário ou gama do vencimento"
            if scoring_mode != "legacy_nse" and k in ("iron_condor", "iron_butterfly"):
                if bdays <= 6:
                    return "avoid", "Vencimento curto (<= 6 du): gama alta e custo de 4 pernas"
                if (st.get("maxLoss") or 0.0) <= 0.15:
                    return "caution", "Asa curta demais — relação risco/custo desfavorável"
                if not iv_high:
                    return "caution", "IV não está suficientemente alta para venda de 4 pernas"
            if event and st["unit"] == "DEBIT" and k in ("long_call", "long_put"):
                return "caution", "Prêmio curto caro — prefira trava para reduzir o custo de IV"
            if st["group"] == primary:
                if k in ("long_call", "long_put") and iv_high:
                    return "caution", "IV esticada encarece compra seca; trava vertical é mais eficiente"
                return "recommended", "Alinhada com a direção e regime de volatilidade"
            if secondary and st["group"] == secondary:
                return "viable", "Boa alternativa secundária de geração de renda/vol"
            if opposite and st["group"] == opposite:
                return "avoid", "Contrária à leitura atual de mercado"
            if view == "volatile" and st["group"] == "neutral":
                return "avoid", "Venda de prêmio exposta a expansão de volatilidade"
            return "viable", "Hedge ou alternativa tática secundária"

        for st in strats:
            tag, note = suit(st)
            st["fit"] = tag
            st["fit_note"] = note

        strats.sort(
            key=lambda x: (
                fit_order[x["fit"]],
                0 if x["group"] == primary else (1 if x["group"] == secondary else 2),
                0 if x["defined_risk"] else 1,
            )
        )

        # ── Mapa de OI perto do ATM ──────────────────────────────────────────
        near_atm_strikes = [x for x in strikes if abs(x - s) <= max(s * 0.10, 1.5)]
        if len(near_atm_strikes) > 25:
            atm_idx = min(range(len(near_atm_strikes)), key=lambda idx: abs(near_atm_strikes[idx] - s))
            lo_idx = max(0, atm_idx - 12)
            near_atm_strikes = near_atm_strikes[lo_idx: lo_idx + 25]

        oi_view: list[dict] = []
        for k in near_atm_strikes:
            ce = grid[k]["ce"]
            pe = grid[k]["pe"]
            ce_oi = int(ce.get("openInterest", 0.0))
            pe_oi = int(pe.get("openInterest", 0.0))
            ce_chg = int(ce.get("changeinOpenInterest", 0.0))
            pe_chg = int(pe.get("changeinOpenInterest", 0.0))
            ce_pct = round(float(ce.get("PChange", 0.0) or 0.0), 1)
            pe_pct = round(float(pe.get("PChange", 0.0) or 0.0), 1)
            oi_view.append(
                {
                    "strike": round(k, 2),
                    "ce_ticker": ce.get("ticker", ""),
                    "pe_ticker": pe.get("ticker", ""),
                    "ce_oi": ce_oi,
                    "pe_oi": pe_oi,
                    "ce_chg": ce_chg,
                    "pe_chg": pe_chg,
                    "ce_uncovered": int(ce.get("oiUncovered", 0.0)),
                    "pe_uncovered": int(pe.get("oiUncovered", 0.0)),
                    "ce_pct": ce_pct,
                    "pe_pct": pe_pct,
                    "ce_lab": build_label(ce_oi, ce_chg, ce_pct),
                    "pe_lab": build_label(pe_oi, pe_chg, pe_pct),
                }
            )

        expiries_meta = []
        today_brt = datetime.now(BRT).date()
        for e in raw["exp_dates"][:12]:
            edt = date.fromisoformat(e)
            expiries_meta.append(
                {
                    "date": e,
                    "bdays": business_days_between(today_brt, edt),
                    "kind": expiry_kind_label(edt),
                }
            )

        rv20 = realized_vol_pct(closes, 20)
        vrp = round(atm_iv - rv20, 2)
        atm_node = grid.get(atm) or {}
        atm_book_ok = (
            str(data_source) == "MT5_LIVE"
            and (atm_node.get("ce") or {}).get("quote_status") == "LIVE_BOOK"
            and (atm_node.get("pe") or {}).get("quote_status") == "LIVE_BOOK"
        )
        iv_rank60 = self._iv_rank_and_update(
            symbol,
            atm_iv,
            bdays,
            data_source=data_source,
            book_ok=atm_book_ok,
        )
        asset_tier = "HIGH_PX" if s >= 25.0 else "LOW_PX"

        validated_setups = self._evaluate_validated_setups_4y(
            symbol=symbol,
            spot=s,
            expiry_iso=near,
            bdays=bdays,
            atm=atm,
            atm_iv=atm_iv,
            rv20=rv20,
            vrp=vrp,
            iv_rank60=iv_rank60,
            asset_tier=asset_tier,
            trend=trend,
            strikes=strikes,
            expiries_meta=expiries_meta,
            t_years=t_years,
            em_frac=em_frac,
            has_price_fn=_has_price,
            pick_strike_fn=_pick_strike,
            make_leg_fn=make_leg,
            z_prob_fn=z_prob,
            data_source=data_source,
        )
        validated_active_count = sum(1 for vs in validated_setups if vs["status"] == "ACTIVE")

        def _chain_leg(side_dict: dict, strike_val: float, typ: str) -> dict | None:
            tk = str((side_dict or {}).get("ticker") or "").strip().upper()
            if not tk:
                return None
            iv = float(side_dict.get("impliedVolatility") or atm_iv or rv20 or 30.0)
            g = bs_greeks(s, strike_val, t_years, iv, typ)
            atm_band = max(step * 0.6, s * 0.012)
            if abs(strike_val - s) <= atm_band:
                moneyness = "ATM"
            elif (typ == "CE" and strike_val < s) or (typ == "PE" and strike_val > s):
                moneyness = "ITM"
            else:
                moneyness = "OTM"
            bid_v = round(float(side_dict.get("buyPrice1") or 0.0), 2)
            ask_v = round(float(side_dict.get("sellPrice1") or 0.0), 2)
            last_v = round(float(side_dict.get("lastPrice") or 0.0), 2)
            mid_v = _mid(side_dict)
            return {
                "ticker": tk,
                "moneyness": moneyness,
                "last": last_v,
                "chg_pct": round(float(side_dict.get("PChange") or 0.0), 2),
                "bid": bid_v,
                "ask": ask_v,
                "mid": mid_v,
                "spread_pct": side_dict.get("spread_pct"),
                "iv": round(iv, 2),
                "theo": round(float(g["bs_price"]), 2),
                "delta": round(float(g["delta"]), 3),
                "gamma": round(float(g["gamma"]), 4),
                "theta": round(float(g["theta"]), 4),
                "vega": round(float(g["vega"]), 4),
                "oi": int(round(float(side_dict.get("openInterest") or 0.0))),
                "oi_chg": int(round(float(side_dict.get("changeinOpenInterest") or 0.0))),
                "volume": int(side_dict.get("volume") or 0),
                "quote_status": side_dict.get("quote_status") or "NONE",
                "american": bool(side_dict.get("american", False)),
            }

        anchor_strikes = {k for k in (atm, sup, res, sup2, res2) if k is not None}
        band_strikes = [k for k in strikes if abs(k - s) / max(s, 1e-6) <= 0.22]
        if len(band_strikes) < 12:
            band_strikes = sorted(strikes, key=lambda k: abs(k - s))[:26]
        chain_strikes = sorted(set(band_strikes) | anchor_strikes)
        option_chain = [
            {
                "strike": round(float(k), 2),
                "is_atm": k == atm,
                "is_put_wall": k == sup,
                "is_call_wall": k == res,
                "ce": _chain_leg(grid[k]["ce"], float(k), "CE"),
                "pe": _chain_leg(grid[k]["pe"], float(k), "PE"),
            }
            for k in chain_strikes
        ]

        return {
            "ok": True,
            "symbol": symbol,
            "spot": round(s, 2),
            "expiry": near,
            "dte": dte,
            "bdays": bdays,
            "expiry_kind": expiry_kind_label(date.fromisoformat(near)),
            "expiry_dates": raw["exp_dates"][:12],
            "expiries_meta": expiries_meta,
            "timestamp": raw["timestamp"],
            "data_source": raw["data_source"],
            "oi_date": oi_data.get("oi_date"),
            "oi_prev_date": oi_data.get("oi_prev_date"),
            "selic_rate": SELIC_RATE,
            "pcr": pcr,
            "pcr_chg": pcr_chg,
            "tot_ce_oi": int(tot_ce),
            "tot_pe_oi": int(tot_pe),
            "ce_uncovered_pct": ce_uncovered_pct,
            "pe_uncovered_pct": pe_uncovered_pct,
            "support": round(sup, 2),
            "support2": round(sup2, 2) if sup2 is not None else None,
            "resistance": round(res, 2),
            "resistance2": round(res2, 2) if res2 is not None else None,
            "atm": round(atm, 2),
            "atm_iv": atm_iv,
            "term_iv": term_iv,
            "rv20": rv20,
            "vrp": vrp,
            "iv_rank60": iv_rank60,
            "asset_tier": asset_tier,
            "validated_setups": validated_setups,
            "validated_active_count": validated_active_count,
            "straddle_pts": round(straddle_ask, 2),
            "em_pct": round(em_frac * 100.0, 2),
            "trend": trend,
            "view": view,
            "view_label": view_label,
            "dir_score": round(dir_score, 2),
            "dir_norm": round(dir_norm, 3),
            "vol_score": round(vol_score, 2),
            "event": event,
            "confidence": confidence,
            "reasons": why,
            "lot": DEFAULT_LOT,
            "step": round(step, 2),
            "strategies": strats,
            "oi_view": oi_view,
            "option_chain": option_chain,
            "errors": errs,
            "all_prices": [[round(k, 2), _mid(grid[k]["ce"]), _mid(grid[k]["pe"])] for k in strikes],
        }

    def _iv_rank_and_update(
        self,
        symbol: str,
        atm_iv: float,
        bdays: int,
        *,
        data_source: str = "MT5_EOD",
        book_ok: bool = False,
        now_brt: datetime | None = None,
    ) -> float:
        dt_now = now_brt or datetime.now(BRT)
        today_iso = dt_now.date().isoformat()
        with self._disk_lock:
            cache = _read_json(IV_HISTORY_PATH)
            entries = cache.get(symbol)
            if not isinstance(entries, list):
                entries = []

            clean_entries: list[dict] = []
            prior: list[float] = []
            for x in entries:
                if not isinstance(x, dict) or not x.get("date"):
                    continue
                d_str = str(x["date"])[:10]
                try:
                    d_obj = date.fromisoformat(d_str)
                except ValueError:
                    continue
                if not is_b3_business_day(d_obj):
                    continue
                iv_val = float(x.get("iv") or 0.0)
                if iv_val <= 0.0:
                    continue
                clean_entries.append(x)
                if d_str < today_iso:
                    prior.append(iv_val)

            prior = prior[-60:]
            iv_rank = round((sum(1 for v in prior if v <= atm_iv) / len(prior)) * 100.0, 1) if len(prior) >= 10 else 50.0

            can_record = (
                is_iv_history_recording_window(dt_now)
                and str(data_source) == "MT5_LIVE"
                and bool(book_ok)
                and 15 <= int(bdays) <= 28
                and float(atm_iv or 0.0) > 0.0
            )
            if can_record:
                rec = {"date": today_iso, "iv": round(float(atm_iv), 2), "bdays": int(bdays)}
                existing_idx = next(
                    (i for i, item in enumerate(clean_entries) if str(item.get("date"))[:10] == today_iso),
                    None,
                )
                changed = False
                if existing_idx is None:
                    clean_entries.append(rec)
                    changed = True
                else:
                    old_bdays = int(clean_entries[existing_idx].get("bdays") or 99)
                    if abs(int(bdays) - 21) < abs(old_bdays - 21):
                        clean_entries[existing_idx] = rec
                        changed = True
                if changed:
                    clean_entries.sort(key=lambda item: str(item.get("date"))[:10])
                    cache[symbol] = clean_entries[-60:]
                    _write_json(IV_HISTORY_PATH, cache)
            return iv_rank

    def _evaluate_validated_setups_4y(
        self,
        *,
        symbol: str,
        spot: float,
        expiry_iso: str = "",
        bdays: int,
        atm: float,
        atm_iv: float,
        rv20: float,
        vrp: float,
        iv_rank60: float,
        asset_tier: str,
        trend: dict,
        strikes: list[float],
        expiries_meta: list[dict],
        t_years: float,
        em_frac: float,
        has_price_fn,
        pick_strike_fn,
        make_leg_fn,
        z_prob_fn,
        data_source: str = "MT5_EOD",
    ) -> list[dict]:
        min_w = max(0.40, round(spot * 0.02, 2))
        step_target = max(min_w, round(spot * 0.04, 2))

        def _in_dte_ranges(val: int, ranges: list[tuple[int, int]]) -> bool:
            return any(lo <= val <= hi for lo, hi in ranges)

        def _find_exp(ranges: list[tuple[int, int]], targets: list[int]) -> dict | None:
            cands = [em for em in expiries_meta if _in_dte_ranges(em["bdays"], ranges)]
            if not cands:
                return None
            return min(cands, key=lambda em: min(abs(em["bdays"] - t) for t in targets))

        def _fmt_dte_window(ranges: list[tuple[int, int]]) -> str:
            return " / ".join(f"{lo}-{hi}" for lo, hi in ranges) + " du"

        def _build_vertical_legs(typ: str, k1_target: float, k2_target: float, is_bull: bool) -> list[dict]:
            priced = [k for k in strikes if has_price_fn(k, typ)] or strikes
            if is_bull:
                k1 = pick_strike_fn([k for k in priced if k <= spot * 1.01] or priced, k1_target, typ)
                k2_cands = [k for k in priced if k >= k1 + min_w * 0.85]
                if not k2_cands:
                    return []
                k2 = pick_strike_fn(k2_cands, max(k2_target, k1 + min_w), typ, exclude={k1})
            else:
                k1 = pick_strike_fn([k for k in priced if k >= spot * 0.99] or priced, k1_target, typ)
                k2_cands = [k for k in priced if k <= k1 - min_w * 0.85]
                if not k2_cands:
                    return []
                k2 = pick_strike_fn(k2_cands, min(k2_target, k1 - min_w), typ, exclude={k1})
            if abs(k2 - k1) < min_w * 0.85:
                return []
            return [make_leg_fn(k1, typ, "BUY"), make_leg_fn(k2, typ, "SELL")]

        def _build_bull_otm_legs() -> list[dict]:
            priced = [k for k in strikes if has_price_fn(k, "CE")] or strikes
            otm_cands = [k for k in priced if k >= spot * 1.005]
            if not otm_cands:
                return []
            k1 = pick_strike_fn(otm_cands, spot * 1.02, "CE")
            k2_cands = [k for k in priced if k >= k1 + min_w * 0.85]
            if not k2_cands:
                return []
            k2 = pick_strike_fn(k2_cands, max(k1 + step_target, k1 + min_w), "CE", exclude={k1})
            if abs(k2 - k1) < min_w * 0.85:
                return []
            return [make_leg_fn(k1, "CE", "BUY"), make_leg_fn(k2, "CE", "SELL")]

        def _pack_setup(
            setup_id: str,
            name: str,
            short_label: str,
            category: str,
            dte_ranges: list[tuple[int, int]],
            dte_targets: list[int],
            legs: list[dict],
            is_straddle: bool,
            criteria: list[dict],
            exit_rule: str,
            bt_stats: dict,
        ) -> dict:
            dte_ok = _in_dte_ranges(bdays, dte_ranges)
            sugg = None if dte_ok else _find_exp(dte_ranges, dte_targets)

            debit = 0.0
            width = 0.0
            max_profit = None
            max_loss = None
            rr_ratio = None
            breakevens: list[float] = []
            pop = None
            greeks = {"delta": 0.0, "gamma": 0.0, "theta": 0.0, "vega": 0.0}
            legs_ok = False

            if legs:
                net_debit = sum(l["price"] * (1.0 if l["action"] == "BUY" else -1.0) for l in legs)
                if is_straddle:
                    if net_debit >= 0.08:
                        legs_ok = True
                        debit = round(net_debit, 2)
                        max_loss = debit
                        lo_k = min(l["strike"] for l in legs)
                        hi_k = max(l["strike"] for l in legs)
                        be1, be2 = max(lo_k - debit, 0.01), hi_k + debit
                        breakevens = [round(be1, 2), round(be2, 2)]
                        if em_frac > 0:
                            zp = 1.0 - norm_cdf(math.log(be2 / spot) / em_frac)
                            pop = max(0, min(100, round(min(100.0, zp * 2.0 * 100.0))))
                elif len(legs) == 2:
                    width = round(abs(legs[1]["strike"] - legs[0]["strike"]), 2)
                    if 0.04 <= net_debit <= width - 0.02:
                        legs_ok = True
                        debit = round(net_debit, 2)
                        max_loss = debit
                        max_profit = round(width - debit, 2)
                        rr_ratio = round(max_profit / max(max_loss, 0.01), 2)
                        if legs[0]["type"] == "CE":
                            be = legs[0]["strike"] + debit
                            breakevens = [round(be, 2)]
                            p_raw = z_prob_fn([be], above=True)
                        else:
                            be = max(legs[0]["strike"] - debit, 0.01)
                            breakevens = [round(be, 2)]
                            p_raw = z_prob_fn([be], above=False)
                        if p_raw is not None:
                            pop = max(0, min(100, round(p_raw)))

                for l in legs:
                    gl = bs_greeks(spot, l["strike"], t_years, l["iv"] or atm_iv, l["type"])
                    sign = 1.0 if l["action"] == "BUY" else -1.0
                    for gk in greeks:
                        greeks[gk] += sign * gl[gk]

            audit = _compute_book_audit(legs if legs_ok else [], data_source, unit="DEBIT")
            setup_criteria = list(criteria)
            if data_source != "B3_EOD_FALLBACK" and is_b3_live_hours():
                setup_criteria.append(
                    {
                        "label": "Book 2 pontas ativo",
                        "ok": bool(audit["book_executable"]),
                        "actual": audit["book_status"],
                    }
                )

            all_ok = all(c["ok"] for c in setup_criteria) and legs_ok
            if all_ok:
                status = "ACTIVE"
            elif not dte_ok:
                status = "OTHER_DTE"
            else:
                status = "WATCH"

            priority_rank = VALIDATED_SETUP_PRIORITY.get(setup_id, 99)
            symbol_rank = SYMBOL_LIQUIDITY_PRIORITY.get(symbol, 99)
            if setup_id == "BT_BULL_CALL_OTM_15_35DU" and legs_ok:
                tp_target_debit = round(min(debit * 2.00, max(width - 0.01, debit * 1.10)), 2)
            elif is_straddle and legs_ok:
                tp_target_debit = round(debit * 1.50, 2)
            elif legs_ok and max_profit is not None:
                tp_target_debit = round(debit + 0.50 * max_profit, 2)
            else:
                tp_target_debit = None
            sl_target_debit = (
                round(debit * 0.50, 2)
                if (setup_id in ("BT_BULL_CALL_ATM_5DU", "BT_BULL_CALL_OTM_15_35DU") and legs_ok)
                else None
            )

            exp_ref = expiry_iso or datetime.now(BRT).date().isoformat()
            try:
                exit_deadline_date = subtract_business_days(
                    date.fromisoformat(exp_ref), 5 if is_straddle else 1
                ).isoformat()
            except ValueError:
                exit_deadline_date = exp_ref

            max_leg_spread_pct = (
                float(audit["max_leg_spread_pct"] or 0.0)
                if legs_ok
                else 0.0
            )
            missing_criteria_count = sum(1 for c in setup_criteria if not c["ok"])

            return {
                "id": setup_id,
                "name": name,
                "short_label": short_label,
                "category": category,
                "status": status,
                "expiry": exp_ref,
                "bdays": bdays,
                "dte_window": _fmt_dte_window(dte_ranges),
                "suggested_expiry": sugg["date"] if sugg else None,
                "suggested_bdays": sugg["bdays"] if sugg else None,
                "priority_rank": priority_rank,
                "symbol_rank": symbol_rank,
                "tp_target_debit": tp_target_debit,
                "sl_target_debit": sl_target_debit,
                "exit_deadline_date": exit_deadline_date,
                "max_leg_spread_pct": max_leg_spread_pct,
                "book_status": audit["book_status"],
                "book_executable": audit["book_executable"],
                "book_reason": audit["book_reason"],
                "net_mid": audit["net_mid"],
                "spread_cost_unit": audit["spread_cost_unit"],
                "slippage_vs_mid_pct": audit["slippage_vs_mid_pct"],
                "missing_criteria_count": missing_criteria_count,
                "criteria": setup_criteria,
                "legs": legs if legs_ok else [],
                "width": width,
                "debit": debit,
                "maxProfit": max_profit,
                "maxLoss": max_loss,
                "rr_ratio": rr_ratio,
                "breakevens": breakevens,
                "pop": pop,
                "greeks": {
                    "delta": round(greeks["delta"], 3),
                    "gamma": round(greeks["gamma"], 5),
                    "theta": round(greeks["theta"], 4),
                    "vega": round(greeks["vega"], 4),
                },
                "exit_rule": exit_rule,
                "bt_stats": bt_stats,
            }

        results: list[dict] = []

        # 1. BT_BULL_CALL_ITM_15DU (BT: DTE_15 = 13–17 du)
        dte_r1 = [(13, 17)]
        legs_1 = _build_vertical_legs("CE", spot * 0.97, spot * 1.01, is_bull=True)
        w1 = round(abs(legs_1[1]["strike"] - legs_1[0]["strike"]), 2) if len(legs_1) == 2 else 0.0
        crit_1 = [
            {"label": "Prazo 13–17 du", "ok": _in_dte_ranges(bdays, dte_r1), "actual": f"{bdays} du"},
            {"label": "VRP (IV - RV20) >= +3,0", "ok": vrp >= 3.0, "actual": f"{vrp:+.1f} pts"},
            {"label": "IV Rank 60d >= 50%", "ok": iv_rank60 >= 50.0, "actual": f"{iv_rank60:.0f}%"},
            {"label": f"Largura >= R$ {min_w * 0.85:.2f}", "ok": w1 >= min_w * 0.85, "actual": f"R$ {w1:.2f}"},
        ]
        results.append(
            _pack_setup(
                "BT_BULL_CALL_ITM_15DU",
                "Trava de Alta ITM · 15 du (Prêmio VRP)",
                "Trava Alta ITM 15du",
                "Trava Direcional",
                dte_r1,
                [15],
                legs_1,
                False,
                crit_1,
                "TP 50% do lucro máximo (ou saída em D-1)",
                {"trades": 94, "wr": 74.5, "pf_4y": 1.82, "pf_oos": 2.44, "pf_stress": 1.63, "boot_p": 0.0055},
            )
        )

        # 2. BT_BULL_CALL_ATM_5DU (BT: DTE_5 = 4–6 du)
        dte_r2 = [(4, 6)]
        legs_2 = _build_vertical_legs("CE", spot, spot + step_target, is_bull=True)
        w2 = round(abs(legs_2[1]["strike"] - legs_2[0]["strike"]), 2) if len(legs_2) == 2 else 0.0
        crit_2 = [
            {"label": "Ticket >= R$ 25,00", "ok": spot >= 25.0, "actual": f"R$ {spot:.2f}"},
            {"label": "Ativo != BOVA11 (ETF vol curta)", "ok": symbol != "BOVA11", "actual": symbol},
            {"label": "Prazo 4–6 du", "ok": _in_dte_ranges(bdays, dte_r2), "actual": f"{bdays} du"},
            {"label": "IV Rank 60d <= 35%", "ok": iv_rank60 <= 35.0, "actual": f"{iv_rank60:.0f}%"},
            {"label": "VRP <= 0,0 (vol barata)", "ok": vrp <= 0.0, "actual": f"{vrp:+.1f} pts"},
            {"label": f"Largura >= R$ {min_w * 0.85:.2f}", "ok": w2 >= min_w * 0.85, "actual": f"R$ {w2:.2f}"},
        ]
        results.append(
            _pack_setup(
                "BT_BULL_CALL_ATM_5DU",
                "Trava de Alta ATM · 5 du (Vol Comprimida)",
                "Trava Alta ATM 5du",
                "Trava Direcional",
                dte_r2,
                [5],
                legs_2,
                False,
                crit_2,
                "TP +50% do lucro máx. ou Stop -50% do risco máx. (ou D-1)",
                {"trades": 172, "wr": 44.2, "pf_4y": 1.42, "pf_oos": 1.76, "pf_stress": 1.44, "boot_p": 0.0295},
            )
        )

        # 3. BT_BEAR_PUT_ITM_5DU (BT: DTE_5 = 4–6 du)
        dte_r3 = [(4, 6)]
        legs_3 = _build_vertical_legs("PE", spot * 1.03, spot * 0.99, is_bull=False)
        w3 = round(abs(legs_3[1]["strike"] - legs_3[0]["strike"]), 2) if len(legs_3) == 2 else 0.0
        deb3 = (legs_3[0]["price"] - legs_3[1]["price"]) if len(legs_3) == 2 else 0.0
        rr3 = round((w3 - deb3) / max(deb3, 0.01), 2) if (len(legs_3) == 2 and deb3 > 0.03 and w3 > deb3) else 0.0
        crit_3 = [
            {"label": "Ticket >= R$ 25,00", "ok": spot >= 25.0, "actual": f"R$ {spot:.2f}"},
            {"label": "Prazo 4–6 du", "ok": _in_dte_ranges(bdays, dte_r3), "actual": f"{bdays} du"},
            {"label": "R/R >= 0,85 (débito <= 54% larg.)", "ok": rr3 >= 0.85, "actual": f"{rr3:.2f}x"},
            {"label": f"Largura >= R$ {min_w * 0.85:.2f}", "ok": w3 >= min_w * 0.85, "actual": f"R$ {w3:.2f}"},
        ]
        results.append(
            _pack_setup(
                "BT_BEAR_PUT_ITM_5DU",
                "Trava de Baixa ITM · 5 du (R/R Assimétrico)",
                "Trava Baixa ITM 5du",
                "Trava Direcional",
                dte_r3,
                [5],
                legs_3,
                False,
                crit_3,
                "TP 50% do lucro máximo (ou saída em D-1)",
                {"trades": 161, "wr": 62.1, "pf_4y": 1.57, "pf_oos": 1.72, "pf_stress": 1.40, "boot_p": 0.0155},
            )
        )

        # 4. BT_LONG_STRADDLE_35DU (BT: DTE_21 = 19–24 du e DTE_35 = 30–45 du + slope5)
        dte_r4 = [(19, 24), (30, 45)]
        e20 = trend.get("ema20")
        e50 = trend.get("ema50")
        slope5 = trend.get("slope5")
        trend_bull = bool(
            trend.get("available")
            and e20 is not None
            and e50 is not None
            and slope5 is not None
            and spot > e20 > e50
            and slope5 > 0
        )
        trend_bear = bool(
            trend.get("available")
            and e20 is not None
            and e50 is not None
            and slope5 is not None
            and spot < e20 < e50
            and slope5 < 0
        )
        has_trend = trend_bull or trend_bear
        if trend_bull:
            trend_actual = f"Alta (slope5 {slope5:+.2f}%)"
        elif trend_bear:
            trend_actual = f"Baixa (slope5 {slope5:+.2f}%)"
        elif slope5 is None:
            trend_actual = "Não (sem slope5)"
        else:
            trend_actual = f"Não (slope5 {slope5:+.2f}%)"
        legs_4 = [make_leg_fn(atm, "CE", "BUY"), make_leg_fn(atm, "PE", "BUY")]
        crit_4 = [
            {"label": "Ticket >= R$ 25,00", "ok": spot >= 25.0, "actual": f"R$ {spot:.2f}"},
            {"label": "Prazo 19–24 ou 30–45 du", "ok": _in_dte_ranges(bdays, dte_r4), "actual": f"{bdays} du"},
            {"label": "Tendência EMA 20/50 + slope5", "ok": has_trend, "actual": trend_actual},
            {"label": "IV Rank >= 50% ou VRP >= +2", "ok": (iv_rank60 >= 50.0 or vrp >= 2.0), "actual": f"IVR {iv_rank60:.0f}% / VRP {vrp:+.1f}"},
        ]
        results.append(
            _pack_setup(
                "BT_LONG_STRADDLE_35DU",
                "Long Straddle · 21–35 du (Tendência + Vol)",
                "Straddle 21-35du",
                "Volatilidade",
                dte_r4,
                [21, 35],
                legs_4,
                True,
                crit_4,
                "TP +50% do débito ou encerrar com 5 du restantes",
                {"trades": 122, "wr": 59.8, "pf_4y": 2.15, "pf_oos": 2.85, "pf_stress": 2.58, "boot_p": 0.0001},
            )
        )

        # 5. BT_BULL_CALL_OTM_15_35DU (BT: DTE_15 = 13–17, DTE_21 = 19–24, DTE_35 = 30–45 du)
        dte_r5 = [(13, 17), (19, 24), (30, 45)]
        legs_5 = _build_bull_otm_legs()
        w5 = round(abs(legs_5[1]["strike"] - legs_5[0]["strike"]), 2) if len(legs_5) == 2 else 0.0
        crit_5 = [
            {"label": "Ticket >= R$ 25,00", "ok": spot >= 25.0, "actual": f"R$ {spot:.2f}"},
            {"label": "Prazo 13–17, 19–24 ou 30–45 du", "ok": _in_dte_ranges(bdays, dte_r5), "actual": f"{bdays} du"},
            {"label": "VRP (IV - RV20) >= +3,0", "ok": vrp >= 3.0, "actual": f"{vrp:+.1f} pts"},
            {"label": "IV Rank 60d >= 50%", "ok": iv_rank60 >= 50.0, "actual": f"{iv_rank60:.0f}%"},
            {"label": f"Largura >= R$ {min_w * 0.85:.2f}", "ok": w5 >= min_w * 0.85, "actual": f"R$ {w5:.2f}"},
        ]
        results.append(
            _pack_setup(
                "BT_BULL_CALL_OTM_15_35DU",
                "Trava de Alta OTM · 15–35 du (Assimetria + VRP)",
                "Trava Alta OTM 15-35du",
                "Trava OTM",
                dte_r5,
                [15, 21, 35],
                legs_5,
                False,
                crit_5,
                "TP +100% do débito ou Stop -50% do débito (ou D-1)",
                {"trades": 76, "wr": 59.2, "pf_4y": 2.47, "pf_oos": 2.64, "pf_stress": 2.14, "boot_p": 0.0005},
            )
        )

        status_order = {"ACTIVE": 0, "WATCH": 1, "OTHER_DTE": 2}
        results.sort(key=lambda r: (status_order[r["status"]], r["priority_rank"]))
        return results

    # ── Cotações Leves (Mark-to-Market de Posições Abertas) ──────────────────
    def fetch_ticker_quotes(self, tickers: list[str], mt5_lock=None, include_book: bool = True) -> dict:
        clean_tks: list[str] = []
        seen: set[str] = set()
        for raw_t in tickers or []:
            tk = str(raw_t or "").strip().upper()
            if 4 <= len(tk) <= 12 and tk.isalnum() and tk not in seen:
                seen.add(tk)
                clean_tks.append(tk)
            if len(clean_tks) >= 24:
                break

        now_ts = time.time()
        now_brt = datetime.now(BRT)
        now_brt_naive = now_brt.replace(tzinfo=None)
        quotes_out: dict[str, dict] = {}
        missing: list[str] = []

        with self._lock:
            for tk in clean_tks:
                hit = self._quotes_cache.get(tk)
                if hit and (now_ts - hit[0] < 15.0):
                    quotes_out[tk] = hit[1]
                else:
                    missing.append(tk)

        if missing:
            live_hours = is_b3_live_hours(now_brt)
            still_missing: list[str] = []
            mt5_ok = False
            try:
                with _acquire_lock_timeout(mt5_lock, timeout=2.0) as ok_lock:
                    mt5_ok = bool(ok_lock and self._ensure_mt5(allow_init=(mt5_lock is None)))
                    if mt5_ok:
                        book_map = self._fetch_mt5_book_top(missing) if (live_hours and include_book) else {}
                        for tk in missing:
                            try:
                                info = mt5.symbol_info(tk)
                                if info is None or not getattr(info, "select", False):
                                    mt5.symbol_select(tk, True)
                                    info = mt5.symbol_info(tk)
                                tick = mt5.symbol_info_tick(tk)
                                s_last = float(getattr(info, "last", 0.0) or 0.0) if info is not None else 0.0
                                s_close = float(getattr(info, "session_close", 0.0) or 0.0) if info is not None else 0.0
                                d1_close = s_last if s_last > 0.0 else s_close

                                tick_dt = _decode_mt5_tick_brt(getattr(tick, "time", 0)) if tick is not None else None
                                is_today = bool(tick_dt is not None and tick_dt.date() == now_brt.date())
                                tick_age_sec = max(0, int((now_brt_naive - tick_dt).total_seconds())) if is_today else None
                                tick_time_str = (
                                    tick_dt.strftime("%H:%M:%S")
                                    if is_today
                                    else (tick_dt.strftime("%Y-%m-%d %H:%M") if tick_dt is not None else None)
                                )

                                bk = book_map.get(tk, {})
                                b_qty = int(bk.get("bid_qty") or 0)
                                a_qty = int(bk.get("ask_qty") or 0)
                                bk_bid = float(bk.get("bid") or 0.0)
                                bk_ask = float(bk.get("ask") or 0.0)

                                bid = ask = last = mid_px = 0.0
                                q_status = "NONE"
                                spread_pct: float | None = None

                                if live_hours and tick is not None and is_today:
                                    tb = float(getattr(tick, "bid", 0.0) or 0.0)
                                    ta = float(getattr(tick, "ask", 0.0) or 0.0)
                                    tl = float(getattr(tick, "last", 0.0) or 0.0)
                                    if include_book and bk:
                                        if bk.get("bid_levels", 0) > 0 and bk.get("ask_levels", 0) > 0 and bk_bid > 0.0 and bk_ask >= bk_bid:
                                            tb, ta = bk_bid, bk_ask
                                        elif bk.get("has_book"):
                                            tb, ta = bk_bid, bk_ask

                                    if tb > 0.0 and ta > 0.0 and ta >= tb:
                                        bid, ask = tb, ta
                                        mid_px = round((tb + ta) / 2.0, 4)
                                        last = tl if tl > 0.0 else mid_px
                                        q_status = "LIVE_BOOK"
                                        spread_pct = round(((ta - tb) / mid_px) * 100.0, 1) if mid_px > 0 else None
                                    elif tl > 0.0:
                                        bid = tb if tb > 0.0 else 0.0
                                        ask = ta if ta > 0.0 else 0.0
                                        last = tl
                                        mid_px = tl
                                        q_status = "LAST_ONLY"
                                    elif d1_close > 0.0:
                                        last = mid_px = d1_close
                                        q_status = "EOD_STALE"
                                else:
                                    hist_tl = float(getattr(tick, "last", 0.0) or 0.0) if tick is not None else 0.0
                                    ref_px = d1_close if d1_close > 0.0 else hist_tl
                                    if ref_px > 0.0:
                                        last = mid_px = ref_px
                                        q_status = "EOD_STALE"

                                if mid_px > 0.0 or (bid > 0.0 and ask > 0.0):
                                    qobj = {
                                        "ticker": tk,
                                        "bid": round(bid, 2),
                                        "ask": round(ask, 2),
                                        "mid": round(mid_px, 2),
                                        "last": round(last, 2),
                                        "bid_qty": b_qty,
                                        "ask_qty": a_qty,
                                        "spread_pct": spread_pct,
                                        "quote_status": q_status,
                                        "tick_time": tick_time_str,
                                        "tick_age_sec": tick_age_sec,
                                        "source": "MT5_LIVE" if q_status == "LIVE_BOOK" else ("MT5_LAST" if q_status == "LAST_ONLY" else "MT5_EOD"),
                                    }
                                    quotes_out[tk] = qobj
                                    with self._lock:
                                        self._quotes_cache[tk] = (time.time(), qobj)
                                else:
                                    still_missing.append(tk)
                            except Exception:
                                still_missing.append(tk)
                    else:
                        still_missing = list(missing)
            except Exception:
                still_missing = [tk for tk in missing if tk not in quotes_out]

            if still_missing:
                qcache = _read_json(QUOTES_CACHE_PATH)
                flat_cache: dict[str, dict] = {}
                for box in qcache.values():
                    if isinstance(box, dict):
                        for ctk, cval in box.items():
                            if isinstance(cval, dict):
                                flat_cache[str(ctk).upper()] = cval
                for tk in still_missing:
                    cval = flat_cache.get(tk)
                    if not cval:
                        continue
                    px = float(cval.get("last") or 0.0)
                    bid = float(cval.get("bid") or 0.0)
                    ask = float(cval.get("ask") or 0.0)
                    mid_px = round((bid + ask) / 2.0, 4) if (bid > 0 and ask >= bid) else (px or max(bid, ask))
                    if mid_px > 0:
                        spread_pct = (
                            round(((ask - bid) / mid_px) * 100.0, 1)
                            if (bid > 0 and ask >= bid and mid_px > 0)
                            else None
                        )
                        qobj = {
                            "ticker": tk,
                            "bid": round(bid, 2),
                            "ask": round(ask, 2),
                            "mid": round(mid_px, 2),
                            "last": round(px or mid_px, 2),
                            "bid_qty": 0,
                            "ask_qty": 0,
                            "spread_pct": spread_pct,
                            "quote_status": "EOD_STALE",
                            "tick_time": None,
                            "tick_age_sec": None,
                            "source": "CACHE_EOD",
                        }
                        quotes_out[tk] = qobj
                        with self._lock:
                            self._quotes_cache[tk] = (time.time(), qobj)

        return {
            "ok": True,
            "quotes": quotes_out,
            "timestamp": now_brt.strftime("%d/%m/%Y %H:%M:%S BRT"),
        }

    # ── Screener dos 10 ativos (Multi-Vencimento para Setups Validados) ──────
    def run_screener(
        self,
        symbols: list[str] | None = None,
        force: bool = False,
        force_fallback: bool = False,
        mt5_lock=None,
    ) -> dict:
        now_ts = time.time()
        screener_ttl = 180.0 if is_b3_live_hours() else 1800.0
        if not force and not force_fallback and symbols is None:
            with self._lock:
                if self._screener_cache and (now_ts - self._screener_cache[0] < screener_ttl):
                    return self._screener_cache[1]

        target_syms = symbols or DEFAULT_SYMBOLS
        rows: list[dict] = []
        errors: list[str] = []
        validated_opportunities: list[dict] = []
        near_opportunities: list[dict] = []
        status_rank = {"ACTIVE": 0, "WATCH": 1, "OTHER_DTE": 2}

        for sym in target_syms:
            try:
                d = self.analyze(
                    sym,
                    lite=True,
                    force=force,
                    force_fallback=force_fallback,
                    mt5_lock=mt5_lock,
                )
                exp_meta = d.get("expiries_meta") or []
                windows = [(13, 17, 15)]
                if float(d["spot"]) >= 25.0:
                    windows.extend([(4, 6, 5), (19, 24, 21), (30, 45, 35)])

                extra_exps: list[str] = []
                for lo, hi, tgt in windows:
                    cands = [em for em in exp_meta if lo <= em.get("bdays", -1) <= hi]
                    if cands:
                        best_em = min(
                            cands,
                            key=lambda em: (0 if em.get("kind") == "Mensal" else 1, abs(em["bdays"] - tgt)),
                        )
                        if best_em["date"] != d["expiry"] and best_em["date"] not in extra_exps:
                            extra_exps.append(best_em["date"])

                analyses = [d]
                for ex_iso in extra_exps:
                    try:
                        d_ex = self.analyze(
                            sym,
                            expiry=ex_iso,
                            lite=True,
                            force=force,
                            force_fallback=force_fallback,
                            mt5_lock=mt5_lock,
                        )
                        analyses.append(d_ex)
                    except Exception:
                        pass

                best_by_setup: dict[str, tuple[dict, dict]] = {}
                for an in analyses:
                    for vs in an.get("validated_setups", []):
                        sid = vs["id"]
                        prev = best_by_setup.get(sid)
                        if prev is None:
                            best_by_setup[sid] = (vs, an)
                        else:
                            cur_key = (status_rank.get(vs["status"], 9), vs.get("missing_criteria_count", 9))
                            prev_key = (status_rank.get(prev[0]["status"], 9), prev[0].get("missing_criteria_count", 9))
                            if cur_key < prev_key:
                                best_by_setup[sid] = (vs, an)

                active_details = []
                for vs, an in best_by_setup.values():
                    if vs["status"] == "ACTIVE":
                        active_details.append(
                            {
                                "id": vs["id"],
                                "short_label": vs["short_label"],
                                "expiry": an["expiry"],
                                "bdays": an["bdays"],
                                "priority_rank": vs.get("priority_rank", 99),
                            }
                        )
                        validated_opportunities.append(
                            {
                                **vs,
                                "symbol": sym,
                                "spot": an["spot"],
                                "expiry": an["expiry"],
                                "bdays": an["bdays"],
                                "atm_iv": an["atm_iv"],
                                "rv20": an.get("rv20"),
                                "vrp": an.get("vrp"),
                                "iv_rank60": an.get("iv_rank60"),
                                "asset_tier": an.get("asset_tier"),
                                "data_source": an["data_source"],
                            }
                        )
                    elif (
                        vs["status"] == "WATCH"
                        and vs.get("missing_criteria_count", 9) == 1
                        and vs.get("legs")
                        and not (sym == "BOVA11" and vs["id"] == "BT_BULL_CALL_ATM_5DU")
                    ):
                        near_opportunities.append(
                            {
                                **vs,
                                "symbol": sym,
                                "spot": an["spot"],
                                "expiry": an["expiry"],
                                "bdays": an["bdays"],
                                "atm_iv": an["atm_iv"],
                                "rv20": an.get("rv20"),
                                "vrp": an.get("vrp"),
                                "iv_rank60": an.get("iv_rank60"),
                                "asset_tier": an.get("asset_tier"),
                                "data_source": an["data_source"],
                            }
                        )

                active_details.sort(key=lambda x: (x["priority_rank"], x["expiry"]))
                val_active = [ad["short_label"] for ad in active_details]

                rec = next((s for s in d["strategies"] if s["fit"] == "recommended"), None)
                top = rec or (d["strategies"][0] if d["strategies"] else None)
                rows.append(
                    {
                        "symbol": sym,
                        "spot": d["spot"],
                        "chg1d": d.get("trend", {}).get("chg1d"),
                        "view": d["view"],
                        "view_label": d["view_label"],
                        "conf": d["confidence"],
                        "pcr": d["pcr"],
                        "atm_iv": d["atm_iv"],
                        "rv20": d.get("rv20"),
                        "vrp": d.get("vrp"),
                        "iv_rank60": d.get("iv_rank60"),
                        "asset_tier": d.get("asset_tier"),
                        "validated_active": val_active,
                        "validated_active_details": active_details,
                        "validated_active_count": len(val_active),
                        "em_pct": d["em_pct"],
                        "dte": d["dte"],
                        "bdays": d["bdays"],
                        "expiry": d["expiry"],
                        "support": d["support"],
                        "resistance": d["resistance"],
                        "top_strategy": top["name"] if top else "—",
                        "top_strategy_fit": top["fit"] if top else "viable",
                        "event": d["event"],
                        "data_source": d["data_source"],
                    }
                )
            except Exception as exc:
                errors.append(f"{sym}: {exc}")
            if not force_fallback:
                time.sleep(0.02)

        validated_opportunities.sort(
            key=lambda x: (x.get("priority_rank", 99), x.get("symbol_rank", 99), x.get("expiry", ""))
        )
        near_opportunities.sort(
            key=lambda x: (x.get("priority_rank", 99), x.get("symbol_rank", 99), x.get("expiry", ""))
        )
        rows.sort(key=lambda r: (-r["validated_active_count"], -r["conf"], r["symbol"]))

        out = {
            "ok": True,
            "symbols": target_syms,
            "rows": rows,
            "validated_opportunities": validated_opportunities,
            "near_opportunities": near_opportunities[:10],
            "errors": errors,
            "generated": datetime.now(BRT).strftime("%d/%m/%Y %H:%M:%S BRT"),
        }
        if not force_fallback and symbols is None:
            with self._lock:
                self._screener_cache = (time.time(), out)
        return out

    # ── Contexto de Opções BOVA11 para o Painel WIN (Termômetro Visual) ───────
    def _bova_skew_rank_and_update(
        self,
        skew_val: float | None,
        *,
        data_source: str = "MT5_EOD",
        book_ok: bool = False,
        now_brt: datetime | None = None,
    ) -> float | None:
        dt_now = now_brt or datetime.now(BRT)
        today_iso = dt_now.date().isoformat()
        with self._disk_lock:
            cache = _read_json(BOVA_SKEW_HISTORY_PATH)
            entries = cache.get("BOVA11")
            if not isinstance(entries, list):
                entries = []

            clean_entries: list[dict] = []
            prior: list[float] = []
            for x in entries:
                if not isinstance(x, dict) or not x.get("date") or x.get("skew") is None:
                    continue
                d_str = str(x["date"])[:10]
                try:
                    d_obj = date.fromisoformat(d_str)
                except ValueError:
                    continue
                if not is_b3_business_day(d_obj):
                    continue
                clean_entries.append(x)
                if d_str < today_iso:
                    prior.append(float(x["skew"]))

            prior = prior[-60:]
            pct = (
                round((sum(1 for v in prior if v <= skew_val) / len(prior)) * 100.0, 1)
                if (skew_val is not None and len(prior) >= 10)
                else None
            )
            can_record = (
                skew_val is not None
                and is_iv_history_recording_window(dt_now)
                and str(data_source) == "MT5_LIVE"
                and bool(book_ok)
            )
            if can_record and not any(str(item.get("date"))[:10] == today_iso for item in clean_entries):
                clean_entries.append({"date": today_iso, "skew": round(float(skew_val), 2)})
                clean_entries.sort(key=lambda item: str(item.get("date"))[:10])
                cache["BOVA11"] = clean_entries[-60:]
                _write_json(BOVA_SKEW_HISTORY_PATH, cache)
            return pct

    def get_win_options_context(
        self,
        force: bool = False,
        force_fallback: bool = False,
        mt5_lock=None,
    ) -> dict:
        now_ts = time.time()
        ctx_ttl = 60.0 if is_b3_live_hours() else 1800.0
        if not force and not force_fallback:
            with self._lock:
                if self._win_ctx_cache and (now_ts - self._win_ctx_cache[0] < ctx_ttl):
                    return self._win_ctx_cache[1]

        d_near = self.analyze(
            "BOVA11",
            lite=True,
            force=force,
            force_fallback=force_fallback,
            mt5_lock=mt5_lock,
        )
        exp_meta = d_near.get("expiries_meta") or []
        cands = [em for em in exp_meta if 10 <= em.get("bdays", -1) <= 45]
        if not cands:
            cands = [em for em in exp_meta if 5 <= em.get("bdays", -1) <= 60]
        chosen_exp = min(cands, key=lambda em: abs(em["bdays"] - 21))["date"] if cands else d_near["expiry"]

        d = (
            d_near
            if chosen_exp == d_near["expiry"]
            else self.analyze(
                "BOVA11",
                expiry=chosen_exp,
                lite=True,
                force=force,
                force_fallback=force_fallback,
                mt5_lock=mt5_lock,
            )
        )

        spot = float(d["spot"])
        bdays = int(d["bdays"])
        t_yr = max(bdays, 1) / TRADING_DAYS_YEAR
        all_px = d.get("all_prices") or []

        puts = [(float(k), float(pe)) for k, _, pe in all_px if pe and pe > 0 and k <= spot * 1.005]
        calls = [(float(k), float(ce)) for k, ce, _ in all_px if ce and ce > 0 and k >= spot * 0.995]
        skew_5pct: float | None = None
        skew_book_ok = False
        if puts and calls and spot > 0:
            pk, p_px = min(puts, key=lambda x: abs(x[0] - spot * 0.95))
            ck, c_px = min(calls, key=lambda x: abs(x[0] - spot * 1.05))
            iv_p = implied_vol_bs(p_px, spot, pk, t_yr, False)
            iv_c = implied_vol_bs(c_px, spot, ck, t_yr, True)
            if 3.0 <= iv_p <= 150.0 and 3.0 <= iv_c <= 150.0:
                skew_5pct = round(iv_p - iv_c, 2)
                chain_by_k = {round(float(row.get("strike") or 0.0), 2): row for row in (d.get("option_chain") or []) if isinstance(row, dict)}
                pe_row = (chain_by_k.get(round(pk, 2)) or {}).get("pe") or {}
                ce_row = (chain_by_k.get(round(ck, 2)) or {}).get("ce") or {}
                skew_book_ok = (
                    str(d.get("data_source")) == "MT5_LIVE"
                    and pe_row.get("quote_status") == "LIVE_BOOK"
                    and ce_row.get("quote_status") == "LIVE_BOOK"
                )

        skew_pct60 = self._bova_skew_rank_and_update(
            skew_5pct,
            data_source=str(d.get("data_source") or "MT5_EOD"),
            book_ok=skew_book_ok,
        )
        iv_atm = float(d["atm_iv"])
        rv20 = float(d["rv20"])
        vrp = float(d["vrp"])
        ivr60 = float(d["iv_rank60"])
        implied_daily_range_pct = round(iv_atm / math.sqrt(TRADING_DAYS_YEAR), 2)

        if implied_daily_range_pct >= 1.25 or ivr60 >= 66.0:
            range_regime = "ALTA"
            range_label = "Amplitude Alta"
            range_note = "Energia alta: favorece alongar alvos até Wall W2/W3 (hist. range 2,09% · 88% perna limpa)"
        elif implied_daily_range_pct < 1.00 or ivr60 <= 33.0:
            range_regime = "COMPRIMIDA"
            range_label = "Vol Comprimida"
            range_note = "Vol comprimida: preferir realizações mais curtas em W1/MidWall (hist. range 1,68%)"
        else:
            range_regime = "NORMAL"
            range_label = "Amplitude Normal"
            range_note = "Amplitude padrão: operar alvos estruturais normais (W1/W2)"

        if vrp <= 0.0:
            vrp_regime = "NEGATIVO"
            vrp_label = "VRP <= 0 (Tendência ativa)"
        else:
            vrp_regime = "POSITIVO"
            vrp_label = "VRP > 0 (Opções c/ prêmio)"

        skew_alert = bool(skew_pct60 is not None and skew_pct60 >= 75.0)
        skew_note = "Skew >= P75: atenção a risco de pregão travado/serrado nos 2 lados" if skew_alert else ""

        payload = {
            "ok": True,
            "symbol": "BOVA11",
            "expiry": d["expiry"],
            "bdays": bdays,
            "bova_spot": round(spot, 2),
            "iv_atm": round(iv_atm, 2),
            "rv20": round(rv20, 2),
            "vrp": round(vrp, 2),
            "iv_rank60": round(ivr60, 1),
            "implied_daily_range_pct": implied_daily_range_pct,
            "skew_5pct": skew_5pct,
            "skew_pct60": skew_pct60,
            "range_regime": range_regime,
            "range_label": range_label,
            "range_note": range_note,
            "vrp_regime": vrp_regime,
            "vrp_label": vrp_label,
            "skew_alert": skew_alert,
            "skew_note": skew_note,
            "data_source": d["data_source"],
            "timestamp": d["timestamp"],
        }
        if not force_fallback:
            with self._lock:
                self._win_ctx_cache = (time.time(), payload)
        return payload

    def get_validated_equity_curves(self) -> dict:
        """Retorna séries diárias de capital (2023–2026) dos 5 setups validados e do portfólio Cap-6."""
        if not os.path.isfile(EQUITY_CURVES_PATH):
            return {"ok": False, "error": "Arquivo de curvas de capital ainda não foi gerado."}
        try:
            mtime = os.path.getmtime(EQUITY_CURVES_PATH)
        except OSError:
            mtime = 0.0
        with self._lock:
            if self._equity_curves_cache and self._equity_curves_cache[0] == mtime:
                return self._equity_curves_cache[1]
        data = _read_json(EQUITY_CURVES_PATH)
        if not isinstance(data, dict) or not data.get("strategies"):
            return {"ok": False, "error": "Falha ao carregar curvas de capital validadas."}
        payload = {"ok": True, **data}
        with self._lock:
            self._equity_curves_cache = (mtime, payload)
        return payload


b3_options_strategy_radar_singleton = B3OptionsStrategyRadar()
