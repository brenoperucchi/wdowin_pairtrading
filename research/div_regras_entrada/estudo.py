# -*- coding: utf-8 -*-
"""Estudo: quando entrar na divergência V3.2 do WIN e como sair.

Para cada pregão do dataset MT5 (~/.cache/mw-dataset), roda o detector `v3.2` barra a barra (só barras
fechadas, como ao vivo) e registra os eventos de cada divergência (identidade = direção + 1º pivô):
  - emissão: a divergência aparece pela primeira vez;
  - gatilho: aparece um gatilho novo (o primeiro ou um depois de repintura).
Regras de entrada (uma posição por vez; entrada na abertura da barra seguinte ao evento):
  A  primeira emissão (o robô do card hoje)
  B  primeiro gatilho de cada divergência, sem reentrada
  C  todo gatilho novo, com reentrada depois de repintura
Saídas:
  fixo      stop 280 / alvo 240 / máx 24 barras (regra SYM_DIV_WIN)
  card_op   stop do card (atrás do pivô +15, mín 100) e sai no sinal oposto (emissão contrária) ou 17:55
  card_fim  stop do card e sai às 17:55
Custo: 10 pts por operação. Entradas até 17:05.
Uso: python3 research/div_regras_entrada/estudo.py [AAAA-MM-DD AAAA-MM-DD]
"""
import csv
import json
import os
import sys

import pandas as pd

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
B2 = "/home/brenoperucchi/Devs/miqueias/wdowin_pairtrading-b2-dataset"
sys.path.insert(0, REPO)
sys.path.insert(0, B2)
from core.div_engines_view import detect  # noqa: E402
from research.div_wall_mt5.enrich import enrich_day  # noqa: E402

D = "/home/brenoperucchi/.cache/mw-dataset"
COST, LAST_ENTRY, EOD = 10.0, "17:05", "17:55"


def load_walls():
    dd = json.load(open(f"{D}/walls/data_3days.json"))
    ww = {d: s["walls"] for d, s in dd["hist_win"]["sessions"].items()}
    ww.update({d: v for d, v in json.load(open(f"{D}/walls/walls_oct26_nov30.json")).items() if isinstance(v, list)})
    w3 = json.load(open(f"{D}/walls/walls_3days.json"))
    for d in ("2026-11-26", "2026-11-27", "2026-11-30"):
        ww[d] = w3[d + "|WIN"]
    return ww


def norm_walls(raw):
    out = []
    for w in raw or []:
        if isinstance(w, dict) and w.get("price") is not None:
            out.append({"type": w.get("type"), "price": float(w["price"])})
    return out


def events_for_day(bars, walls):
    """Lista de eventos (i_barra, tipo, dir, f1, f2, pivô) vistos ao vivo."""
    ev, seen_id, seen_trig = [], set(), set()
    for n in range(5, len(bars) + 1):
        for d in detect("WIN", bars[:n], walls, "v3.2", trades=[]):
            ident = (d["dir"], d["f1_time"])
            if ident not in seen_id:
                seen_id.add(ident)
                ev.append((n - 1, "emissao", d["dir"], d["f1_time"], d["f2_time"], float(d["f2_px"])))
            tt = d.get("trigger_time")
            if tt and tt == bars[n - 1]["time"] and (ident, d["f2_time"], tt) not in seen_trig:
                seen_trig.add((ident, d["f2_time"], tt))
                ev.append((n - 1, "gatilho", d["dir"], d["f1_time"], d["f2_time"], float(d["f2_px"])))
    return ev


def card_stop(e, piv, side):
    return min(e - 100, piv - 15) if side > 0 else max(e + 100, piv + 15)


def simulate(bars, entry_i, side, piv, exit_mode, opp_bars):
    """Entra na abertura da barra entry_i. Devolve (i_saida, motivo, pts brutos)."""
    e = bars[entry_i]["open"]
    if exit_mode == "fixo":
        sl, tp = e - side * 280, e + side * 240
    else:
        sl, tp = card_stop(e, piv, side), None
    for k in range(entry_i, len(bars)):
        b = bars[k]
        if (side > 0 and b["low"] <= sl) or (side < 0 and b["high"] >= sl):
            return k, "stop", side * (sl - e)
        if tp is not None and ((side > 0 and b["high"] >= tp) or (side < 0 and b["low"] <= tp)):
            return k, "alvo", side * (tp - e)
        if exit_mode == "fixo" and k - entry_i + 1 >= 24:
            return k, "tempo", side * (b["close"] - e)
        if exit_mode == "card_op" and k > entry_i and k in opp_bars.get(side, ()):
            return k, "oposto", side * (b["close"] - e)
        if b["time"] >= EOD:
            return k, "fim", side * (b["close"] - e)
    return len(bars) - 1, "fim", side * (bars[-1]["close"] - e)


