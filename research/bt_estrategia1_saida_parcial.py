# -*- coding: utf-8 -*-
"""Estratégia 1 com 2 contratos e saída parcial (pergunta do Breno, 18/12/2026).

Contrato 1: regra atual, sem mudança (stop do card, sinal oposto, 17:55).
Contrato 2: mesma entrada e mesmo stop do card, mas sai antes se acontecer a condição da variante. Ele nunca fica
depois do contrato 1: se a condição não acontece, sai junto com o contrato 1, no mesmo preço.

Variantes do contrato 2:
  +150 / +240 / +400   alvo fixo a favor
  Z-borda/Z-meio/Z-max alvo na zona de reversão contrária (mesmas caixas de bt_estrategia1_saidas.py); sem zona, sai com o 1
  BE 250               depois de +250 numa barra fechada, o stop dele vai para a entrada + 10
  E2 (280/240/24)      a saída da Estratégia 2 (stop 280, alvo 240, 24 barras) sobre a entrada da Estratégia 1

Conflito na mesma barra: se o contrato 1 sai por stop nela, o alvo do contrato 2 não conta (stop antes do alvo, como
no motor). Preço do alvo = o próprio alvo; stop com gap = abertura (igual ao motor).

Cada variante aparece em duas formas: 2º contrato sempre, e 2º contrato só quando a entrada é dentro de uma zona.

Uso:
  python3 research/bt_estrategia1_saida_parcial.py WIN ~/.cache/mw-dataset/motor_unico_b3
"""
import glob
import json
import multiprocessing
import os
import sys
from concurrent.futures import ProcessPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bt_estrategia1_saidas as B  # noqa: E402

V2 = ["+150", "+240", "+400", "Z-borda", "Z-meio", "Z-max", "BE 250", "E2 (280/240/24)"]
_DAYS: list = []


def second_contract(op: dict, bars: list[dict], how: str) -> float:
    """Pontos do contrato 2 (1 contrato) para uma operação já encerrada da regra atual."""
    side, e, k_exit = op["side"], op["entry_price"], op["exit_idx"]
    a_stop_bar = k_exit if op["exit_reason"] == "stop" else None
    tp = stop2 = None
    tmax = None
    be_on = False
    if how.startswith("+"):
        tp = e + side * float(how[1:])
    elif how.startswith("Z-"):
        tp = B.zone_target(e, side, {"Z-borda": "borda", "Z-meio": "meio", "Z-max": "max"}[how])
    elif how.startswith("E2"):
        tp, stop2, tmax = e + side * 240.0, e - side * 280.0, 24
    for k in range(op["entry_idx"], k_exit + 1):
        b = bars[k]
        # stop próprio (E2 ou BE), antes do alvo
        if stop2 is not None and ((side > 0 and b["low"] <= stop2) or (side < 0 and b["high"] >= stop2)):
            fill = min(stop2, b["open"]) if side > 0 else max(stop2, b["open"])
            # na barra do stop do card, vale o stop mais próximo da entrada (o preço passa por ele primeiro)
            return max(side * (fill - e), op["pts"]) if k == a_stop_bar else side * (fill - e)
        if k == a_stop_bar:
            break  # o stop do card vem antes do alvo nesta barra
        if tp is not None and ((side > 0 and b["high"] >= tp) or (side < 0 and b["low"] <= tp)):
            return side * (tp - e)
        if tmax and k - op["entry_idx"] + 1 >= tmax and k < k_exit:
            return side * (b["close"] - e)
        if how == "BE 250" and not be_on and (side * ((b["high"] if side > 0 else b["low"]) - e)) >= 250:
            be_on, stop2 = True, e + side * 10.0
    return op["pts"]


def _worker(k: int):
    d, inp, ww = _DAYS[k]
    asset = "WIN"
    B.CTX["variant"] = B.VARIANTS["A (atual)"]
    B.CTX["zones"] = B.zones_for(ww.get(asset) or [], asset)
    bars = inp[asset]["bars"]
    st = B.replay_live(d, bars, inp[asset]["walls"], asset)
    out = []
    for o in st["modes"]["card_op"]["ops"]:
        if o["status"] != "ENCERRADA":
            continue
        assert abs(float(bars[o["entry_idx"]]["open"]) - o["entry_price"]) < 1e-6
        inz = any(lo <= o["entry_price"] <= hi for lo, _, hi in B.CTX["zones"])
        out.append({"d": d, "pts": o["pts"], "inzone": inz,
                    "c2": {v: second_contract(o, bars, v) for v in V2}})
    return out


