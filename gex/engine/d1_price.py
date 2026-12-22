"""Previous-session 16:55 close used by the daily Walls (WIN, IBOV and WDO), with automatic recovery.

Convention (same as Miqueias): the Walls of session D use the close of the M5 bar that opens at 16:55 on D-1.

Why this exists: at 07:30 the MT5 history is sometimes still behind. On 30/11/2026 the WDO used the 16:55 of 26/11
(5783.00 instead of 5550.50, Walls 232 points off) and on 27/11 the WIN was estimated from Yahoo's IBOV times an old
factor. A wrong price must never reach the calculation, so the price comes from a cascade of sources, and every
source must deliver the 16:55 bar of the expected date itself (never a daily close, a last tick or a bar from another
day):

1. ``d1_close_prices.json``: written every evening (18:50 and 20:30) while the bar certainly exists, crossing the MT5
   bar with the bar the flow engine (server.py) built live during the session. The evening run also fills days that
   were left without a price (self-healing).
2. The exact MT5 bar, with retries while the terminal syncs.
3. The M5 bar of the flow engine for that date (WIN and WDO only), when it is for the same contract.

Only when every source fails the caller refuses to calculate (``StaleMarketData``) and the timer tries again.

Run in the mt5-a container (Wine Python):  python -m gex.engine.d1_price snapshot [--date AAAA-MM-DD] [--backfill N]
"""
from __future__ import annotations

import argparse
import calendar
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.request
from dataclasses import dataclass
from typing import Optional

_HERE = os.path.dirname(os.path.abspath(__file__))
PRICES_PATH = os.environ.get("MW_D1_PRICES_PATH", os.path.join(_HERE, "..", "data", "d1_close_prices.json"))
ENGINE_URL = os.environ.get("MW_ENGINE_URL", "http://127.0.0.1:8080")

BAR_HOUR, BAR_MINUTE = 16, 55
# one price tick of each market: two sources must agree within it
TOLERANCE = {"WIN": 5.0, "IBOV": 1.0, "WDO": 0.5}
CONTRACT_RE = re.compile(r"\b((?:WIN|WDO)[FGHJKMNQUVXZ]\d{2})\b")


def asset_of(symbol: str) -> str:
    s = (symbol or "").upper()
    if s.startswith("WIN"):
        return "WIN"
    if s.startswith("WDO"):
        return "WDO"
    return "IBOV" if s.startswith("IBOV") else s


def bar_ts(day: dt.date, hour: int = BAR_HOUR, minute: int = BAR_MINUTE) -> int:
    """MT5 bar times are the broker clock (BRT) written as if it were UTC."""
    return calendar.timegm((day.year, day.month, day.day, hour, minute, 0))


def _bar_date(ts) -> dt.date:
    return dt.datetime.fromtimestamp(int(ts), dt.timezone.utc).date()


@dataclass
class D1Close:
    symbol: str
    day: dt.date
    close: float
    bar_ts: int
    source: str


# ---------------------------------------------------------------- sources

def mt5_bar(mt5, symbol: str, day: dt.date, allow_early_close: bool = False,
            day_over: bool = False) -> Optional[tuple[float, int]]:
    """Close of the 16:55 M5 bar of ``day`` in MT5, or None.

    ``allow_early_close`` (evening only, when the day is surely over): a session that closed before 16:55 uses its last
    bar. The day counts as over when a later session exists in MT5 or ``day_over`` (the evening run of the same day,
    after the session: on a short session's own evening there is no later session yet, Miqueias' review in #7).
    In the morning this is never allowed, since a partially synced day also ends before 16:55.
    """
    try:
        mt5.symbol_select(symbol, True)
        rates = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M5, 0, 1500)
    except Exception:
        return None
    if rates is None or len(rates) == 0:
        return None
    target = bar_ts(day)
    for b in reversed(rates):
        if int(b[0]) == target:
            return float(b[4]), target
    if allow_early_close:
        same_day = [b for b in rates if _bar_date(b[0]) == day]
        later = [b for b in rates if _bar_date(b[0]) > day]
        if same_day and int(same_day[-1][0]) < target and (later or day_over):   # the day is complete
            return float(same_day[-1][4]), int(same_day[-1][0])
    return None


def mt5_bar_with_retries(mt5, symbol: str, day: dt.date, attempts: int = 6, delay: float = 5.0):
    for attempt in range(1, max(1, attempts) + 1):
        got = mt5_bar(mt5, symbol, day)
        if got is not None:
            return got
        if attempt < attempts:
            print(f"[d1_price] MT5 ainda sem a barra 16:55 de {day} para {symbol} (tentativa {attempt}/{attempts})")
            time.sleep(delay)
    return None


