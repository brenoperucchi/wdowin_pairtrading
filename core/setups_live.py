"""
Ponte entre o motor ao vivo (`gex_live_dealer_engine`) e o runner único dos setups (`core/setups_runner.py`).

- Dia passado: `run_setups(dia, dia)` sem corte — idêntico ao BT.
- Pregão corrente: anexa ao cache do MT5 as barras recentes (WIN$N/WDO$N M5 e WIN$N M1, do fim do cache até agora),
  recalcula as máscaras de fluxo do dia a partir do `.min` do Profit e roda com corte = última barra M5 fechada.
Resultados ficam em cache por (data, corte), então cada barra M5 é calculada uma única vez para os dois ativos.
"""
from __future__ import annotations

import copy
import os
import threading
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional

import pandas as pd

from research import mt5_loader
from research.flow_window_asg.flow_filters import load_flow_tables

WARMUP_DAYS = 7
_DEFAULT_CSV_END = "2026-11-11"
_CSV_END_TAIL_BYTES = 16384
_csv_end_lock = threading.Lock()
_csv_end_cache: Dict[str, object] = {"key": None, "value": _DEFAULT_CSV_END}


def _read_csv_max_date(path: str) -> Optional[str]:
    """Lê a cauda do CSV e retorna a maior data válida (YYYY-MM-DD) da coluna `t`, sem carregar o arquivo inteiro."""
    try:
        if not os.path.isfile(path):
            return None
        size = os.path.getsize(path)
        if size <= 0:
            return None
        with open(path, "rb") as f:
            header_raw = f.readline()
            header_cols = [c.strip() for c in header_raw.decode("utf-8", "replace").strip().split(",")]
            if "t" not in header_cols:
                return None
            t_idx = header_cols.index("t")

            seek_pos = max(0, size - _CSV_END_TAIL_BYTES)
            f.seek(seek_pos)
            chunk = f.read().decode("utf-8", "replace")
        lines = chunk.splitlines()
        data_lines = lines[1:]
        max_day: Optional[str] = None
        for line in data_lines:
            line = line.strip()
            if not line:
                continue
            parts = line.split(",")
            if t_idx >= len(parts):
                continue
            day_str = parts[t_idx].strip()[:10]
            if len(day_str) != 10:
                continue
            try:
                date.fromisoformat(day_str)
            except ValueError:
                continue
            if max_day is None or day_str > max_day:
                max_day = day_str
        return max_day
    except OSError:
        return None


def _get_csv_end() -> str:
    """Descobre dinamicamente a data máxima comum da coluna `t` nos caches M5 de WIN e WDO."""
    rates_dir = getattr(
        mt5_loader,
        "RATES_DIR",
        os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "mt5_rates"),
    )
    win_path = os.path.join(rates_dir, "mt5_WIN_N_M5.csv")
    wdo_path = os.path.join(rates_dir, "mt5_WDO_N_M5.csv")

    def _safe_mtime(p: str) -> Optional[float]:
        try:
            return os.path.getmtime(p) if os.path.isfile(p) else None
        except OSError:
            return None

    key = (win_path, wdo_path, _safe_mtime(win_path), _safe_mtime(wdo_path))
    with _csv_end_lock:
        if _csv_end_cache["key"] == key:
            return str(_csv_end_cache["value"])

    dates = [d for d in (_read_csv_max_date(win_path), _read_csv_max_date(wdo_path)) if d is not None]
    value = min(dates) if dates else _DEFAULT_CSV_END

    with _csv_end_lock:
        _csv_end_cache["key"] = key
        _csv_end_cache["value"] = value
    return value


CSV_END = _get_csv_end()   # último pregão nos caches data/mt5_rates (research/append_mt5_rates.py); depois disso vem do MT5 ao vivo
_lock = threading.Lock()
_cache: Dict[tuple, Dict[str, List[dict]]] = {}
# Falha recente de "barras incompletas": sem isso cada requisição (etapa1, etapa2, ...) repete as 3 tentativas com
# espera de 2 s sob o `_lock` global e o servidor enfileira tudo (01/12/2026: WDO$N parado após a rolagem, rotas em 12 a 40 s).
_FAIL_TTL_SEC = 60.0        # dentro desse prazo a falha é devolvida na hora, sem consultar o MT5
_FAIL_MEMORY_SEC = 900.0    # nos 15 min seguintes a uma falha, uma tentativa só (sem espera) por vez
_STALE_FALLBACK_MIN = 15    # série contínua com mais de 15 min de atraso no pregão: usa o contrato vigente
_fail: Dict[str, object] = {"t": -2 * _FAIL_MEMORY_SEC, "msg": ""}
_base_flow = None
LAST_STATUS: Dict[str, object] = {}


