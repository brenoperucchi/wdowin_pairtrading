# -*- coding: utf-8 -*-
"""Compara, dia a dia, as operações do motor único (registro congelado barra a barra) com as operações que sairiam
da lista de divergências do fim do dia (o que o gráfico mostra depois do pregão, com repintura).

As duas versões usam o mesmo detector (core/div_engines_view.detect, v3.2), as mesmas barras M5, as mesmas Walls e
as mesmas regras de entrada e saída (core/div_ops_ledger.py). Muda só a origem dos sinais:
  nosso    detector rodado só com as barras fechadas até cada barra (o que se via ao vivo)
  fim_dia  detector rodado uma vez com o dia inteiro; a lista final alimenta as mesmas regras

Uso:
  python3 research/bt_motor_unico_vs_lista_fim_do_dia.py 2026-12-01 2026-12-17 [--base http://127.0.0.1:8081]
Lê /api/compass/etapa1?date_str=AAAA-MM-DD do servidor local (8081) e imprime a tabela por dia e o total.
"""
import argparse
import json
import os
import sys
import urllib.request
from datetime import date, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from core.div_ops_ledger import bars_from_series, replay_view  # noqa: E402
from core.div_engines_view import detect  # noqa: E402


def days(a: str, b: str):
    d, end = date.fromisoformat(a), date.fromisoformat(b)
    while d <= end:
        if d.weekday() < 5:
            yield d.isoformat()
        d += timedelta(days=1)


def summary(view: dict, mode: str) -> dict:
    ops = [o for o in view["exits"][mode]["ops"] if o["status"] == "ENCERRADA"]
    return {"n": len(ops), "g": sum(1 for o in ops if o["pts"] > 0), "p": sum(1 for o in ops if o["pts"] <= 0),
            "pts": sum(o["pts"] for o in ops), "ops": {(o["entry_time"], o["side"]): o["pts"] for o in ops}}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("start")
    ap.add_argument("end")
    ap.add_argument("--base", default="http://127.0.0.1:8081")
    a = ap.parse_args()
    tot = {}
    only = {}
    for d in days(a.start, a.end):
        try:
            e = json.load(urllib.request.urlopen(f"{a.base}/api/compass/etapa1?date_str={d}", timeout=120))
        except Exception as exc:
            print(f"{d}: sem dados ({exc})")
            continue
        if str(e.get("selected_date", ""))[:10] != d:
            continue
        w = e["WIN"]
        bars = [dict(b, closed=True) for b in bars_from_series(w["caminho_a"]["m5_dealer_vs_flow_series"])]
        walls = [{"type": x.get("type"), "price": float(x["price"])} for x in w.get("all_walls") or [] if x.get("price") is not None]
        clean = [{k: b[k] for k in ("time", "open", "high", "low", "close", "wave")} for b in bars]
        final = detect("WIN", clean, walls, "v3.2", trades=[])
        views = {"fim_dia": replay_view(d, bars, walls, "WIN", detect=lambda *x, **k: final),
                 "nosso": replay_view(d, bars, walls, "WIN")}
        line = [d]
        for mode in ("card_op", "fixo"):
            s = {k: summary(v, mode) for k, v in views.items()}
            for k, x in s.items():
                t = tot.setdefault((mode, k), [0, 0, 0, 0.0])
                t[0] += x["n"]; t[1] += x["g"]; t[2] += x["p"]; t[3] += x["pts"]
                line.append(f"{mode}/{k} {x['n']}op {x['g']}g/{x['p']}p {x['pts']:+.0f}")
            o = only.setdefault(mode, {"so_nosso": [0, 0.0], "so_fim_dia": [0, 0.0]})
            for key, pts in s["nosso"]["ops"].items():
                if key not in s["fim_dia"]["ops"]:
                    o["so_nosso"][0] += 1; o["so_nosso"][1] += pts
            for key, pts in s["fim_dia"]["ops"].items():
                if key not in s["nosso"]["ops"]:
                    o["so_fim_dia"][0] += 1; o["so_fim_dia"][1] += pts
        print(" | ".join(line))
    print("\nTotal (pts WIN, 1 contrato = R$ 0,20 por ponto, antes de custos)")
    for (mode, k), t in sorted(tot.items()):
        print(f"  {mode:8s} {k:8s} {t[0]:3d} op  {t[1]:3d} ganhos / {t[2]:3d} perdas  {t[3]:+8.0f} pts  R$ {t[3] * 0.2:+.0f}")
    print("\nOperações que só existem numa das versões")
    for mode, o in only.items():
        print(f"  {mode:8s} só ao vivo (sumiram da lista final): {o['so_nosso'][0]} op {o['so_nosso'][1]:+.0f} pts"
              f" | só na lista final (não existiam na hora): {o['so_fim_dia'][0]} op {o['so_fim_dia'][1]:+.0f} pts")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