_ENGINE_CACHE: dict = {}


def _engine_day(base_url: str, day: dt.date, timeout: float):
    """One request per day and run: the payload carries WIN and WDO."""
    key = (base_url, day)
    if key not in _ENGINE_CACHE:
        url = f"{base_url.rstrip('/')}/api/compass/etapa1?date_str={day.isoformat()}&lite=1"
        try:
            with urllib.request.urlopen(url, timeout=timeout) as resp:
                _ENGINE_CACHE[key] = json.loads(resp.read().decode("utf-8"))
        except Exception:
            _ENGINE_CACHE[key] = None
    return _ENGINE_CACHE[key]


class StaleMarketData(RuntimeError):
    """No source has the 16:55 bar of the expected session: calculating now would use a wrong price."""


def engine_bar(symbol: str, day: dt.date, base_url: Optional[str] = None, timeout: float = 20.0) -> Optional[float]:
    """Close of the 16:55 bar the flow engine built for ``day``, only if it is the same contract."""
    asset = asset_of(symbol)
    if asset not in ("WIN", "WDO"):
        return None
    payload = _engine_day(base_url or ENGINE_URL, day, timeout)
    if not payload:
        return None
    if str(payload.get("selected_date") or "") != day.isoformat():
        return None
    block = payload.get(asset) or {}
    found = CONTRACT_RE.search(str(block.get("source") or ""))
    if not found or found.group(1) != symbol.upper():
        return None
    series = (block.get("caminho_a") or {}).get("m5_dealer_vs_flow_series") or []
    label = f"{BAR_HOUR:02d}:{BAR_MINUTE:02d}"
    for bar in series:
        if str(bar.get("time")) == label and bar.get("close"):
            return float(bar["close"])
    return None


# ---------------------------------------------------------------- stored prices

def load_prices(path: Optional[str] = None) -> dict:
    try:
        with open(path or PRICES_PATH, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_prices(data: dict, path: Optional[str] = None) -> None:
    path = path or PRICES_PATH
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, path)


def stored_close(symbol: str, day: dt.date, path: Optional[str] = None) -> Optional[tuple[float, int]]:
    entry = (load_prices(path).get(day.isoformat()) or {}).get(symbol.upper())
    if not entry or entry.get("status") not in ("confirmed", "single"):
        return None
    return float(entry["close"]), int(entry["bar_ts"])


def stored_offline(symbol: str, day: dt.date, path: Optional[str] = None) -> Optional[D1Close]:
    """Recorded 16:55 close without touching MT5: used when the terminal is closed or offline in the morning."""
    got = stored_close((symbol or "").upper(), day, path)
    return D1Close(symbol.upper(), day, got[0], got[1], "gravado") if got else None


# ---------------------------------------------------------------- morning

def resolve(mt5, symbol: str, day: dt.date, attempts: int = 6, delay: float = 5.0, use_engine: bool = True,
            path: Optional[str] = None) -> Optional[D1Close]:
    """16:55 close of ``symbol`` on ``day`` from the first source that has that exact bar, or None."""
    symbol = symbol.upper()
    got = stored_close(symbol, day, path)
    if got:
        return D1Close(symbol, day, got[0], got[1], "gravado")
    got = mt5_bar_with_retries(mt5, symbol, day, attempts, delay)
    if got:
        return D1Close(symbol, day, got[0], got[1], "mt5")
    if use_engine:
        px = engine_bar(symbol, day)
        if px:
            return D1Close(symbol, day, px, bar_ts(day), "motor")
    print(f"[d1_price] ALERTA: nenhuma fonte tem a barra 16:55 de {day} para {symbol} "
          f"(gravado, MT5 e motor). O cálculo não roda com outro preço; o timer tenta de novo.")
    return None


# ---------------------------------------------------------------- evening

SESSION_OVER = (18, 0)   # BRT: after this the session of the day is surely closed (even the after-market)


def session_over(day: dt.date, now: Optional[dt.datetime] = None) -> bool:
    """True when ``now`` (BRT wall clock) is past the end of ``day``'s session."""
    if now is None:
        now = dt.datetime.now(dt.timezone(dt.timedelta(hours=-3))).replace(tzinfo=None)
    return now >= dt.datetime(day.year, day.month, day.day, *SESSION_OVER)


