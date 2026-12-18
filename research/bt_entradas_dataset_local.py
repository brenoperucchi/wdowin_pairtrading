# -*- coding: utf-8 -*-
"""Monta as entradas do motor único (barras com onda + Walls) a partir do dataset local do MT5, sem tocar a produção.

Fonte: ~/.cache/mw-dataset (barras M5 do WIN$N feitas dos ticks do MT5 do ks4, 02/01 a 30/11/2026; Walls do histórico
jumba de 11/05 a 23/10 e do etapa1 do ks4 de 26/10 a 30/11). Mesma montagem de research/div_regras_entrada/estudo.py
(onda pelo enrich_day da worktree b2-dataset). Só WIN: o WDO$N não tem ticks no MT5 do ks4.

Grava no formato da baseline (entradas/AAAA-MM-DD.json e walls_largura/AAAA-MM-DD.json), para rodar
research/bt_estrategia1_saidas.py sobre ele. Fica fora do git (dado derivado do cache local).

Limites conhecidos (ver memória dataset-mt5-div-wall): fluxo sintético (não é o MT5_TICKS_LIVE da produção), Walls de
novembro com dias repetidos, rolagem do WIN$N não tratada. Serve para comparar regras de saída entre si.

Uso: python research/bt_entradas_dataset_local.py 2026-05-11 2026-11-30 ~/.cache/mw-dataset/motor_unico
     python research/bt_entradas_dataset_local.py 2026-01-02 2026-11-30 ~/.cache/mw-dataset/motor_unico_b3 \
         ~/.cache/mw-dataset/walls/walls_b3_backfill.json
O 4º argumento (opcional) troca as Walls pelas recalculadas com o motor atual (research/walls_backfill_b3_local.py)
nos dias que ele tiver; os outros dias ficam com as Walls de antes (ks4 a partir de 26/10).
"""
import json
import os
import sys

import pandas as pd

import importlib.util

D = "/home/brenoperucchi/.cache/mw-dataset"
B2 = "/home/brenoperucchi/Devs/miqueias/wdowin_pairtrading-b2-dataset"
_spec = importlib.util.spec_from_file_location("enrich_b2", f"{B2}/research/div_wall_mt5/enrich.py")
_enrich = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_enrich)
enrich_day = _enrich.enrich_day


def load_walls() -> dict:
    """Mesma fonte de research/div_regras_entrada/estudo.py (jumba até 23/10, etapa1 do ks4 depois)."""
    dd = json.load(open(f"{D}/walls/data_3days.json"))
    ww = {d: s["walls"] for d, s in dd["hist_win"]["sessions"].items()}
    ww.update({d: v for d, v in json.load(open(f"{D}/walls/walls_oct26_nov30.json")).items() if isinstance(v, list)})
    w3 = json.load(open(f"{D}/walls/walls_3days.json"))
    for d in ("2026-11-26", "2026-11-27", "2026-11-30"):
        ww[d] = w3[d + "|WIN"]
    return ww


def norm_walls(raw) -> list:
    return [{"type": w.get("type"), "price": float(w["price"])} for w in raw or [] if isinstance(w, dict) and w.get("price") is not None]


def main() -> int:
    a, b, out = sys.argv[1], sys.argv[2], os.path.expanduser(sys.argv[3])
    os.makedirs(os.path.join(out, "entradas"), exist_ok=True)
    os.makedirs(os.path.join(out, "walls_largura"), exist_ok=True)
    ww = load_walls()
    if len(sys.argv) > 4:
        ww.update(json.load(open(os.path.expanduser(sys.argv[4]), encoding="utf-8")))
    B = pd.read_csv(f"{D}/v1/WIN_bars.csv.gz")
    prev_closes: list = []
    n = 0
    for d, g in B.groupby("date"):
        recs = g.to_dict("records")
        if a <= d <= b and d in ww:
            bars = enrich_day(recs, prev_closes[-200:])
            bars = [{"time": str(x["time"])[:5], "open": float(x["open"]), "high": float(x["high"]), "low": float(x["low"]),
                     "close": float(x["close"]), "wave": float(x["smart_swing_wave"])} for x in bars]
            inp = {"WIN": {"contract": "WIN$N", "source": "dataset_mt5_local", "bars": bars, "walls": norm_walls(ww[d])}}
            wl = {"WIN": [{"type": w.get("type"), "price": float(w["price"]), "width": int(w.get("width") or 1)}
                          for w in ww[d] if isinstance(w, dict) and w.get("price") is not None]}
            json.dump(inp, open(os.path.join(out, "entradas", f"{d}.json"), "w", encoding="utf-8"))
            json.dump(wl, open(os.path.join(out, "walls_largura", f"{d}.json"), "w", encoding="utf-8"))
            n += 1
        prev_closes.extend(float(x["close"]) for x in recs)
    print(f"{n} pregões gravados em {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
