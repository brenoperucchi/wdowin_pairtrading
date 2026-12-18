"""Compara saídas para a entrada no gatilho da divergência V3.2 do WIN (regras B e C de estudo.py).

Junta maio-novembro (dataset v1, WIN$N) e dezembro (etapa1 da 8081), guarda barras e eventos em cache
e simula cada saída com as mesmas regras de estudo.py: entrada na abertura da barra seguinte ao gatilho,
uma posição por vez, entradas até 17:05, saída forçada 17:55, custo 10 pts, stop checado antes do alvo.

Saídas (parâmetros de simulate):
  stop   "card" (atrás do pivô +15, mín 100) ou número de pontos
  tp     alvo em pontos ou None
  be     move o stop para a entrada depois de X pts a favor (None = não)
  trail  (início, distância): depois de X a favor, stop segue o melhor preço a uma distância fixa
  opp    sai no fechamento da barra após emissão contrária
  tmax   máximo de barras na operação

Uso: python3 research/div_regras_entrada/saidas.py
"""
import glob
import os
import pickle
import sys

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import estudo  # noqa: E402
import estudo_dez  # noqa: E402

D = estudo.D
CACHE = f"{D}/div_eventos_cache.pkl"


def build_cache():
    ww = estudo.load_walls()
    B = pd.read_csv(f"{D}/v1/WIN_bars.csv.gz")
    days, prev = {}, []
    for d, g in B.groupby("date"):
        recs = g.to_dict("records")
        if "2026-05-11" <= d <= "2026-11-30" and d in ww:
            days[d] = (recs, estudo.norm_walls(ww[d]), prev[-200:])
        prev.extend(float(x["close"]) for x in recs)
    for path in sorted(glob.glob(f"{D}/dez/e_2026-12-*.json")):
        d, recs, walls = estudo_dez.load_day(path)
        if recs:
            days[d] = (recs, walls, prev[-200:])
            prev.extend(float(x["close"]) for x in recs)
    out = {}
    for d, (recs, walls, warm) in sorted(days.items()):
        bars = estudo.enrich_day(recs, warm)
        bars = [{"time": str(x["time"])[:5], "open": float(x["open"]), "high": float(x["high"]), "low": float(x["low"]),
                 "close": float(x["close"]), "wave": float(x["smart_swing_wave"])} for x in bars]
        out[d] = (bars, estudo.events_for_day(bars, walls))
        print(d, len(out[d][1]), flush=True)
    pickle.dump(out, open(CACHE, "wb"))
    return out


def simulate(bars, ei, side, piv, opp_bars, stop="card", tp=None, be=None, trail=None, opp=False, tmax=None):
    e = bars[ei]["open"]
    sl = estudo.card_stop(e, piv, side) if stop == "card" else e - side * stop
    tgt = e + side * tp if tp else None
    best = e
    for k in range(ei, len(bars)):
        b = bars[k]
        if (side > 0 and b["low"] <= sl) or (side < 0 and b["high"] >= sl):
            fill = min(sl, b["open"]) if side > 0 else max(sl, b["open"])  # abriu além do stop: sai na abertura
            return k, "stop", side * (fill - e)
        if tgt is not None and ((side > 0 and b["high"] >= tgt) or (side < 0 and b["low"] <= tgt)):
            return k, "alvo", side * (tgt - e)
        # ajustes do stop só valem a partir da barra seguinte (não sabemos a ordem dentro da barra)
        best = max(best, b["high"]) if side > 0 else min(best, b["low"])
        fav = side * (best - e)
        if be is not None and fav >= be:
            sl = max(sl, e) if side > 0 else min(sl, e)
        if trail is not None and fav >= trail[0]:
            t = best - side * trail[1]
            sl = max(sl, t) if side > 0 else min(sl, t)
        if tmax and k - ei + 1 >= tmax:
            return k, "tempo", side * (b["close"] - e)
        if opp and k > ei and k in opp_bars.get(side, ()):
            return k, "oposto", side * (b["close"] - e)
        if b["time"] >= estudo.EOD:
            return k, "fim", side * (b["close"] - e)
    return len(bars) - 1, "fim", side * (bars[-1]["close"] - e)


