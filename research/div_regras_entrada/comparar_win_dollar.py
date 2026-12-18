"""Compara o M1 do WIN$ (contrato vigente) e do WIN$N exportados do MT5 com as barras M5 do dataset v1.

Para cada pregão: gap de abertura, range do dia e diferença de fechamento M5 contra o v1.
Serve para ver se os dias com salto do v1 (05/10, 26/10, 26/11, 27/11) somem no WIN$.

Uso: python3 research/div_regras_entrada/comparar_win_dollar.py
"""
import os
import sys

import pandas as pd

D = "/home/brenoperucchi/.cache/mw-dataset"
SUSPEITOS = {"2026-10-05", "2026-10-26", "2026-11-26", "2026-11-27"}


def load_m1(path):
    df = pd.read_csv(path)
    t = df["time"]
    if pd.api.types.is_numeric_dtype(t):
        df["dt"] = pd.to_datetime(t, unit="s")
    else:
        df["dt"] = pd.to_datetime(t)
    return df.set_index("dt").sort_index()


def to_m5(m1):
    m5 = m1.resample("5min", label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    m5["date"] = m5.index.strftime("%Y-%m-%d")
    m5["time"] = m5.index.strftime("%H:%M")
    return m5


def per_day(m5):
    g = m5.groupby("date")
    out = pd.DataFrame({"open": g.open.first(), "close": g.close.last(), "high": g.high.max(), "low": g.low.min(),
                        "first": g.time.first(), "last": g.time.last(), "n": g.size()})
    out["range_pct"] = 100 * (out.high - out.low) / out.low
    out["gap_pct"] = 100 * (out.open / out.close.shift(1) - 1)
    return out


def main():
    v1 = pd.read_csv(f"{D}/v1/WIN_bars.csv.gz")
    v1["time"] = v1["time"].astype(str).str[:5]
    vd = v1.groupby("date").agg(open=("open", "first"), close=("close", "last"), high=("high", "max"), low=("low", "min"))
    vd["range_pct"] = 100 * (vd.high - vd.low) / vd.low
    vd["gap_pct"] = 100 * (vd.open / vd.close.shift(1) - 1)
    for name in ("WIN_DOLLAR_M1", "WIN_DOLLAR_N_M1"):
        if not os.path.exists(f"{D}/raw/{name}.csv"):
            print(f"(sem {name}.csv)")
            continue
        m5 = to_m5(load_m1(f"{D}/raw/{name}.csv"))
        m5.to_csv(f"{D}/raw/{name.replace('_M1', '_M5')}.csv")
        pdy = per_day(m5)
        print(f"\n== {name}: {len(pdy)} pregões, {pdy.index.min()} a {pdy.index.max()}, horário {pdy['first'].mode()[0]}-{pdy['last'].mode()[0]}")
        j = m5.merge(v1[["date", "time", "close"]], on=["date", "time"], suffixes=("", "_v1"))
        dif = (j.close - j.close_v1).abs().groupby(j.date).max()
        bad = pdy[(pdy.range_pct > 4) | (pdy.gap_pct.abs() > 4)]
        print("dias com range>4% ou gap>4%:", ", ".join(f"{d} (range {r.range_pct:.1f}% gap {r.gap_pct:+.1f}%)" for d, r in bad.iterrows()) or "nenhum")
        for d in sorted(SUSPEITOS):
            if d in pdy.index:
                r, v = pdy.loc[d], vd.loc[d] if d in vd.index else None
                print(f"  {d}: {name} range {r.range_pct:.1f}% gap {r.gap_pct:+.1f}% | v1 range {v.range_pct:.1f}% gap {v.gap_pct:+.1f}% | dif fechamento M5 máx {dif.get(d, float('nan')):.0f}")
        print("dif fechamento M5 vs v1 (pontos): mediana dos máximos diários", f"{dif.median():.0f}", "| dias com dif>300:", int((dif > 300).sum()))


if __name__ == "__main__":
    sys.exit(main())
