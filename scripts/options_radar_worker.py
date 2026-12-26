# -*- coding: utf-8 -*-
"""Radar de opções num processo à parte do server.py.

Por quê: o screener leva 1 a 2 minutos. Dentro do server.py ele deixava o gráfico ao vivo sem resposta por até 30 s
(medido no ks4 em 18/12/2026). Aqui ele roda sozinho e grava o resultado em arquivo; o publicador
(scripts/cloud_publisher.py) lê esse arquivo e envia para a API do site, que serve as rotas
/api/options-strategy-radar/* sem tocar no motor.

As contas são as mesmas das rotas do server.py (core/b3_options_strategy_radar.py e core/b3_options_journal.py).

Arquivos em --dir (padrão: <repo>/data/options_radar):
  bundle.json    resultado (screener, win_context, equity_curves, journal, quotes, analyze por ativo e vencimento)
  requests.json  pedidos sob demanda que o publicador traz do site (analyze de outro ativo/vencimento, cotações)

Uso: python scripts/options_radar_worker.py [--once] [--dir DIR]
"""
import argparse
import json
import os
import sys
import threading
import time
import traceback
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core.atomic_json import write_json_atomic  # noqa: E402

DEFAULT_DIR = os.environ.get("MW_OPTIONS_RADAR_DIR") or os.path.join(ROOT, "data", "options_radar")
CYCLE_LIVE_S = 180.0      # mesmo cache do screener no pregão (core/b3_options_strategy_radar.py)
CYCLE_OFF_S = 1800.0
ON_DEMAND_KEEP_S = 1800.0  # analyze pedido pelo site: refaz a cada ciclo por 30 min depois do último pedido
REQ_FRESH_S = 60.0         # pedido repetido dentro disso não recalcula


def log(msg: str) -> None:
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}", flush=True)


def analyze_key(symbol: str, expiry: str = "") -> str:
    """Nome do snapshot no site. Igual em cloud_saas/app.py (options_radar_analyze_key)."""
    sym = "".join(c for c in str(symbol or "").upper() if c.isalnum())[:12]
    exp = str(expiry or "").strip()[:10] or "default"
    return f"options_radar_analyze_{sym}_{exp}"


