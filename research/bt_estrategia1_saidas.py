# -*- coding: utf-8 -*-
"""Saídas alternativas da Estratégia 1 (stop do card + sinal oposto) sobre as entradas congeladas da baseline.

Pedido do Breno em 18/12/2026: a C2 do dia ficou comprada quando o motor deu um gatilho de venda (reentrada da V1)
às 13:25 e quando o preço chegou na zona de reversão de venda (W3, 167.838 a 168.238). Variantes testadas, só na
Estratégia 1 (a Estratégia 2, fixa 280/240, não muda):

  A        atual: sai no stop do card, no fechamento da barra seguinte a uma divergência contrária NOVA, ou às 17:55
  B        A + gatilho contrário (inclusive reentrada) também conta como sinal oposto
  C        A + "virar a mão": no gatilho contrário sai na abertura da barra seguinte e entra na direção nova
  Z-borda  A + alvo na zona de reversão contrária mais próxima: primeiro toque (borda de baixo p/ compra)
  Z-meio   A + alvo no meio da zona (o preço da Wall)
  Z-max    A + alvo no extremo da zona (borda de cima p/ compra, de baixo p/ venda)
  B+Z-meio B e Z-meio juntos
  S2       A + a Estratégia 2 entrou na direção contrária (só WIN, que tem Estratégia 2)
  B+Z-borda / S2+Z-borda  as combinações do pedido de 18/12: sai no que vier primeiro (stop, zona contrária,
           divergência contrária nova, sinal contrário, 17:55)

Zonas: as mesmas caixas do gráfico (regime-dashboard/src/utils/reversalZones.js): Walls de largura 2 e 3, ±200 pts
no WIN e ±4 no WDO (meia-largura padrão; o gráfico usa a mesma quando a auditoria não responde). Para compra, a zona
contrária é a primeira caixa inteira acima da entrada; para venda, a primeira inteira abaixo. Sem caixa daquele
lado, valem só as saídas da A. A W1 de reserva do gráfico não entra.

Simulação: barra a barra como ao vivo (barras fechadas + a seguinte como barra em formação), com o mesmo motor
(core/div_ops_ledger.py), trocando só a regra de saída. A variante A reproduz a baseline.

Uso:
  python research/bt_estrategia1_saidas.py --base http://127.0.0.1:8081 \
      research/baselines/motor_unico_2026-11 research/baselines/motor_unico_2026-12
"""
import argparse
import glob
import json
import os
import sys
import urllib.request

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
import core.div_ops_ledger as L  # noqa: E402
from core.div_engines_view import detect  # noqa: E402

HALF = {"WIN": 200.0, "WDO": 4.0}
VARIANTS = {
    "A (atual)": {},
    "B gatilho contrário": {"opp": "gatilho"},
    "C virar a mão": {"virada": True},
    "Z-borda": {"zone": "borda"},
    "Z-meio": {"zone": "meio"},
    "Z-max": {"zone": "max"},
    "B + Z-meio": {"opp": "gatilho", "zone": "meio"},
    "S2": {"opp": "estrategia2"},
    "B + Z-borda": {"opp": "gatilho", "zone": "borda"},
    "S2 + Z-borda": {"opp": "estrategia2", "zone": "borda"},
    # ideias de 18/12 depois do diagnóstico das perdas (stops = -94.865 em 212 operações no dataset local)
    "BE 150": {"be": 150},
    "BE 250": {"be": 250},
    "BE 400": {"be": 400},
    "sem 10h": {"skip": ("10:00", "11:00")},
    "Z-max encerra dia": {"zone": "max", "zone_stop_day": True},
    "Z-borda encerra dia": {"zone": "borda", "zone_stop_day": True},
}
_orig_open_op = L._open_op
_orig_check_levels = L._check_levels
_orig_process_entries = L._process_entries
CTX: dict = {}


def zones_for(walls_w: list[dict], asset: str) -> list[tuple[float, float, float]]:
    h = HALF[asset]
    return sorted((float(w["price"]) - h, float(w["price"]), float(w["price"]) + h)
                  for w in walls_w if w.get("type") == "Wall" and int(w.get("width") or 1) >= 2)


def zone_target(entry: float, side: int, how: str):
    zs = CTX["zones"]
    if side > 0:
        cand = [z for z in zs if z[0] > entry]
        if not cand:
            return None
        lo, mid, hi = cand[0]
        return {"borda": lo, "meio": mid, "max": hi}[how]
    cand = [z for z in zs if z[2] < entry]
    if not cand:
        return None
    lo, mid, hi = cand[-1]
    return {"borda": hi, "meio": mid, "max": lo}[how]


