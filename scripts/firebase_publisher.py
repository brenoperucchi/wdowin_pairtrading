# -*- coding: utf-8 -*-
"""
Produtor espelho do painel publico 5199 (walls.css-pro.com.br) para Firebase RTDB.

Consome exclusivamente http://127.0.0.1:5199 (painel_publico.py, somente-leitura
e ja sanitizado), compacta cada payload em gzip+base64, aplica deduplicacao
por SHA-256 para evitar gravacoes redundantes e publica em public_5199/*.

Pensado para operar com folga no plano Spark Free do Firebase (10 GB/mes).
"""

from __future__ import annotations

import argparse
import base64
from datetime import datetime
import gzip
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Optional

import firebase_admin
from firebase_admin import credentials, db as fdb

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# Operações do motor único (core/div_ops_ledger.py), as mesmas do publicador da nuvem (issue #4 do Miqueias, 21/12/2026):
# sem `caminho_a.ops_ledger` no snapshot o painel pede POST /api/compass/operacoes, que o espelho não atende.
try:
    from scripts.cloud_publisher import _attach_ops_ledger, _ops_ledger_views
    from core.div_ops_ledger import OpsLedger
except Exception as _exc:  # sem o motor, o espelho segue sem as operações (e avisa)
    _attach_ops_ledger = _ops_ledger_views = OpsLedger = None
    print(f"[AVISO] motor unico indisponivel no publicador do Firebase: {_exc!r}", flush=True)

# Diretório próprio: o publicador da nuvem pode rodar na mesma máquina e grava em ~/.local/state/magicwalls/ops_ledger
FIREBASE_OPS_LEDGER_DIR = os.environ.get("MW_FIREBASE_OPS_LEDGER_DIR") or os.path.expanduser(
    "~/.local/state/magicwalls/ops_ledger_firebase")
_OPS_LEDGER: Any = None


def _attach_ops(data: Any) -> bool:
    """Grava o registro do dia do snapshot (WIN e WDO) e anexa em caminho_a.ops_ledger. Nunca derruba o envio."""
    global _OPS_LEDGER
    if OpsLedger is None or not isinstance(data, dict):
        return False
    try:
        if _OPS_LEDGER is None:
            os.makedirs(FIREBASE_OPS_LEDGER_DIR, exist_ok=True)
            _OPS_LEDGER = OpsLedger(FIREBASE_OPS_LEDGER_DIR)
        views = _ops_ledger_views(_OPS_LEDGER, data)
        _attach_ops_ledger([data], views)
        return bool(views)
    except Exception as e:
        print(f"[AVISO] ops_ledger no Firebase: {e!r}", flush=True)
        return False

DATABASE_URL = "https://wdo-win-dashboard-default-rtdb.firebaseio.com"
SERVICE_ACCOUNT_PATH = os.path.join(ROOT, "serviceAccountKey.json")
DEFAULT_SOURCE_URL = "http://127.0.0.1:5199"

QUICK_SYMBOLS = [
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

LEGACY_NODES = ("dashboard", "history_30d", "daily_levels")


def _log(msg: str) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)


def _is_b3_session_now(now_dt: Optional[datetime] = None) -> bool:
    dt = now_dt or datetime.now()
    if dt.weekday() >= 5:
        return False
    hm = dt.hour * 60 + dt.minute
    return (8 * 60 + 50) <= hm <= (18 * 60 + 25)


def _init_firebase() -> None:
    if not os.path.isfile(SERVICE_ACCOUNT_PATH):
        raise FileNotFoundError(f"Credencial nao encontrada: {SERVICE_ACCOUNT_PATH}")
    if not firebase_admin._apps:
        cred = credentials.Certificate(SERVICE_ACCOUNT_PATH)
        firebase_admin.initialize_app(cred, {"databaseURL": DATABASE_URL})