def _flow_tables():
    global _base_flow
    if _base_flow is None:
        _base_flow, _ = load_flow_tables("min")
    return _base_flow


def _today_flow(day: str):
    """Tabelas base + máscaras do dia recalculadas do `.min` (índice do Profit relido a cada chamada)."""
    from core import profit_wall_players_engine as pwe
    from research.setup_parity.build_flow_min import session_masks

    pwe._PROFIT_MIN_INDEX_CACHE.clear()
    ft = copy.copy(_flow_tables())
    ft = {a: {fn: dict(tbl) for fn, tbl in ft[a].items()} for a in ft}
    n_bars = {}
    for asset in ("WIN", "WDO"):
        rec = pwe._load_profit_min_index(asset).get(day)
        masks = session_masks(asset, day, rec) if rec else {}
        n_bars[asset] = len(masks)
        for key, m in masks.items():
            for fn, ok in m.items():
                if fn in ft[asset]:
                    ft[asset][fn][key] = ok
    return ft, n_bars


def _front_symbol(sym: str, ref_date: date) -> Optional[str]:
    """Contrato vigente (calendário da B3) para um símbolo contínuo: WDO$N -> WDOF27, WIN$N -> WINZ26."""
    try:
        from gex.engine import mt5_prices
        if sym.startswith("WDO"):
            return mt5_prices.get_b3_expected_wdo_contract(ref_date)[0]
        if sym.startswith("WIN"):
            return mt5_prices.get_b3_expected_win_contract(ref_date)[0]
    except Exception:
        return None
    return None


def _refresh_mt5_extension(now: datetime, cutoff=None, attempts: int = 3) -> Dict[str, int]:
    """
    Barras do fim do cache CSV até `now`, via a thread única do MT5 (`core.mt5_client.mt5_lock`).
    Logo após conectar, o terminal pode devolver histórico parcial: exige que a última barra M5 chegue até
    o corte (tenta 3 vezes) e, se não chegar, levanta erro — nunca roda os setups com barras faltando.
    """
    import time as _time
    for attempt in range(max(1, attempts)):
        out, last = _fetch_mt5_extension(now)
        if cutoff is None or all(v is not None and v + pd.Timedelta(minutes=5) >= pd.Timestamp(cutoff)
                                 for k, v in last.items() if k.endswith("_M5")):
            return out
        if attempt + 1 < max(1, attempts):
            _time.sleep(2.0)
    raise RuntimeError(f"MT5 devolveu barras incompletas até {cutoff}: {last}")


def _prefer_front_contract(mt5, mt5_lock, sym: str, tf_code, start: datetime, now: datetime, raw):
    """Se a série contínua (WIN$N/WDO$N) está parada no pregão (ex.: o MT5 não migrou o contínuo após a rolagem),
    lê o contrato vigente no lugar dela. Fora do pregão, ou com a contínua em dia, devolve `raw` sem consultar nada."""
    in_session = now.weekday() < 5 and 9 * 60 + _STALE_FALLBACK_MIN <= now.hour * 60 + now.minute <= 18 * 60 + 30
    if not in_session:
        return raw
    last_t = pd.Timestamp(raw[-1]["time"], unit="s") if raw is not None and len(raw) else None
    if last_t is not None and last_t >= pd.Timestamp(now) - pd.Timedelta(minutes=_STALE_FALLBACK_MIN):
        return raw
    alt = _front_symbol(sym, now.date())
    if not alt or alt == sym:
        return raw
    mt5.symbol_select(alt, True)
    with mt5_lock:
        raw_alt = mt5.copy_rates_range(alt, tf_code, start, now + timedelta(days=1))
    if raw_alt is not None and len(raw_alt) and (last_t is None or pd.Timestamp(raw_alt[-1]["time"], unit="s") > last_t):
        return raw_alt
    return raw