def stats(rows: list[dict], key, cost: float, half: str) -> dict:
    by_day: dict = {}
    by_month: dict = {}
    n = 0
    for r in rows:
        p, q = key(r)
        n += q
        by_day[r["d"]] = by_day.get(r["d"], 0.0) + p - q * cost
        by_month[r["d"][:7]] = by_month.get(r["d"][:7], 0.0) + p
    eq = peak = dd = 0.0
    for d in sorted(by_day):
        eq += by_day[d]
        peak = max(peak, eq)
        dd = min(dd, eq - peak)
    gross = sum(key(r)[0] for r in rows)
    return {"bruto": gross, "liquido": gross - n * cost, "dd": dd, "pior_dia": min(by_day.values()),
            "h1": sum(v for d, v in by_day.items() if d < half), "h2": sum(v for d, v in by_day.items() if d >= half),
            "meses": by_month}


def main() -> int:
    asset = sys.argv[1]
    assert asset == "WIN"
    for dd in sys.argv[2:]:
        dd = os.path.expanduser(dd)
        for f in sorted(glob.glob(os.path.join(dd, "entradas", "*.json"))):
            d = os.path.basename(f)[:10]
            inp = json.load(open(f, encoding="utf-8"))
            if asset in inp:
                _DAYS.append((d, inp, json.load(open(os.path.join(dd, "walls_largura", f"{d}.json")))))
    _DAYS.sort(key=lambda x: x[0])
    with ProcessPoolExecutor(max_workers=max(1, (os.cpu_count() or 2) - 4),
                             mp_context=multiprocessing.get_context("fork")) as ex:
        rows = [r for part in ex.map(_worker, range(len(_DAYS))) for r in part]
    cost = B.COST[asset]
    days = sorted({r["d"] for r in rows})
    half = days[len(days) // 2]
    print(f"== {asset}: {len(rows)} operações em {len(days)} pregões ({days[0]} a {days[-1]}); "
          f"{sum(r['inzone'] for r in rows)} dentro da zona. Custo {cost:g} pts por contrato. 2ª metade a partir de {half}\n")
    print(f"  {'2º contrato':24s} {'só ele':>8s} {'total 2 contr.':>14s} {'líquido':>8s} {'1ª met.':>8s} {'2ª met.':>8s} {'drawdown':>9s} {'pior dia':>9s}")
    base1 = stats(rows, lambda r: (r["pts"], 1), cost, half)
    lines = [("1 contrato só (atual)", base1, base1["bruto"])]
    lines.append(("2 contratos na atual", stats(rows, lambda r: (2 * r["pts"], 2), cost, half), base1["bruto"]))
    res = {}
    for v in V2:
        s = stats(rows, lambda r, v=v: (r["pts"] + r["c2"][v], 2), cost, half)
        res[v] = s
        lines.append((f"sempre, {v}", s, sum(r["c2"][v] for r in rows)))
    for v in V2:
        s = stats(rows, lambda r, v=v: (r["pts"] + (r["c2"][v] if r["inzone"] else 0), 2 if r["inzone"] else 1), cost, half)
        lines.append((f"só na zona, {v}", s, sum(r["c2"][v] for r in rows if r["inzone"])))
    for lab, s, alone in lines:
        print(f"  {lab:24s} {alone:+8.0f} {s['bruto']:+14.0f} {s['liquido']:+8.0f} {s['h1']:+8.0f} {s['h2']:+8.0f} {s['dd']:+9.0f} {s['pior_dia']:+9.0f}")
    print(f"\n  por mês, bruto do 2º contrato sozinho (sempre):")
    print("  " + f"{'mês':8s}{'atual':>8s}" + "".join(f"{v[:10]:>11s}" for v in V2))
    for m in sorted(base1["meses"]):
        rm = [r for r in rows if r["d"][:7] == m]
        print("  " + f"{m:8s}{sum(r['pts'] for r in rm):+8.0f}" + "".join(f"{sum(r['c2'][v] for r in rm):+11.0f}" for v in V2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
