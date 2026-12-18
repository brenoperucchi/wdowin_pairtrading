# -*- coding: utf-8 -*-
"""Estratégia 1 com 2 contratos quando a entrada acontece dentro de uma zona de reversão (pedido do Breno, 18/12/2026).

As operações são as da regra atual (mesmas entradas e saídas, via research/bt_estrategia1_saidas.py); só muda o
tamanho: 2 contratos se o preço de entrada está dentro de uma caixa de zona de reversão (Wall de largura 2 ou 3,
±200 pts no WIN, ±4 no WDO), 1 contrato fora. Custo por contrato: 10 pts no WIN, 0,5 no WDO.

Uso:
  python research/bt_estrategia1_tamanho_zona.py WIN ~/.cache/mw-dataset/motor_unico
  python research/bt_estrategia1_tamanho_zona.py WIN,WDO research/baselines/motor_unico_2026-11 research/baselines/motor_unico_2026-12
"""
import glob
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bt_estrategia1_saidas as B  # noqa: E402


def ops_for(dirs: list[str], asset: str) -> list[dict]:
    B.CTX["variant"] = B.VARIANTS["A (atual)"]
    rows = []
    for dd in dirs:
        for f in sorted(glob.glob(os.path.join(os.path.expanduser(dd), "entradas", "*.json"))):
            d = os.path.basename(f)[:10]
            inp = json.load(open(f, encoding="utf-8"))
            if asset not in inp:
                continue
            ww = json.load(open(os.path.join(os.path.expanduser(dd), "walls_largura", f"{d}.json"))).get(asset) or []
            B.CTX["zones"] = B.zones_for(ww, asset)
            st = B.replay_live(d, inp[asset]["bars"], inp[asset]["walls"], asset)
            for o in st["modes"]["card_op"]["ops"]:
                if o["status"] == "ENCERRADA":
                    inz = any(lo <= o["entry_price"] <= hi for lo, _, hi in B.CTX["zones"])
                    rows.append({"d": d, "t": o["entry_time"], "pts": o["pts"], "inzone": inz})
    return rows


def summary(rows: list[dict], cost: float, size_in: int) -> dict:
    by_month: dict = {}
    eq = peak = dd = 0.0
    worst_day: dict = {}
    for r in rows:
        q = size_in if r["inzone"] else 1
        net = q * (r["pts"] - cost)
        by_month[r["d"][:7]] = by_month.get(r["d"][:7], 0.0) + q * r["pts"]
        worst_day[r["d"]] = worst_day.get(r["d"], 0.0) + net
    for d in sorted(worst_day):
        eq += worst_day[d]
        peak = max(peak, eq)
        dd = min(dd, eq - peak)
    gross = sum((size_in if r["inzone"] else 1) * r["pts"] for r in rows)
    contracts = sum(size_in if r["inzone"] else 1 for r in rows)
    return {"bruto": gross, "liquido": gross - contracts * cost, "drawdown": dd, "pior_dia": min(worst_day.values()),
            "meses": by_month}


def main() -> int:
    assets = sys.argv[1].split(",")
    dirs = sys.argv[2:]
    for asset in assets:
        cost = B.COST[asset]
        rows = ops_for(dirs, asset)
        days = sorted({r["d"] for r in rows})
        half = days[len(days) // 2]
        z = [r for r in rows if r["inzone"]]
        print(f"== {asset}: {len(rows)} operações em {len(days)} pregões ({days[0]} a {days[-1]}); "
              f"{len(z)} dentro da zona, somando {sum(r['pts'] for r in z):+.0f} pts em 1 contrato")
        s1, s2 = summary(rows, cost, 1), summary(rows, cost, 2)
        for lab, s in (("1 contrato sempre", s1), ("2 contratos na zona", s2)):
            h1 = sum(v for m, v in s["meses"].items() if m < half[:7])
            print(f"  {lab:20s} bruto {s['bruto']:+8.0f}  líquido {s['liquido']:+8.0f}  drawdown {s['drawdown']:+7.0f}  pior dia {s['pior_dia']:+6.0f}")
        print(f"  {'mês':8s} {'1 contrato':>11s} {'2 na zona':>10s} {'dif':>7s}  operações na zona (pts em 1 contrato)")
        for m in sorted(s1["meses"]):
            zm = [r for r in z if r["d"][:7] == m]
            print(f"  {m:8s} {s1['meses'][m]:+11.0f} {s2['meses'][m]:+10.0f} {s2['meses'][m] - s1['meses'][m]:+7.0f}  "
                  f"{len(zm)} op, {sum(r['pts'] for r in zm):+.0f}")
        for lab, g in (("1ª metade", [r for r in z if r["d"] < half]), ("2ª metade", [r for r in z if r["d"] >= half])):
            p = [r["pts"] for r in g]
            print(f"  na zona, {lab}: {len(p)} op, {sum(p):+.0f} pts, acerto {sum(x > 0 for x in p) / max(len(p), 1):.0%}")
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
