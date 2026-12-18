"""Mesmo estudo de estudo.py, para os pregões de dezembro baixados da 8081 (etapa1 por date_str).

As barras M5 e o fluxo bruto (buy_vol, sell_vol, lotes, deltas) vêm do etapa1 salvo em
~/.cache/mw-dataset/dez/e_AAAA-MM-DD.json; a onda é recalculada com o mesmo enrich_day do estudo,
com aquecimento pelos fechamentos do dataset v1 até 30/11 e depois pelos dias de dezembro.
As walls são as do próprio etapa1 do dia.

Uso: python3 research/div_regras_entrada/estudo_dez.py [2026-12-01 2026-12-16]
"""
import glob
import json
import os
import sys

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import estudo  # noqa: E402

D = estudo.D


def load_day(path):
    e = json.load(open(path, encoding="utf-8"))
    win = e["WIN"]
    series = (win.get("caminho_a") or {}).get("m5_dealer_vs_flow_series") or []
    recs = [p for p in series if isinstance(p, dict) and not p.get("is_prev_day") and p.get("time")
            and p.get("is_bar_closed") is not False]
    for r in recs:
        r["time"] = str(r["time"])[:5]
    return e.get("selected_date"), recs, estudo.norm_walls(win.get("all_walls"))


def main():
    a, b = (sys.argv[1], sys.argv[2]) if len(sys.argv) >= 3 else ("2026-12-01", "2026-12-31")
    B = pd.read_csv(f"{D}/v1/WIN_bars.csv.gz")
    prev_closes = B[B.date <= "2026-11-30"].close.astype(float).tolist()
    out_rows = []
    for path in sorted(glob.glob(f"{D}/dez/e_2026-12-*.json")):
        d, recs, walls = load_day(path)
        if not recs:
            continue
        if a <= d <= b:
            bars = estudo.enrich_day(recs, prev_closes[-200:])
            bars = [{"time": x["time"], "open": float(x["open"]), "high": float(x["high"]), "low": float(x["low"]),
                     "close": float(x["close"]), "wave": float(x["smart_swing_wave"])} for x in bars]
            ev = estudo.events_for_day(bars, walls)
            for rule in "ABC":
                for mode in ("fixo", "card_op", "card_fim"):
                    for t in estudo.run_rule(bars, ev, rule, mode):
                        out_rows.append({"date": d, "rule": rule, "exit": mode, **t})
            print(d, len(ev), flush=True)
        prev_closes.extend(float(x["close"]) for x in recs)
    path = f"{D}/dez/div_regras_entrada_{a}_{b}.csv"
    pd.DataFrame(out_rows).to_csv(path, index=False)
    df = pd.DataFrame(out_rows)
    print("arquivo", path)
    for (rule, mode), g in df.groupby(["rule", "exit"]):
        wins, losses = g[g.pts > 0].pts.sum(), -g[g.pts <= 0].pts.sum()
        print(f"{rule} {mode:9s} ops {len(g):4d} total {g.pts.sum():+9.0f} média {g.pts.mean():+6.1f} "
              f"acerto {100 * (g.pts > 0).mean():4.1f}% PF {wins / losses if losses else float('inf'):.2f} "
              f"dias+ {int((g.groupby('date').pts.sum() > 0).sum())}/{g.date.nunique()}")


if __name__ == "__main__":
    main()