def _fetch_mt5_extension(now: datetime):
    import MetaTrader5 as mt5
    from core.mt5_client import connect_mt5, mt5_lock

    out, last = {}, {}
    if not connect_mt5():
        raise RuntimeError("MT5 indisponível para barras do pregão")
    tf = {"M1": mt5.TIMEFRAME_M1, "M5": mt5.TIMEFRAME_M5}
    csv_end = _get_csv_end()
    for sym, tfs in (("WIN$N", ("M5", "M1")), ("WDO$N", ("M5",))):
        for tfn in tfs:
            base = mt5_loader._get_mt5_rates_raw(sym, tfn, "2026-04-01", csv_end, False)
            start = pd.Timestamp(base["t"].max()).to_pydatetime() + timedelta(minutes=1)
            with mt5_lock:
                raw = mt5.copy_rates_range(sym, tf[tfn], start, now + timedelta(days=1))
            raw = _prefer_front_contract(mt5, mt5_lock, sym, tf[tfn], start, now, raw)
            df = pd.DataFrame(raw) if raw is not None and len(raw) else pd.DataFrame()
            if len(df):
                df["t"] = pd.to_datetime(df["time"], unit="s")
                df = df[["t", "open", "high", "low", "close", "tick_volume", "real_volume"]]
            mt5_loader.set_live_extension(sym, tfn, df if len(df) else None)
            out[f"{sym}_{tfn}"] = int(len(df))
            last[f"{sym}_{tfn}"] = pd.Timestamp(df["t"].max()) if len(df) else None
    return out, last


def trades_for(day: str, asset: str, is_live: bool, now: Optional[datetime] = None) -> List[dict]:
    """Trades do runner único para `asset` em `day` (mesmo formato dos trades do JSON do BT)."""
    from core.setups_runner import run_setups

    csv_end = _get_csv_end()
    with _lock:
        now = now or datetime.now()
        if not is_live:
            key = (day, None)
            if key not in _cache:
                if str(day) > csv_end:
                    _refresh_mt5_extension(now, cutoff=None)
                    ft, n_flow = _today_flow(day)
                else:
                    ft, n_flow = _flow_tables(), {}
                run_res = run_setups(day, day, flow_tables=ft, warmup_days=WARMUP_DAYS)
                if any(run_res.values()) or str(day) <= csv_end:
                    _cache[key] = run_res
                LAST_STATUS.update({"day": day, "cutoff": None, "flow_bars_min": n_flow})
                res = _cache.get(key, run_res)
            else:
                res = _cache[key]
        else:
            # Depois do fechamento não existem barras novas: o corte para no fim do pregão (última M5 18:30),
            # senão a checagem de barras completas falha a cada chamada e trava o servidor.
            cutoff = min(pd.Timestamp(now).floor("5min"), pd.Timestamp(f"{day} 18:30"))
            key = (day, cutoff)
            if key not in _cache:
                import time as _time
                age = _time.monotonic() - float(_fail["t"])
                if age < _FAIL_TTL_SEC:
                    raise RuntimeError(f"{_fail['msg']} [falha recente, sem nova consulta ao MT5 por {_FAIL_TTL_SEC - age:.0f}s]")
                try:
                    ext = _refresh_mt5_extension(now, cutoff, attempts=1 if age < _FAIL_MEMORY_SEC else 3)
                except RuntimeError as exc:
                    _fail.update(t=_time.monotonic(), msg=str(exc))
                    raise
                _fail.update(t=-_FAIL_MEMORY_SEC * 2, msg="")
                ft, n_flow = _today_flow(day)
                _cache[key] = run_setups(day, day, flow_tables=ft, warmup_days=WARMUP_DAYS, cutoff=cutoff)
                LAST_STATUS.update({"day": day, "cutoff": str(cutoff), "mt5_bars": ext, "flow_bars_min": n_flow})
                for k in [k for k in _cache if k[0] == day and k[1] is not None and k != key]:
                    _cache.pop(k, None)
            res = _cache[key]
    return [dict(t) for sid, v in res.items() for t in v if t.get("asset") == asset]