def record_day(mt5, symbols: list[str], day: dt.date, data: dict, use_engine: bool = True,
               now: Optional[dt.datetime] = None) -> dict:
    """Record the 16:55 close of each symbol for ``day`` in ``data`` (in place). Returns {symbol: status}."""
    out = {}
    over = session_over(day, now)
    day_rec = data.setdefault(day.isoformat(), {})
    for symbol in symbols:
        symbol = symbol.upper()
        prev = day_rec.get(symbol) or {}
        if prev.get("status") == "confirmed":
            out[symbol] = "confirmed"
            continue
        from_mt5 = mt5_bar(mt5, symbol, day, allow_early_close=True, day_over=over)
        from_engine = engine_bar(symbol, day) if use_engine else None
        if from_mt5 is None and from_engine is None:
            out[symbol] = prev.get("status", "missing")
            continue
        tol = TOLERANCE.get(asset_of(symbol), 0.0)
        entry = {"sources": {"mt5": from_mt5[0] if from_mt5 else None, "motor": from_engine},
                 "recorded_at": dt.datetime.now().isoformat(timespec="seconds")}
        if from_mt5 and from_engine is not None and from_mt5[1] == bar_ts(day):
            if abs(from_mt5[0] - from_engine) <= tol:
                entry.update(close=from_mt5[0], bar_ts=from_mt5[1], status="confirmed")
            else:   # the sources disagree: store nothing usable, the morning reads MT5 itself
                entry.update(close=None, bar_ts=None, status="conflict")
        elif from_mt5:
            entry.update(close=from_mt5[0], bar_ts=from_mt5[1], status="single")
        else:
            entry.update(close=from_engine, bar_ts=bar_ts(day), status="single")
        if entry["status"] == "conflict" and prev.get("status") == "single":
            # a second run found a disagreement: the earlier single price is no longer trusted (the morning reads MT5
            # itself); it stays only as an audit field (Miqueias' review in #7)
            entry["previous"] = {k: v for k, v in prev.items() if k != "previous"}
        day_rec[symbol] = entry
        out[symbol] = entry["status"]
    return out


def symbols_for(day: dt.date) -> list[str]:
    """Contracts whose D-1 price the next session may need: the current ones and the ones of the next session."""
    from gex.engine.mt5_prices import (SYMBOL_IBOV, _next_b3_business_day, get_b3_expected_wdo_contract,
                                       get_b3_expected_win_contract)
    nxt = _next_b3_business_day(day)
    syms = [SYMBOL_IBOV]
    for ref in (day, nxt):
        syms.append(get_b3_expected_win_contract(ref)[0])
        syms.append(get_b3_expected_wdo_contract(ref)[0])
    return list(dict.fromkeys(s for s in syms if s))


def previous_business_days(day: dt.date, n: int) -> list[dt.date]:
    from gex.engine.mt5_prices import _is_b3_business_day
    out, cur = [], day
    while len(out) < n:
        cur -= dt.timedelta(days=1)
        if _is_b3_business_day(cur):
            out.append(cur)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Grava o fechamento 16:55 do dia (WIN, IBOV, WDO) e completa dias sem preço.")
    ap.add_argument("command", choices=["snapshot", "show"])
    ap.add_argument("--date", default="", help="dia a gravar (padrão: hoje)")
    ap.add_argument("--backfill", type=int, default=5, help="pregões anteriores a conferir e completar")
    ap.add_argument("--no-engine", action="store_true", help="não consulta as barras do motor (server.py)")
    a = ap.parse_args(argv)
    if a.command == "show":
        print(json.dumps(load_prices(), ensure_ascii=False, indent=1, sort_keys=True))
        return 0
    import MetaTrader5 as mt5
    from gex.engine.mt5_prices import MT5_PATH, _is_b3_business_day, init_mt5_robust
    day = dt.date.fromisoformat(a.date) if a.date else dt.date.today()
    if not init_mt5_robust(MT5_PATH):
        print("[d1_price] MT5 não inicializou; nada gravado")
        return 1
    try:
        data = load_prices()
        days = ([day] if _is_b3_business_day(day) else []) + previous_business_days(day, a.backfill)
        missing = 0
        for d in days:
            res = record_day(mt5, symbols_for(d), d, data, use_engine=not a.no_engine)
            print(f"[d1_price] {d}: " + ", ".join(f"{s}={v}" for s, v in res.items()))
            missing += sum(1 for v in res.values() if v in ("missing", "conflict"))
        for old in sorted(data)[:-40]:   # keep the last 40 sessions
            data.pop(old, None)
        save_prices(data)
    finally:
        mt5.shutdown()
    if missing:
        print(f"[d1_price] {missing} preço(s) ainda sem fonte confiável; a próxima rodada tenta de novo")
    return 0


if __name__ == "__main__":
    sys.exit(main())