def patched_open_op(st, mode, ev, entry_bar, entry_idx, at, catchup):
    op = _orig_open_op(st, mode, ev, entry_bar, entry_idx, at, catchup)
    v = CTX["variant"]
    if mode == "card_op" and v.get("zone"):
        tp = zone_target(op["entry_price"], op["side"], v["zone"])
        op["target_price"] = float(tp) if tp is not None else None
    if mode == "card_op":
        op["_e1"] = True
    return op


def patched_check_levels(op, bar, at):
    """BE: depois de andar X pts a favor (medido em barra fechada), o stop vai para a entrada + 10 (custo)."""
    hit = _orig_check_levels(op, bar, at)
    be = CTX["variant"].get("be")
    if hit and op.get("_e1") and op.get("exit_reason") == "alvo" and CTX["variant"].get("zone_stop_day"):
        CTX["day_blocked"] = True
    if hit or not be or not op.get("_e1") or not bar.get("closed"):
        return hit
    e, side = op["entry_price"], op["side"]
    fav = (bar["high"] - e) if side > 0 else (e - bar["low"])
    if fav >= be:
        op["stop_price"] = max(op["stop_price"], e + 10) if side > 0 else min(op["stop_price"], e - 10)
    return False


def patched_opp_bars(st, side):
    opp = CTX["variant"].get("opp")
    kinds = ("emissao", "gatilho") if opp == "gatilho" else ("emissao",)
    bars = {e["idx"] + 1 for e in st["events"] if e["kind"] in kinds and e["dir"] == -side}
    if opp == "estrategia2" and "fixo" in st["modes"]:
        # a Estratégia 2 entrou na direção contrária: fecha no fechamento da barra de entrada dela
        bars |= {o["entry_idx"] for o in st["modes"]["fixo"]["ops"] if o["side"] == -side}
    return bars


def patched_process_entries(st, mode, allbars, n_closed, at, catchup):
    v = CTX["variant"]
    if mode == "card_op" and (v.get("skip") or CTX.get("day_blocked")):
        used = st["modes"][mode].setdefault("used_events", [])
        for ev_i, ev in enumerate(st["events"]):
            if ev["kind"] == "gatilho" and ev_i not in used and (
                    CTX.get("day_blocked") or (v.get("skip") and v["skip"][0] <= ev["bar_time"] < v["skip"][1])):
                used.append(ev_i)
    if mode == "card_op" and CTX["variant"].get("virada"):
        ms = st["modes"][mode]
        used = ms.setdefault("used_events", [])
        for ev_i, ev in enumerate(st["events"]):
            if ev["kind"] != "gatilho" or ev_i in used or ms["open"] is None:
                continue
            ei = ev["idx"] + 1
            if ei >= len(allbars) or ev["bar_time"] > L.LAST_ENTRY:
                continue
            op = ms["ops"][ms["open"]]
            if op["side"] == -ev["dir"] and op["entry_idx"] < ei:
                bar = allbars[ei]
                L._close_op(op, bar, "virada", bar["open"], at)
                op["exit_idx"] = ei - 1  # libera a entrada contrária na mesma abertura
                ms["open"] = None
    return _orig_process_entries(st, mode, allbars, n_closed, at, catchup)


L._open_op = patched_open_op
L._opp_bars = patched_opp_bars
L._process_entries = patched_process_entries
L._check_levels = patched_check_levels


def replay_live(d: str, bars: list[dict], walls: list[dict], asset: str) -> dict:
    st = L.new_state(d, asset)
    CTX["day_blocked"] = False
    n_all = len(bars)
    for n in range(1, n_all + 1):
        bs = [dict(b, closed=True) for b in bars[:n]]
        if n < n_all:
            bs.append(dict(bars[n], closed=False))
        L.step(st, bs, walls, detect, now=f"{d}T00:00:00")
    return st


def fetch_walls_w(base: str, d: str, cache: str) -> dict:
    p = os.path.join(cache, f"{d}.json")
    if os.path.exists(p):
        return json.load(open(p, encoding="utf-8"))
    e = json.load(urllib.request.urlopen(f"{base}/api/compass/etapa1?date_str={d}&lite=1", timeout=180))
    out = {a: [{"type": w.get("type"), "price": w.get("price"), "width": w.get("width")}
               for w in (e.get(a) or {}).get("all_walls") or [] if isinstance(w, dict) and w.get("price") is not None]
           for a in ("WIN", "WDO")}
    os.makedirs(cache, exist_ok=True)
    json.dump(out, open(p, "w", encoding="utf-8"))
    return out