def run(cache, rule, **kw):
    rows = []
    for d, (bars, ev) in cache.items():
        if rule == "B":
            firsts, sel = set(), []
            for x in ev:
                if x[1] == "gatilho" and (x[2], x[3]) not in firsts:
                    firsts.add((x[2], x[3]))
                    sel.append(x)
        else:
            sel = [x for x in ev if x[1] == "gatilho"]
        opp = {1: {x[0] + 1 for x in ev if x[1] == "emissao" and x[2] == -1},
               -1: {x[0] + 1 for x in ev if x[1] == "emissao" and x[2] == 1}}
        busy = -1
        for i, _, side, f1, f2, piv in sel:
            ei = i + 1
            if ei >= len(bars) or ei <= busy or bars[i]["time"] > estudo.LAST_ENTRY:
                continue
            xi, why, pts = simulate(bars, ei, side, piv, opp, **kw)
            busy = xi
            rows.append({"date": d, "pts": pts - estudo.COST, "why": why})
    return pd.DataFrame(rows)


def summary(df):
    day = df.groupby("date").pts.sum()
    eq = day.cumsum()
    dd = (eq.cummax() - eq).max()
    per = {"mai-ago": day[day.index < "2026-09-01"].sum(), "set-nov": day[(day.index >= "2026-09-01") & (day.index < "2026-12-01")].sum(),
           "dez": day[day.index >= "2026-12-01"].sum()}
    w, l = df[df.pts > 0].pts.sum(), -df[df.pts <= 0].pts.sum()
    return {"ops": len(df), "total": day.sum(), **per, "sem_top3": day.sum() - day.nlargest(3).sum(),
            "PF": round(w / l, 2) if l else None, "acerto%": round(100 * (df.pts > 0).mean(), 1), "maxDD": dd}


EXITS = {
    "fixo 280/240 24b": dict(stop=280, tp=240, tmax=24),
    "fixo 280/240 até 17:55": dict(stop=280, tp=240),
    "fixo 200/200": dict(stop=200, tp=200),
    "fixo 200/350": dict(stop=200, tp=350),
    "fixo 280/400": dict(stop=280, tp=400),
    "card até fechar": dict(),
    "card + oposto": dict(opp=True),
    "card + alvo 240": dict(tp=240),
    "card + alvo 400": dict(tp=400),
    "card + alvo 600": dict(tp=600),
    "card + BE 150": dict(be=150),
    "card + BE 150 + alvo 400": dict(be=150, tp=400),
    "card + trail 150/150": dict(trail=(150, 150)),
    "card + trail 200/250": dict(trail=(200, 250)),
    "card + trail 300/300": dict(trail=(300, 300)),
    "card + oposto + alvo 400": dict(opp=True, tp=400),
    "card + oposto + trail 200/250": dict(opp=True, trail=(200, 250)),
}


def main():
    cache = pickle.load(open(CACHE, "rb")) if os.path.exists(CACHE) and "--rebuild" not in sys.argv else build_cache()
    print(f"{len(cache)} pregões, {min(cache)} a {max(cache)}")
    res = []
    for rule in "BC":
        for name, kw in EXITS.items():
            res.append({"regra": rule, "saída": name, **summary(run(cache, rule, **kw))})
    df = pd.DataFrame(res)
    for c in ("total", "mai-ago", "set-nov", "dez", "sem_top3", "maxDD"):
        df[c] = df[c].round(0).astype(int)
    df.to_csv(f"{D}/div_saidas_resumo.csv", index=False)
    pd.set_option("display.width", 200)
    print(df.to_string(index=False))


if __name__ == "__main__":
    main()