class RadarWorker:
    def __init__(self, out_dir: str):
        from core.b3_options_strategy_radar import b3_options_strategy_radar_singleton, is_b3_live_hours
        from core.b3_options_journal import b3_options_journal_singleton

        self.radar = b3_options_strategy_radar_singleton
        self.journal = b3_options_journal_singleton
        self.is_live = is_b3_live_hours
        self.dir = out_dir
        os.makedirs(out_dir, exist_ok=True)
        self.bundle_path = os.path.join(out_dir, "bundle.json")
        self.req_path = os.path.join(out_dir, "requests.json")
        self.mt5_lock = threading.Lock()   # as chamadas MT5 do radar pegam e soltam por ativo
        self.state_lock = threading.Lock()
        self.bundle: dict = {"analyze": {}, "quotes": {}}
        self.on_demand: dict[tuple[str, str], float] = {}   # (símbolo, vencimento) -> último pedido
        self.tickers: dict[str, float] = {}                  # ticker -> último pedido
        self.done_at: dict[str, float] = {}                  # chave do pedido -> quando foi atendido
        self.unsaved = False                                 # a última gravação achou o bundle ocupado

    # ---------- MT5 ----------
    def connect(self) -> bool:
        try:
            import MetaTrader5 as mt5
            from core.config import MT5_PATH
        except Exception as exc:
            log(f"sem MetaTrader5: {exc!r}")
            return False
        with self.mt5_lock:
            if mt5.terminal_info() is not None:
                return True
            ok = mt5.initialize(MT5_PATH) if MT5_PATH and os.path.exists(MT5_PATH) else mt5.initialize()
            if not ok:
                log(f"MT5 não conectou: {mt5.last_error()}")
            return bool(ok)

    # ---------- saída ----------
    def save(self) -> None:
        with self.state_lock:
            self.bundle["generated_at"] = time.time()
            self.bundle["generated_at_brt"] = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
            self.unsaved = not write_json_atomic(self.bundle_path, self.bundle)
        if self.unsaved:
            log("bundle ocupado pelo publicador; grava de novo em 2 s")

    def put(self, name: str, value) -> None:
        with self.state_lock:
            self.bundle[name] = value

    # ---------- contas (as mesmas das rotas do server.py) ----------
    def do_analyze(self, symbol: str, expiry: str = "") -> None:
        sym = str(symbol or "").upper().strip()
        try:
            res = self.radar.analyze(symbol=sym, expiry=expiry or None, force=False, mt5_lock=self.mt5_lock)
        except Exception as exc:
            traceback.print_exc()
            res = {"ok": False, "symbol": sym, "error": str(exc)}
        res = dict(res or {})
        res["radar_generated_at"] = time.time()
        with self.state_lock:
            self.bundle["analyze"][analyze_key(sym, expiry)] = res
            if not expiry and res.get("ok") and res.get("expiry"):
                # o vencimento padrão também responde pelo nome explícito
                self.bundle["analyze"][analyze_key(sym, res["expiry"])] = res

    def do_quotes(self) -> None:
        now = time.time()
        tks = set(t for t, ts in self.tickers.items() if now - ts < ON_DEMAND_KEEP_S)
        jr = self.bundle.get("journal") or {}
        for pos in jr.get("open") or []:
            for leg in pos.get("legs") or []:
                if leg.get("ticker"):
                    tks.add(str(leg["ticker"]).upper())
        if not tks:
            return
        try:
            res = self.radar.fetch_ticker_quotes(sorted(tks), mt5_lock=self.mt5_lock, include_book=True)
        except Exception as exc:
            traceback.print_exc()
            res = {"ok": False, "quotes": {}, "error": str(exc)}
        with self.state_lock:
            q = dict(self.bundle.get("quotes") or {})
            q.update((res or {}).get("quotes") or {})
            self.bundle["quotes"] = q
            self.bundle["quotes_timestamp"] = (res or {}).get("timestamp") or ""

    def cycle(self) -> None:
        t0 = time.time()
        if not self.connect():
            return
        try:
            scr = self.radar.run_screener(force=False, mt5_lock=self.mt5_lock)
            try:
                scr["journal_synced"] = self.journal.sync_auto_recommendations(scr)
            except Exception:
                traceback.print_exc()
            self.put("screener", scr)
        except Exception as exc:
            traceback.print_exc()
            self.put("screener", {"ok": False, "rows": [], "errors": [str(exc)]})
        self.save()
        for name, fn in (
            ("win_context", lambda: self.radar.get_win_options_context(force=False, mt5_lock=self.mt5_lock)),
            ("equity_curves", lambda: self.radar.get_validated_equity_curves()),
            ("journal", lambda: self.journal.refresh_open_positions(self.radar, mt5_lock=self.mt5_lock)),
        ):
            try:
                self.put(name, fn())
            except Exception as exc:
                traceback.print_exc()
                self.put(name, {"ok": False, "error": str(exc)})
        self.do_quotes()
        self.save()
        from core.b3_options_strategy_radar import DEFAULT_SYMBOLS
        now = time.time()
        wanted = [(s, "") for s in DEFAULT_SYMBOLS]
        wanted += [k for k, ts in self.on_demand.items() if now - ts < ON_DEMAND_KEEP_S and k not in wanted]
        for sym, exp in wanted:
            self.do_analyze(sym, exp)
        self.save()
        log(f"ciclo ok em {time.time() - t0:.0f}s ({len(wanted)} análises)")

    # ---------- pedidos do site ----------
    def read_requests(self) -> list[dict]:
        try:
            with open(self.req_path, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def serve_requests(self) -> bool:
        changed = False
        now = time.time()
        for r in self.read_requests()[:20]:
            kind = r.get("kind")
            if kind == "analyze":
                sym = str(r.get("symbol") or "").upper().strip()[:12]
                exp = str(r.get("expiry") or "").strip()[:10]
                if not sym:
                    continue
                self.on_demand[(sym, exp)] = now
                key = f"a:{sym}:{exp}"
                if now - self.done_at.get(key, 0) < REQ_FRESH_S:
                    continue
                if not self.connect():
                    return changed
                log(f"pedido: analyze {sym} {exp or '(padrão)'}")
                self.do_analyze(sym, exp)
                self.done_at[key] = time.time()
                changed = True
            elif kind == "quotes":
                new = [str(t).upper().strip()[:20] for t in (r.get("tickers") or [])[:24] if str(t).strip()]
                fresh = [t for t in new if now - self.done_at.get(f"q:{t}", 0) >= REQ_FRESH_S]
                for t in new:
                    self.tickers[t] = now
                if fresh and self.connect():
                    self.do_quotes()
                    for t in fresh:
                        self.done_at[f"q:{t}"] = time.time()
                    changed = True
        if changed:
            self.save()
        return changed

    def run(self, once: bool = False) -> None:
        if once:
            self.cycle()
            return
        stop = threading.Event()

        def requests_loop():
            while not stop.is_set():
                try:
                    self.serve_requests()
                    if self.unsaved:
                        self.save()
                except Exception:
                    traceback.print_exc()
                stop.wait(2.0)

        threading.Thread(target=requests_loop, daemon=True).start()
        while True:
            t0 = time.time()
            try:
                self.cycle()
            except Exception:
                traceback.print_exc()
            period = CYCLE_LIVE_S if self.is_live() else CYCLE_OFF_S
            time.sleep(max(10.0, period - (time.time() - t0)))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=DEFAULT_DIR)
    ap.add_argument("--once", action="store_true")
    a = ap.parse_args()
    log(f"radar de opções à parte; saída em {a.dir}")
    RadarWorker(a.dir).run(once=a.once)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
