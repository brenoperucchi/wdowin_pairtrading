"""Replay barra a barra do detector de divergências (como seria ao vivo).

Lê o etapa1 de um servidor (ou de um arquivo JSON), roda o detector só com as barras M5 fechadas
até cada instante e imprime quando a lista de divergências muda. Assim aparece a primeira emissão
de cada sinal e quando ele repinta (pivô movido, gatilho novo).

Uso:
  python scripts/replay_divergencias.py --src http://127.0.0.1:8081/api/compass/etapa1
  python scripts/replay_divergencias.py --src etapa1.json --repo /caminho/de/outro/worktree
  --repo escolhe de qual repositório vem o detector (core/div_engines_view.py); padrão: este.
"""
import argparse
import json
import os
import sys
import urllib.request


def load_etapa1(src):
    if src.startswith("http://") or src.startswith("https://"):
        with urllib.request.urlopen(src, timeout=60) as r:
            return json.loads(r.read())
    with open(src, encoding="utf-8") as f:
        return json.load(f)


def bars_and_walls(asset_obj):
    series = (asset_obj.get("caminho_a") or {}).get("m5_dealer_vs_flow_series") or []
    bars = [
        {
            "time": str(p.get("time", ""))[:5],
            "open": float(p.get("open") or 0.0),
            "high": float(p.get("high") or 0.0),
            "low": float(p.get("low") or 0.0),
            "close": float(p.get("close") or 0.0),
            "wave": float(p.get("smart_swing_wave") or 0.0),
        }
        for p in series
        if isinstance(p, dict) and not p.get("is_prev_day") and p.get("time") and p.get("is_bar_closed") is not False
    ]
    walls = [
        {"type": w.get("type"), "price": float(w["price"])}
        for w in (asset_obj.get("all_walls") or [])
        if isinstance(w, dict) and w.get("price") is not None
    ]
    return bars, walls


def replay(detect, asset, bars, walls, engine="v3.2", min_bars=5):
    """Lista de (hora da última barra fechada, divergências) sempre que o resultado muda."""
    out, prev = [], None
    for n in range(min_bars, len(bars) + 1):
        divs = detect(asset, bars[:n], walls, engine, trades=[])
        key = [(d.get("dir"), d.get("f1_time"), d.get("f2_time"), d.get("trigger_time")) for d in divs]
        if key != prev:
            out.append((bars[n - 1]["time"], divs))
            prev = key
    return out


def first_after(bars, hhmm):
    return next((i for i, b in enumerate(bars) if b["time"] >= hhmm), None)


def describe(div, bars):
    side = "VENDA" if div.get("dir") == -1 else "COMPRA"
    txt = f"{side} pivôs {div.get('f1_time')}→{div.get('f2_time')} gatilho {div.get('trigger_time') or '-'}"
    trig = div.get("trigger_time")
    i = first_after(bars, trig) if trig else None
    if i is not None:
        entry = bars[i]["close"]
        after = bars[i + 1:]
        if after:
            sign = -1 if div.get("dir") == -1 else 1
            best = max(sign * (b["high" if sign > 0 else "low"] - entry) for b in after)
            worst = min(sign * (b["low" if sign > 0 else "high"] - entry) for b in after)
            txt += f" | entrada {entry:.0f} (fech. {trig}) máx a favor {best:+.0f} máx contra {worst:+.0f}"
    return txt


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default="http://127.0.0.1:8081/api/compass/etapa1")
    ap.add_argument("--repo", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    ap.add_argument("--asset", default="WIN", choices=["WIN", "WDO"])
    ap.add_argument("--engine", default="v3.2")
    a = ap.parse_args()
    sys.path.insert(0, a.repo)
    from core.div_engines_view import detect

    data = load_etapa1(a.src)
    bars, walls = bars_and_walls(data.get(a.asset) or {})
    print(f"{a.asset} {data.get('selected_date') or ''} barras fechadas: {len(bars)} detector: {a.repo}")
    for hhmm, divs in replay(detect, a.asset, bars, walls, a.engine):
        print(f"até {hhmm}:")
        for d in divs:
            print("   ", describe(d, bars))
        if not divs:
            print("    (nenhuma)")


if __name__ == "__main__":
    main()