COST = {"WIN": 10.0, "WDO": 0.5}
_DAYS: list = []


def _run_one(job):
    name, k, asset = job
    d, inp, ww = _DAYS[k]
    CTX["variant"] = VARIANTS[name]
    CTX["zones"] = zones_for(ww.get(asset) or [], asset)
    st = replay_live(d, inp[asset]["bars"], inp[asset]["walls"], asset)
    return name, d, [(o["pts"], o["exit_reason"]) for o in st["modes"]["card_op"]["ops"] if o["status"] == "ENCERRADA"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dirs", nargs="+")
    ap.add_argument("--base", default="http://127.0.0.1:8081")
    ap.add_argument("--variants", default="", help="nomes separados por vírgula (padrão: todas)")
    ap.add_argument("--assets", default="WIN,WDO")
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) - 4))
    a = ap.parse_args()
    names = [n.strip() for n in a.variants.split(",") if n.strip()] or list(VARIANTS)
    days = []
    for dd in a.dirs:
        for f in sorted(glob.glob(os.path.join(dd, "entradas", "*.json"))):
            d = os.path.basename(f)[:10]
            days.append((d, json.load(open(f, encoding="utf-8")), fetch_walls_w(a.base, d, os.path.join(dd, "walls_largura"))))
    days.sort(key=lambda x: x[0])
    _DAYS[:] = days
    print(f"{len(days)} pregões: {days[0][0]} a {days[-1][0]}\n")
    for asset in [x.strip() for x in a.assets.split(",")]:
        cost = COST[asset]
        print(f"== {asset} · Estratégia 1 (1 contrato; 'líquido' desconta {cost:g} pts por operação)")
        half = days[len(days) // 2][0]
        print(f"  {'variante':18s} {'op':>4s} {'pos':>4s} {'bruto':>8s} {'líquido':>8s} {'1ª met.':>8s} {'2ª met.':>8s} {'drawdown':>9s} {'meses+':>7s}  saídas  (2ª metade a partir de {half})")
        monthly: dict = {}
        jobs = [(nm, k, asset) for nm in names for k, (d, inp, _) in enumerate(days) if asset in inp]
        import multiprocessing
        from concurrent.futures import ProcessPoolExecutor
        # fork: os processos herdam _DAYS e os remendos no motor (o padrão do Python 3.14 é forkserver)
        with ProcessPoolExecutor(max_workers=a.jobs, mp_context=multiprocessing.get_context("fork")) as ex:
            got = list(ex.map(_run_one, jobs, chunksize=4))
        res: dict = {}
        for nm, d, ops in got:
            res.setdefault(nm, {})[d] = ops
        for name in names:
            n = pos = 0
            pts = 0.0
            why: dict = {}
            by_day: list = []
            for d in sorted(res.get(name, {})):
                dp = 0.0
                for p, r in res[name][d]:
                    n += 1
                    pos += p > 0
                    pts += p
                    dp += p - cost
                    why[r] = why.get(r, 0) + 1
                by_day.append((d, dp))
                m = monthly.setdefault(d[:7], {})
                m[name] = m.get(name, 0.0) + dp
            eq = peak = dd = 0.0
            for _, dp in by_day:
                eq += dp
                peak = max(peak, eq)
                dd = min(dd, eq - peak)
            mpos = sum(1 for mm in monthly.values() if mm.get(name, 0) > 0)
            h1 = sum(dp for d, dp in by_day if d < half)
            h2 = sum(dp for d, dp in by_day if d >= half)
            print(f"  {name:18s} {n:4d} {pos:4d} {pts:+8.0f} {pts - n * cost:+8.0f} {h1:+8.0f} {h2:+8.0f} {dd:+9.0f} {mpos:>3d}/{len(monthly):<3d}  {why}")
        print(f"\n  por mês (líquido, pts):")
        print("  " + f"{'mês':8s}" + "".join(f"{nm[:16]:>18s}" for nm in names))
        for mo in sorted(monthly):
            print("  " + f"{mo:8s}" + "".join(f"{monthly[mo].get(nm, 0):+18.0f}" for nm in names))
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