def run_rule(bars, ev, rule, exit_mode):
    if rule == "A":
        sel = [x for x in ev if x[1] == "emissao"]
    elif rule == "B":
        firsts, sel = set(), []
        for x in ev:
            if x[1] == "gatilho" and (x[2], x[3]) not in firsts:
                firsts.add((x[2], x[3]))
                sel.append(x)
    else:
        sel = [x for x in ev if x[1] == "gatilho"]
    # sinal oposto = emissão de divergência contrária (o card encerra a janela aí)
    opp = {1: {x[0] + 1 for x in ev if x[1] == "emissao" and x[2] == -1},
           -1: {x[0] + 1 for x in ev if x[1] == "emissao" and x[2] == 1}}
    trades, busy_until = [], -1
    for i, _, side, f1, f2, piv in sel:
        ei = i + 1
        if ei >= len(bars) or ei <= busy_until or bars[i]["time"] > LAST_ENTRY:
            continue
        xi, why, pts = simulate(bars, ei, side, piv, exit_mode, opp)
        busy_until = xi
        trades.append({"entry": bars[ei]["time"], "side": side, "f1": f1, "f2": f2, "exit_time": bars[xi]["time"],
                       "why": why, "pts": round(pts - COST, 1)})
    return trades


def main():
    a, b = (sys.argv[1], sys.argv[2]) if len(sys.argv) >= 3 else ("2026-05-11", "2026-11-30")
    ww = load_walls()
    B = pd.read_csv(f"{D}/v1/WIN_bars.csv.gz")
    prices = os.environ.get("MW_PRICES")  # ex.: ~/.cache/mw-dataset/raw/WIN_DOLLAR_M5.csv (troca só o OHLC)
    tag = ""
    if prices:
        P = pd.read_csv(prices)[["date", "time", "open", "high", "low", "close"]]
        B["time"] = B["time"].astype(str).str[:5]
        B = B.merge(P, on=["date", "time"], how="left", suffixes=("", "_p"))
        has = B.close_p.notna()
        print(f"preços de {prices}: {int(has.sum())}/{len(B)} barras trocadas", flush=True)
        for c in ("open", "high", "low", "close"):
            B[c] = B[c + "_p"].where(has, B[c])
        B = B.drop(columns=[c + "_p" for c in ("open", "high", "low", "close")])
        tag = "_" + os.path.basename(prices).split(".")[0]
    out_rows, prev_closes = [], []
    for d, g in B.groupby("date"):
        recs = g.to_dict("records")
        if a <= d <= b and d in ww:
            bars = enrich_day(recs, prev_closes[-200:])
            bars = [{"time": str(x["time"])[:5], "open": float(x["open"]), "high": float(x["high"]), "low": float(x["low"]),
                     "close": float(x["close"]), "wave": float(x["smart_swing_wave"])} for x in bars]
            ev = events_for_day(bars, norm_walls(ww[d]))
            for rule in "ABC":
                for mode in ("fixo", "card_op", "card_fim"):
                    for t in run_rule(bars, ev, rule, mode):
                        out_rows.append({"date": d, "rule": rule, "exit": mode, **t})
            print(d, len(ev), flush=True)
        prev_closes.extend(float(x["close"]) for x in recs)
    path = f"{D}/v1/div_regras_entrada_{a}_{b}{tag}.csv"
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(out_rows[0].keys()))
        w.writeheader()
        w.writerows(out_rows)
    df = pd.DataFrame(out_rows)
    print("arquivo", path)
    for (rule, mode), g in df.groupby(["rule", "exit"]):
        wins, losses = g[g.pts > 0].pts.sum(), -g[g.pts <= 0].pts.sum()
        print(f"{rule} {mode:9s} ops {len(g):4d} total {g.pts.sum():+9.0f} média {g.pts.mean():+6.1f} "
              f"acerto {100 * (g.pts > 0).mean():4.1f}% PF {wins / losses if losses else float('inf'):.2f} "
              f"dias+ {int((g.groupby('date').pts.sum() > 0).sum())}/{g.date.nunique()}")


if __name__ == "__main__":
    main()
