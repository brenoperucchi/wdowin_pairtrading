# -*- coding: utf-8 -*-
"""Registro de operações congeladas da divergência V3.2 do WIN.

O gráfico mostra o que um operador veria ao vivo: cada barra M5 fechada é processada uma única vez, só com as
barras fechadas até ela, e o que acontece fica gravado. Recarregar a página ou reiniciar o processo não muda
nada do que já foi registrado; repintura posterior do detector não apaga nem move operação aberta.

Regra (a mesma do estudo research/div_regras_entrada, regra C):
  - evento "gatilho": o detector mostra trigger_time igual à última barra fechada (novo para a divergência);
  - entrada na abertura da barra seguinte ao gatilho, se não houver posição aberta naquela saída;
  - entradas só com gatilho até 17:05; reentrada permitida depois de encerrar;
  - stop checado antes do alvo na mesma barra; se a barra abre além do stop, sai na abertura.
Saídas registradas em paralelo (cada uma com sua sequência de operações):
  card_op  stop do card (atrás do pivô +15, mínimo 100 da entrada); sai no fechamento da barra seguinte a uma
           divergência contrária nova, ou às 17:55
  fixo     stop 280 / alvo 240 / no máximo 24 barras, ou às 17:55

Uso típico (publicador): ledger = OpsLedger(dir); ops = ledger.update(date, bars, walls)
  bars: série M5 do dia em ordem, cada uma com time/open/high/low/close/wave e closed (bool).
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime
from typing import Any, Callable, Optional

ENGINE = "v3.2"
LAST_ENTRY = "17:05"
EOD = "17:55"
# Por ativo: folga do stop atrás do pivô, distância mínima do stop, custo por operação e saídas registradas.
# WDO: só a saída do card (a regra fixa do WDO na carteira usa alvo na próxima wall e não foi estudada aqui).
ASSETS: dict[str, dict[str, Any]] = {
    "WIN": {"pad": 15.0, "min": 100.0, "cost": 10.0, "exits": {
        "card_op": {"stop": "card", "tp": None, "tmax": None, "opp": True},
        "fixo": {"stop": 280.0, "tp": 240.0, "tmax": 24, "opp": False},
    }},
    "WDO": {"pad": 1.0, "min": 3.0, "cost": 0.5, "exits": {
        "card_op": {"stop": "card", "tp": None, "tmax": None, "opp": True},
    }},
}
EXITS = ASSETS["WIN"]["exits"]  # compatibilidade
COST_PTS = ASSETS["WIN"]["cost"]
VERSION = 1


def _cfg(asset: str) -> dict[str, Any]:
    return ASSETS.get(str(asset).upper(), ASSETS["WIN"])


def card_stop(entry: float, pivot: float, side: int, asset: str = "WIN") -> float:
    c = _cfg(asset)
    return min(entry - c["min"], pivot - c["pad"]) if side > 0 else max(entry + c["min"], pivot + c["pad"])


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def new_state(date: str, asset: str = "WIN") -> dict[str, Any]:
    return {
        "version": VERSION,
        "date": date,
        "asset": asset,
        "engine": ENGINE,
        "rule": "gatilho com reentrada (C)",
        "n_closed": 0,
        "seen_id": [],
        "seen_trig": [],
        "events": [],
        "modes": {m: {"ops": [], "open": None} for m in _cfg(asset)["exits"]},
        "created_at": _now_iso(),
        "updated_at": _now_iso(),
    }


def _close_op(op: dict, bar: dict, why: str, price: float, at: str) -> None:
    side = op["side"]
    cost = float(op.get("cost_pts", COST_PTS))
    op["exit_idx"] = bar["_idx"]
    op["status"] = "ENCERRADA"
    op["exit_reason"] = why
    op["exit_time"] = bar["time"]
    op["exit_price"] = float(price)
    op["pts"] = round(side * (float(price) - op["entry_price"]), 2)
    op["pts_net"] = round(op["pts"] - cost, 2)
    op["closed_at"] = at


def _check_levels(op: dict, bar: dict, at: str) -> bool:
    """Stop antes do alvo. Devolve True se encerrou."""
    side, sl, tp = op["side"], op["stop_price"], op.get("target_price")
    if (side > 0 and bar["low"] <= sl) or (side < 0 and bar["high"] >= sl):
        fill = min(sl, bar["open"]) if side > 0 else max(sl, bar["open"])
        _close_op(op, bar, "stop", fill, at)
        return True
    if tp is not None and ((side > 0 and bar["high"] >= tp) or (side < 0 and bar["low"] <= tp)):
        _close_op(op, bar, "alvo", tp, at)
        return True
    return False


def _open_op(st: dict, mode: str, ev: dict, entry_bar: dict, entry_idx: int, at: str, catchup: bool) -> dict:
    acfg = _cfg(st["asset"])
    cfg = acfg["exits"][mode]
    side = ev["dir"]
    e = float(entry_bar["open"])
    sl = card_stop(e, ev["pivot"], side, st["asset"]) if cfg["stop"] == "card" else e - side * float(cfg["stop"])
    tp = (e + side * float(cfg["tp"])) if cfg["tp"] else None
    ops = st["modes"][mode]["ops"]
    op = {
        "label": f"{'C' if side > 0 else 'V'}{len(ops) + 1}",
        "side": side,
        "direction": "COMPRA" if side > 0 else "VENDA",
        "f1_time": ev["f1"],
        "f2_time": ev["f2"],
        "pivot_price": ev["pivot"],
        "f1_price": ev.get("f1_px"),
        "anchor": ev.get("anchor"),
        "cost_pts": acfg["cost"],
        "trigger_time": ev["bar_time"],
        "entry_idx": entry_idx,
        "entry_time": entry_bar["time"],
        "entry_price": e,
        "stop_price": float(sl),
        "target_price": float(tp) if tp is not None else None,
        "status": "EM_OPERACAO",
        "opened_at": at,
        "catchup": bool(catchup),
    }
    ops.append(op)
    st["modes"][mode]["open"] = len(ops) - 1
    return op


def _bar_close_exits(op: dict, bar: dict, k: int, opp_bars: set, cfg: dict, at: str) -> None:
    """Saídas por fechamento de barra (já sem stop/alvo): tempo, sinal oposto, fim do dia."""
    if cfg["tmax"] and k - op["entry_idx"] + 1 >= cfg["tmax"]:
        _close_op(op, bar, "tempo", bar["close"], at)
    elif cfg["opp"] and k > op["entry_idx"] and k in opp_bars:
        _close_op(op, bar, "oposto", bar["close"], at)
    elif bar["time"] >= EOD:
        _close_op(op, bar, "fim", bar["close"], at)


def _opp_bars(st: dict, side: int) -> set:
    """Barras em que uma operação de lado `side` sai por sinal oposto (barra seguinte à emissão contrária)."""
    return {e["idx"] + 1 for e in st["events"] if e["kind"] == "emissao" and e["dir"] == -side}


def step(st: dict, bars: list[dict], walls: list[dict], detect: Callable, now: Optional[str] = None) -> dict:
    """Processa as barras fechadas novas e confere stop/alvo na barra em formação. Muda `st` no lugar."""
    at = now or _now_iso()
    closed = [b for b in bars if b.get("closed", True)]
    forming = bars[len(closed)] if len(bars) > len(closed) else None
    for k, b in enumerate(closed + ([forming] if forming else [])):
        b["_idx"] = k
    # Só confia na ordem: as barras fechadas já processadas não são reprocessadas, mesmo que a fonte mude.
    start = st["n_closed"]
    catchup = (len(closed) - start) > 1
    for n in range(start + 1, len(closed) + 1):
        i = n - 1
        bar = closed[i]
        # 1) operações abertas: a barra i fechou inteira
        for mode, cfg in _cfg(st["asset"])["exits"].items():
            ms = st["modes"][mode]
            if ms["open"] is None:
                continue
            op = ms["ops"][ms["open"]]
            if i < op["entry_idx"]:
                continue
            if not _check_levels(op, bar, at):
                _bar_close_exits(op, bar, i, _opp_bars(st, op["side"]), cfg, at)
            if op["status"] == "ENCERRADA":
                ms["open"] = None
        # 2) detector só com as barras fechadas até i
        if n >= 5:
            seen_id = {tuple(x) for x in st["seen_id"]}
            seen_trig = {tuple(x) for x in st["seen_trig"]}
            dbars = [{k: b[k] for k in ("time", "open", "high", "low", "close", "wave")} for b in closed[:n]]
            for d in detect(st["asset"], dbars, walls, ENGINE, trades=[]):
                ident = [int(d["dir"]), str(d["f1_time"])]
                if tuple(ident) not in seen_id:
                    seen_id.add(tuple(ident))
                    st["seen_id"].append(ident)
                    st["events"].append({"idx": i, "bar_time": bar["time"], "kind": "emissao", "dir": int(d["dir"]),
                                         "f1": str(d["f1_time"]), "f2": str(d["f2_time"]), "pivot": float(d["f2_px"]),
                                         "f1_px": float(d.get("f1_px") or 0.0), "anchor": d.get("anchor")})
                tt = d.get("trigger_time")
                key = [ident[0], ident[1], str(d["f2_time"]), str(tt)]
                if tt and tt == bar["time"] and tuple(key) not in seen_trig:
                    seen_trig.add(tuple(key))
                    st["seen_trig"].append(key)
                    st["events"].append({"idx": i, "bar_time": bar["time"], "kind": "gatilho", "dir": int(d["dir"]),
                                         "f1": str(d["f1_time"]), "f2": str(d["f2_time"]), "pivot": float(d["f2_px"]),
                                         "f1_px": float(d.get("f1_px") or 0.0), "anchor": d.get("anchor")})
        st["n_closed"] = n
    # 3) entradas pendentes: gatilho na barra i abre na barra i+1 (fechada ou em formação)
    allbars = closed + ([forming] if forming else [])
    for mode in st["modes"]:
        _process_entries(st, mode, allbars, len(closed), at, catchup)
    # 4) barra em formação: só stop/alvo (tempo, oposto e fim dependem do fechamento)
    if forming:
        for mode in st["modes"]:
            ms = st["modes"][mode]
            if ms["open"] is not None:
                op = ms["ops"][ms["open"]]
                if op["entry_idx"] <= len(closed) and _check_levels(op, forming, at):
                    op["intrabar"] = True
                    ms["open"] = None
    return st


def _process_entries(st: dict, mode: str, allbars: list[dict], n_closed: int, at: str, catchup: bool) -> None:
    """Abre operações para gatilhos ainda não usados, em ordem, uma posição por vez (igual ao estudo).

    Uma operação aberta em atraso (catch-up) é simulada barra a barra sobre as barras já fechadas.
    """
    ms = st["modes"][mode]
    cfg = _cfg(st["asset"])["exits"][mode]
    used = ms.setdefault("used_events", [])
    for ev_i, ev in enumerate(st["events"]):
        if ev["kind"] != "gatilho" or ev_i in used:
            continue
        ei = ev["idx"] + 1
        if ei >= len(allbars):
            continue  # barra de entrada ainda não existe; tenta no próximo ciclo
        used.append(ev_i)
        last = ms["ops"][-1] if ms["ops"] else None
        busy = last is not None and (last["status"] == "EM_OPERACAO" or ei <= last["exit_idx"])
        if busy or ev["bar_time"] > LAST_ENTRY:
            continue
        op = _open_op(st, mode, ev, allbars[ei], ei, at, catchup and ei < n_closed)
        for k in range(ei, n_closed):  # barras já fechadas desde a entrada (normal: nenhuma)
            b = allbars[k]
            if not _check_levels(op, b, at):
                _bar_close_exits(op, b, k, _opp_bars(st, op["side"]), cfg, at)
            if op["status"] == "ENCERRADA":
                ms["open"] = None
                break


def public_view(st: dict) -> dict:
    """O que vai para o gráfico: operações por saída, sem o estado interno do detector."""
    out = {
        "version": st["version"], "date": st["date"], "asset": st["asset"], "engine": st["engine"], "rule": st["rule"],
        "n_closed": st["n_closed"], "updated_at": st["updated_at"], "source": st.get("source", "ao_vivo"),
        "cost_pts": _cfg(st["asset"])["cost"], "exits": {},
    }
    for mode, ms in st["modes"].items():
        ops = [{k: v for k, v in op.items() if k not in ("entry_idx", "exit_idx")} for op in ms["ops"]]
        done = [o for o in ops if o["status"] == "ENCERRADA"]
        out["exits"][mode] = {
            "rule": _cfg(st["asset"])["exits"][mode],
            "ops": ops,
            "pts": round(sum(o["pts"] for o in done), 2),
            "pts_net": round(sum(o["pts_net"] for o in done), 2),
            "open": sum(1 for o in ops if o["status"] == "EM_OPERACAO"),
        }
    return out


class OpsLedger:
    """Estado por dia gravado em <dir>/<ASSET>_<data>.json (escrita atômica)."""

    def __init__(self, directory: str, detect: Optional[Callable] = None):
        self.dir = directory
        os.makedirs(directory, exist_ok=True)
        if detect is None:
            from core.div_engines_view import detect as _d
            detect = _d
        self.detect = detect
        self._cache: dict[str, dict] = {}

    def _path(self, asset: str, date: str) -> str:
        return os.path.join(self.dir, f"{asset}_{date}.json")

    def load(self, date: str, asset: str = "WIN") -> Optional[dict]:
        key = f"{asset}_{date}"
        if key in self._cache:
            return self._cache[key]
        p = self._path(asset, date)
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                st = json.load(f)
            if st.get("version") == VERSION:
                self._cache[key] = st
                return st
        return None

    def save(self, st: dict) -> None:
        p = self._path(st["asset"], st["date"])
        fd, tmp = tempfile.mkstemp(dir=self.dir, prefix=".tmp_", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False)
        os.replace(tmp, p)

    def update(self, date: str, bars: list[dict], walls: list[dict], asset: str = "WIN", source: str = "ao_vivo",
               now: Optional[str] = None) -> dict:
        st = self.load(date, asset)
        if st is None:
            st = new_state(date, asset)
            # Registro que começa com o pregão já andando não foi visto ao vivo: fica marcado como reconstruído
            # (mesma regra barra a barra, mas sobre a série como ela está agora).
            n_closed = sum(1 for b in bars if b.get("closed", True))
            st["source"] = source if n_closed <= 3 else "reconstruido"
            self._cache[f"{asset}_{date}"] = st
        before = (st["n_closed"], json.dumps(st["modes"], sort_keys=True))
        step(st, bars, walls, self.detect, now=now)
        if (st["n_closed"], json.dumps(st["modes"], sort_keys=True)) != before:
            st["updated_at"] = now or _now_iso()
            self.save(st)
        return public_view(st)


def replay_view(date: str, bars: list[dict], walls: list[dict], asset: str = "WIN",
                detect: Optional[Callable] = None) -> dict:
    """Mesmo motor, sem gravar: roda o dia barra a barra (para datas sem registro). Marcado como reconstruído."""
    if detect is None:
        from core.div_engines_view import detect as _d
        detect = _d
    st = new_state(date, asset)
    st["source"] = "reconstruido"
    closed = [dict(b, closed=True) for b in bars if b.get("closed", True)]
    for n in range(1, len(closed) + 1):
        step(st, closed[:n], walls, detect, now=f"{date}T00:00:00")
    return public_view(st)


def bars_from_series(series: list[dict]) -> list[dict]:
    """Série M5 do etapa1 (caminho_a.m5_dealer_vs_flow_series) para o formato do registro."""
    out = []
    for p in series or []:
        if not isinstance(p, dict) or p.get("is_prev_day") or not p.get("time"):
            continue
        out.append({
            "time": str(p["time"])[:5],
            "open": float(p.get("open") or 0.0), "high": float(p.get("high") or 0.0),
            "low": float(p.get("low") or 0.0), "close": float(p.get("close") or 0.0),
            "wave": float(p.get("smart_swing_wave") or 0.0),
            "closed": p.get("is_bar_closed") is not False,
        })
    # só a última barra pode estar em formação
    for b in out[:-1]:
        b["closed"] = True
    return out


MAX_REPLAY_BARS = 300


def replay_from_request(body: dict) -> dict:
    """Corpo de POST /api/compass/operacoes ({asset, date, bars, walls}) -> registro reconstruído barra a barra.

    Usado pelas duas APIs (cloud_saas/app.py e server.py), para nenhuma ter regra própria. ValueError = pedido inválido.
    """
    asset = str((body or {}).get("asset", "WIN")).upper()
    if asset not in ASSETS:
        raise ValueError("Ativo deve ser WIN ou WDO.")
    # O replay roda step() em cada prefixo da série (custo quadrático): um pregão M5 tem ~114 barras. Sem teto, um
    # pedido com milhares de barras prendia a API por minutos (revisão de 21/12/2026).
    if len(body.get("bars") or []) > MAX_REPLAY_BARS:
        raise ValueError(f"No máximo {MAX_REPLAY_BARS} barras por pedido.")
    date = str(body.get("date") or "")[:10]
    bars = [
        {"time": str(b.get("time", ""))[:5], "open": float(b.get("open") or 0), "high": float(b.get("high") or 0),
         "low": float(b.get("low") or 0), "close": float(b.get("close") or 0), "wave": float(b.get("wave") or 0)}
        for b in (body.get("bars") or []) if isinstance(b, dict) and b.get("time")
    ]
    walls = [{"type": w.get("type"), "price": float(w["price"])}
             for w in (body.get("walls") or []) if isinstance(w, dict) and w.get("price") is not None]
    return replay_view(date, bars, walls, asset=asset)
