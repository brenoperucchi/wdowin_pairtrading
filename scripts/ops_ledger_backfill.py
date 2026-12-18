# -*- coding: utf-8 -*-
"""Grava o registro do motor único (core/div_ops_ledger.py) para pregões fechados que ainda não têm arquivo.

O publicador (scripts/cloud_publisher.py) só grava o registro dos dias que ele vê; o calendário das operações lê esses
arquivos. Este script preenche os dias que faltam com a mesma reconstrução que o gráfico usa para dia sem registro
(`replay_view`: barra a barra, só barras fechadas), marcada como `source: reconstruido`. Não sobrescreve arquivo
existente (a não ser com --force) e nunca grava o pregão de hoje (esse é do publicador, ao vivo).

Fontes das barras e Walls (as mesmas do gráfico):
  --entradas DIR   arquivos <DIR>/entradas/<data>.json de research/baseline_motor_unico.py (sem tocar no servidor)
  --url URL        etapa1 do servidor do motor (ex.: http://127.0.0.1:8081), uma data por vez

Uso:
  python3 scripts/ops_ledger_backfill.py --entradas research/baselines/motor_unico_2026-12 --de 2026-12-01
  python3 scripts/ops_ledger_backfill.py --url http://127.0.0.1:8081 --de 2026-11-03 --ate 2026-11-12
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys
import urllib.request
from datetime import date as _date, timedelta

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)

from core.div_ops_ledger import ASSETS, OpsLedger, bars_from_series, new_state, step  # noqa: E402

DEFAULT_DIR = os.environ.get("MW_OPS_LEDGER_DIR") or os.path.expanduser("~/.local/state/magicwalls/ops_ledger")


def rebuild_state(day: str, bars: list[dict], walls: list[dict], asset: str, detect) -> dict:
    """Estado completo do registro, igual a `replay_view` (que só devolve a visão pública)."""
    st = new_state(day, asset)
    st["source"] = "reconstruido"
    closed = [dict(b, closed=True) for b in bars if b.get("closed", True)]
    for n in range(1, len(closed) + 1):
        step(st, closed[:n], walls, detect, now=f"{day}T00:00:00")
    st["updated_at"] = f"{day}T18:30:00"
    return st


def inputs_from_entradas(directory: str, day: str) -> dict:
    p = os.path.join(directory, "entradas", f"{day}.json")
    if not os.path.exists(p):
        return {}
    with open(p, encoding="utf-8") as f:
        raw = json.load(f)
    return {a: {"bars": v["bars"], "walls": v["walls"]} for a, v in raw.items() if a in ASSETS and v.get("bars")}


def inputs_from_url(base: str, day: str) -> dict:
    with urllib.request.urlopen(f"{base}/api/compass/etapa1?date_str={day}&lite=1", timeout=180) as r:
        e = json.load(r)
    if str(e.get("selected_date") or "")[:10] != day:
        return {}
    out = {}
    for asset in ASSETS:
        w = e.get(asset) or {}
        bars = bars_from_series((w.get("caminho_a") or {}).get("m5_dealer_vs_flow_series") or [])
        walls = [{"type": x.get("type"), "price": float(x["price"])}
                 for x in w.get("all_walls") or [] if isinstance(x, dict) and x.get("price") is not None]
        if bars:
            out[asset] = {"bars": bars, "walls": walls}
    return out


def weekdays(a: str, b: str) -> list[str]:
    d, end, out = _date.fromisoformat(a), _date.fromisoformat(b), []
    while d <= end:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--entradas")
    src.add_argument("--url")
    ap.add_argument("--de", required=True)
    ap.add_argument("--ate", default="")
    ap.add_argument("--dir", default=DEFAULT_DIR)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    today = _date.today().isoformat()
    last = min(a.ate or today, today)
    if a.entradas:
        days = sorted(os.path.basename(f)[:10] for f in glob.glob(os.path.join(a.entradas, "entradas", "*.json")))
        days = [d for d in days if a.de <= d <= last]
    else:
        days = weekdays(a.de, last)
    days = [d for d in days if d < today]  # hoje é do publicador
    from core.div_engines_view import detect
    led = OpsLedger(a.dir, detect=detect)
    for day in days:
        todo = [x for x in ASSETS if a.force or led.load(day, x) is None]
        if not todo:
            print(f"{day}: já tem registro")
            continue
        try:
            inp = inputs_from_entradas(a.entradas, day) if a.entradas else inputs_from_url(a.url, day)
        except Exception as exc:  # noqa: BLE001
            print(f"{day}: sem dados ({exc!r})")
            continue
        for asset in todo:
            if asset not in inp:
                print(f"{day} {asset}: sem barras")
                continue
            st = rebuild_state(day, inp[asset]["bars"], inp[asset]["walls"], asset, detect)
            led.save(st)
            n = {m: sum(1 for o in ms["ops"] if o["status"] == "ENCERRADA") for m, ms in st["modes"].items()}
            print(f"{day} {asset}: gravado ({n})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