def _fetch_json(
    source_url: str,
    path_qs: str,
    timeout: float = 25.0,
    retries: int = 2,
) -> Optional[dict[str, Any]]:
    base = source_url.rstrip("/")
    url = f"{base}{path_qs}"
    last_err: Optional[Exception] = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(
                url,
                headers={
                    "Accept": "application/json",
                    "Accept-Encoding": "gzip",
                    "User-Agent": "MagicWallsFirebasePublisher/1.0",
                },
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
                if resp.headers.get("Content-Encoding", "").lower() == "gzip":
                    raw = gzip.decompress(raw)
                if resp.status != 200:
                    raise RuntimeError(f"HTTP {resp.status} em {path_qs}")
                data = json.loads(raw.decode("utf-8"))
                return data if isinstance(data, dict) else {"ok": True, "data": data}
        except urllib.error.HTTPError as e:
            last_err = e
            if e.code in (502, 503, 504) and attempt < retries:
                time.sleep(2.0)
                continue
            break
        except Exception as e:
            last_err = e
            if attempt < retries:
                time.sleep(2.0)
                continue
            break
    _log(f"[AVISO] Falha ao buscar {path_qs}: {last_err}")
    return None


def _pack_envelope(
    obj: Any,
    delay_sec: Optional[float] = None,
    ignore_keys_for_hash: tuple[str, ...] = (),
) -> tuple[dict[str, Any], str]:
    raw_json = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if ignore_keys_for_hash and isinstance(obj, dict):
        hash_target = {k: v for k, v in obj.items() if k not in ignore_keys_for_hash}
        hash_bytes = json.dumps(
            hash_target, ensure_ascii=False, separators=(",", ":"), sort_keys=True
        ).encode("utf-8")
    else:
        hash_bytes = raw_json
    sha = hashlib.sha256(hash_bytes).hexdigest()
    gz_bytes = gzip.compress(raw_json, compresslevel=6)
    b64_str = base64.b64encode(gz_bytes).decode("ascii")
    env: dict[str, Any] = {
        "enc": "gzip+b64",
        "data": b64_str,
        "sha256": sha,
        "raw_bytes": len(raw_json),
        "b64_bytes": len(b64_str),
        "updated_at": datetime.now().strftime("%H:%M:%S"),
        "ts": int(time.time()),
    }
    if delay_sec is not None:
        env["delay_sec"] = int(round(delay_sec))
    return env, sha


def _push_if_changed(
    rtdb_path: str,
    obj: Any,
    hash_cache: dict[str, str],
    delay_sec: Optional[float] = None,
    ignore_keys_for_hash: tuple[str, ...] = (),
) -> tuple[bool, int, int]:
    env, sha = _pack_envelope(
        obj,
        delay_sec=delay_sec,
        ignore_keys_for_hash=ignore_keys_for_hash,
    )
    if hash_cache.get(rtdb_path) == sha:
        return False, env["raw_bytes"], env["b64_bytes"]
    fdb.reference(rtdb_path).set(env)
    hash_cache[rtdb_path] = sha
    return True, env["raw_bytes"], env["b64_bytes"]


def _trim_available_dates(compass_obj: dict[str, Any], cached_hist_dates: list[str]) -> None:
    raw_dates = [
        d for d in (compass_obj.get("available_dates") or []) if isinstance(d, str) and len(d) == 10
    ]
    today_date = str(compass_obj.get("selected_date") or (raw_dates[0] if raw_dates else "")).strip()[:10]
    trimmed: list[str] = []
    if len(today_date) == 10:
        trimmed.append(today_date)
    for d in cached_hist_dates:
        if isinstance(d, str) and len(d) == 10 and d not in trimmed:
            trimmed.append(d)
    if trimmed:
        compass_obj["available_dates"] = trimmed[:3]


def _extract_open_tickers(journal_obj: Optional[dict[str, Any]]) -> list[str]:
    if not isinstance(journal_obj, dict):
        return []
    tickers: list[str] = []
    seen: set[str] = set()
    for pos in journal_obj.get("open") or []:
        if not isinstance(pos, dict):
            continue
        for leg in pos.get("legs") or []:
            if not isinstance(leg, dict):
                continue
            tk = str(leg.get("ticker") or "").strip().upper()
            if 4 <= len(tk) <= 12 and tk.isalnum() and tk not in seen:
                seen.add(tk)
                tickers.append(tk)
                if len(tickers) >= 24:
                    return tickers
    for pos in journal_obj.get("open") or []:
        if not isinstance(pos, dict):
            continue
        sym = str(pos.get("symbol") or "").strip().upper()
        if 4 <= len(sym) <= 12 and sym.isalnum() and sym not in seen:
            seen.add(sym)
            tickers.append(sym)
            if len(tickers) >= 24:
                return tickers
    return tickers


def clean_legacy_nodes() -> None:
    for node in LEGACY_NODES:
        try:
            fdb.reference(node).delete()
            _log(f"[LIMPEZA] No legado removido do RTDB: /{node}")
        except Exception as e:
            _log(f"[AVISO] Falha ao remover /{node}: {e}")


def sync_compass_hist(
    source_url: str,
    hash_cache: dict[str, str],
    target_dates: list[str],
    today_date: str,
) -> list[str]:
    synced: list[str] = []
    for d in target_dates[:2]:
        qs = urllib.parse.urlencode({"date_str": d, "lite": "1"})
        data = _fetch_json(source_url, f"/api/compass/etapa1?{qs}", timeout=35.0, retries=2)
        if not data or not data.get("ok"):
            continue
        _attach_ops(data)
        avail = []
        if len(today_date) == 10:
            avail.append(today_date)
        for td in target_dates[:2]:
            if td not in avail:
                avail.append(td)
        if avail:
            data["available_dates"] = avail[:3]
        try:
            pushed, raw_b, b64_b = _push_if_changed(
                f"public_5199/compass_hist/{d}",
                data,
                hash_cache,
                ignore_keys_for_hash=("timestamp", "updated_at"),
            )
            synced.append(d)
            tag = "PUSH" if pushed else "SKIP"
            _log(f"[{tag}] compass_hist/{d}: raw={raw_b:,}B -> b64={b64_b:,}B")
        except Exception as e:
            _log(f"[AVISO] Erro ao gravar compass_hist/{d}: {e}")
    return synced


def sync_compass(
    source_url: str,
    hash_cache: dict[str, str],
    delay_sec: float,
    b3_session: bool,
    cached_hist_dates: list[str],
    last_hist_day: str,
) -> tuple[bool, list[str], str]:
    data = _fetch_json(source_url, "/api/compass/etapa1?lite=1", timeout=25.0, retries=2)
    if not data or not data.get("ok"):
        return False, cached_hist_dates, last_hist_day

    raw_dates = [
        d for d in (data.get("available_dates") or []) if isinstance(d, str) and len(d) == 10
    ]
    today_date = str(data.get("selected_date") or (raw_dates[0] if raw_dates else "")).strip()[:10]
    prev_dates = [d for d in raw_dates if d != today_date][:2]

    if prev_dates and (today_date != last_hist_day or not cached_hist_dates):
        synced_hist = sync_compass_hist(source_url, hash_cache, prev_dates, today_date)
        if synced_hist:
            cached_hist_dates = synced_hist
            last_hist_day = today_date

    _attach_ops(data)

    _trim_available_dates(data, cached_hist_dates)
    ignore_keys = ("timestamp",) if b3_session else ("timestamp", "updated_at")
    try:
        pushed, raw_b, b64_b = _push_if_changed(
            "public_5199/compass",
            data,
            hash_cache,
            delay_sec=delay_sec,
            ignore_keys_for_hash=ignore_keys,
        )
        tag = "PUSH" if pushed else "SKIP"
        _log(f"[{tag}] compass: raw={raw_b:,}B -> b64={b64_b:,}B (updated_at={data.get('updated_at')})")
        return pushed, cached_hist_dates, last_hist_day
    except Exception as e:
        _log(f"[AVISO] Erro ao gravar compass no RTDB: {e}")
        return False, cached_hist_dates, last_hist_day


def sync_options(
    source_url: str,
    hash_cache: dict[str, str],
    options_delay_sec: float,
) -> tuple[bool, list[str]]:
    any_pushed = False
    synced_symbols: list[str] = []

    simple_endpoints = (
        ("win_context", "/api/options-strategy-radar/win-context"),
        ("screener", "/api/options-strategy-radar/screener"),
        ("journal", "/api/options-strategy-radar/journal"),
    )
    journal_data: Optional[dict[str, Any]] = None

    for key, ep in simple_endpoints:
        payload = _fetch_json(source_url, ep, timeout=35.0, retries=2)
        if not payload or not payload.get("ok"):
            continue
        if key == "journal":
            journal_data = payload
        ignore_keys = ("updated_at_brt", "timestamp") if key == "journal" else ("timestamp",)
        try:
            pushed, raw_b, b64_b = _push_if_changed(
                f"public_5199/options/{key}",
                payload,
                hash_cache,
                delay_sec=options_delay_sec,
                ignore_keys_for_hash=ignore_keys,
            )
            any_pushed = any_pushed or pushed
            tag = "PUSH" if pushed else "SKIP"
            _log(f"[{tag}] options/{key}: raw={raw_b:,}B -> b64={b64_b:,}B")
        except Exception as e:
            _log(f"[AVISO] Erro ao gravar options/{key}: {e}")

    tickers = _extract_open_tickers(journal_data)
    if tickers:
        qs = urllib.parse.urlencode({"tickers": ",".join(tickers)})
        quotes_payload = _fetch_json(
            source_url, f"/api/options-strategy-radar/quotes?{qs}", timeout=25.0, retries=1
        )
    else:
        quotes_payload = {"ok": True, "quotes": {}, "timestamp": ""}

    if quotes_payload and quotes_payload.get("ok"):
        try:
            pushed, raw_b, b64_b = _push_if_changed(
                "public_5199/options/quotes",
                quotes_payload,
                hash_cache,
                delay_sec=options_delay_sec,
                ignore_keys_for_hash=("timestamp",),
            )
            any_pushed = any_pushed or pushed
            tag = "PUSH" if pushed else "SKIP"
            _log(f"[{tag}] options/quotes ({len(tickers)} tks): raw={raw_b:,}B -> b64={b64_b:,}B")
        except Exception as e:
            _log(f"[AVISO] Erro ao gravar options/quotes: {e}")

    for idx, sym in enumerate(QUICK_SYMBOLS):
        if idx > 0:
            time.sleep(0.4)
        qs = urllib.parse.urlencode({"symbol": sym})
        payload = _fetch_json(
            source_url, f"/api/options-strategy-radar/analyze?{qs}", timeout=35.0, retries=2
        )
        if not payload or not payload.get("ok"):
            continue
        synced_symbols.append(sym)
        try:
            pushed, raw_b, b64_b = _push_if_changed(
                f"public_5199/options/analyze/{sym}",
                payload,
                hash_cache,
                delay_sec=options_delay_sec,
                ignore_keys_for_hash=("timestamp",),
            )
            any_pushed = any_pushed or pushed
            tag = "PUSH" if pushed else "SKIP"
            _log(f"[{tag}] options/analyze/{sym}: raw={raw_b:,}B -> b64={b64_b:,}B")
        except Exception as e:
            _log(f"[AVISO] Erro ao gravar options/analyze/{sym}: {e}")

    return any_pushed, synced_symbols


def sync_slow(
    source_url: str,
    hash_cache: dict[str, str],
    slow_delay_sec: float,
) -> bool:
    any_pushed = False
    slow_endpoints = (
        ("public_5199/eod_walls_audit", "/api/eod-walls-audit"),
        ("public_5199/options/equity_curves", "/api/options-strategy-radar/equity-curves"),
    )
    for rtdb_path, ep in slow_endpoints:
        payload = _fetch_json(source_url, ep, timeout=45.0, retries=2)
        if not payload or not payload.get("ok"):
            continue
        try:
            pushed, raw_b, b64_b = _push_if_changed(
                rtdb_path,
                payload,
                hash_cache,
                delay_sec=slow_delay_sec,
                ignore_keys_for_hash=("timestamp",),
            )
            any_pushed = any_pushed or pushed
            tag = "PUSH" if pushed else "SKIP"
            _log(f"[{tag}] {rtdb_path}: raw={raw_b:,}B -> b64={b64_b:,}B")
        except Exception as e:
            _log(f"[AVISO] Erro ao gravar {rtdb_path}: {e}")
    return any_pushed


def sync_meta(
    compass_interval: float,
    options_interval: float,
    b3_session: bool,
    synced_symbols: list[str],
    synced_hist_dates: list[str],
) -> None:
    meta = {
        "source": "5199",
        "delay_sec": int(round(compass_interval)),
        "options_delay_sec": int(round(options_interval)),
        "b3_session": bool(b3_session),
        "updated_at": datetime.now().strftime("%H:%M:%S"),
        "ts": int(time.time()),
        "synced_symbols": synced_symbols,
        "synced_hist_dates": synced_hist_dates,
    }
    try:
        fdb.reference("public_5199/meta").set(meta)
    except Exception as e:
        _log(f"[AVISO] Erro ao gravar public_5199/meta: {e}")


def run(args: argparse.Namespace) -> None:
    _init_firebase()
    _log(
        f"Firebase Publisher iniciado | fonte={args.source_url} | "
        f"compass={args.compass_interval}s | options={args.options_interval}s | slow={args.slow_interval}s"
    )

    if args.clean_legacy:
        clean_legacy_nodes()

    hash_cache: dict[str, str] = {}
    cached_hist_dates: list[str] = []
    last_hist_day = ""
    synced_symbols: list[str] = []

    last_compass_ts = 0.0
    last_options_ts = 0.0
    last_slow_ts = 0.0

    while True:
        now = time.monotonic()
        b3_session = _is_b3_session_now()
        compass_eff = args.compass_interval if b3_session else max(300.0, args.compass_interval)
        options_eff = args.options_interval if b3_session else max(600.0, args.options_interval)
        slow_eff = args.slow_interval

        did_push = False

        if args.once or last_compass_ts == 0.0 or (now - last_compass_ts) >= compass_eff:
            pushed_c, cached_hist_dates, last_hist_day = sync_compass(
                args.source_url,
                hash_cache,
                args.compass_interval,
                b3_session,
                cached_hist_dates,
                last_hist_day,
            )
            last_compass_ts = time.monotonic()
            did_push = did_push or pushed_c

        if args.once or last_options_ts == 0.0 or (now - last_options_ts) >= options_eff:
            pushed_o, latest_syms = sync_options(
                args.source_url,
                hash_cache,
                args.options_interval,
            )
            if latest_syms:
                synced_symbols = latest_syms
            last_options_ts = time.monotonic()
            did_push = did_push or pushed_o

        if args.once or last_slow_ts == 0.0 or (now - last_slow_ts) >= slow_eff:
            pushed_s = sync_slow(args.source_url, hash_cache, slow_eff)
            last_slow_ts = time.monotonic()
            did_push = did_push or pushed_s

        if args.once or did_push:
            sync_meta(
                args.compass_interval,
                args.options_interval,
                b3_session,
                synced_symbols,
                cached_hist_dates,
            )

        if args.once:
            _log("Ciclo unico (--once) concluido.")
            break

        time.sleep(5.0)


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    parser = argparse.ArgumentParser(
        description="Publica espelho do painel 5199 (walls.css-pro.com.br) no Firebase RTDB."
    )
    parser.add_argument("--source-url", default=DEFAULT_SOURCE_URL)
    parser.add_argument("--compass-interval", type=float, default=30.0)
    parser.add_argument("--options-interval", type=float, default=300.0)
    parser.add_argument("--slow-interval", type=float, default=1800.0)
    parser.add_argument("--once", action="store_true", help="Executa 1 ciclo completo e encerra")
    parser.add_argument(
        "--clean-legacy",
        action="store_true",
        help="Remove nos legados (dashboard, history_30d, daily_levels) do RTDB",
    )
    args = parser.parse_args()
    run(args)


if __name__ == "__main__":
    main()
