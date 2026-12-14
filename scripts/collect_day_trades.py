#!/usr/bin/env python3
"""Coleta, para um pregão, todas as operações que o gráfico mostra (WIN e WDO) e o contexto para analisar uma a uma.

Só leitura. Fontes (as mesmas do gráfico):
  1. `GET /api/compass/etapa1?date_str=D` no motor do ks4 (barras M5, Walls, fluxo e `signals_log` de cada ativo);
  2. o gravador de sinais do ks4 (`~/signals-live/D.jsonl`, um snapshot por minuto): linha do tempo de cada sinal
     (quando apareceu, preço a cada minuto, estado final).

Saída em `<out>/<D>/`: `trades.json` (tudo), `trades.md` (resumo por operação), `bars_<ATIVO>.csv`, `etapa1.json`,
`recorder.jsonl`. O resumo pode ser regerado sem rede com `--offline` (reusa os arquivos já baixados).

Uso:
    python3 scripts/collect_day_trades.py                      # hoje
    python3 scripts/collect_day_trades.py --date 2026-12-01
    python3 scripts/collect_day_trades.py --date 2026-12-01 --offline
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import subprocess
import sys
from collections import OrderedDict

BRT = dt.timezone(dt.timedelta(hours=-3))
# Os `timestamp` das barras e dos sinais são o horário do servidor MT5 (já em BRT) gravado como se fosse UTC:
# 1796115600 vale 09:00 do pregão. Converter como BRT deslocaria tudo em 3 h. Por isso a leitura é sempre em UTC.
SERVER = dt.timezone.utc
POINT_BRL = {"WIN": 0.20, "WDO": 10.0}      # R$ por ponto e por contrato
STEP = {"WIN": 5.0, "WDO": 0.5}

_FETCH = (
    "import urllib.request,sys\n"
    "r=urllib.request.urlopen('http://127.0.0.1:8080'+sys.argv[1],timeout=180)\n"
    "sys.stdout.buffer.write(r.read())\n"
)


def _ssh(host: str, remote: str, stdin: str | None = None) -> bytes:
    p = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", host, remote],
                       input=None if stdin is None else stdin.encode(), capture_output=True, timeout=240)
    if p.returncode != 0:
        raise RuntimeError(f"ssh {host} falhou: {p.stderr.decode(errors='replace').strip()[:300]}")
    return p.stdout


def download(day: str, host: str, container: str, out: str) -> None:
    os.makedirs(out, exist_ok=True)
    raw = _ssh(host, f"podman exec -i {container} python3 - '/api/compass/etapa1?date_str={day}'", stdin=_FETCH)
    with open(os.path.join(out, "etapa1.json"), "wb") as fh:
        fh.write(raw)
    try:
        rec = _ssh(host, f"cat ~/signals-live/{day}.jsonl")
    except RuntimeError as exc:
        print(f"aviso: sem gravador para {day} ({exc})", file=sys.stderr)
        rec = b""
    with open(os.path.join(out, "recorder.jsonl"), "wb") as fh:
        fh.write(rec)


def _hm(epoch: int) -> str:
    return dt.datetime.fromtimestamp(epoch, SERVER).strftime("%H:%M")


def load_timelines(path: str, day: str) -> dict:
    """{(ativo, id): [(hh:mm:ss, snapshot_do_sinal), ...]} só com mudanças, mais o preço do ativo a cada snapshot."""
    tl: dict = {}
    if not os.path.exists(path):
        return tl
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if not line:
            continue
        r = json.loads(line)
        if r.get("k") != "snap":
            continue
        for s in r.get("signals", []):
            if dt.datetime.fromtimestamp(s["timestamp"], SERVER).strftime("%Y-%m-%d") != day:
                continue
            tl.setdefault((r["asset"], s["id"]), []).append((r["ts_brt"][11:19], s))
    return tl


def bars_of(etapa1: dict, asset: str, day: str) -> list[dict]:
    out = []
    for b in etapa1[asset]["caminho_a"]["m5_dealer_vs_flow_series"]:
        if b.get("is_prev_day"):
            continue
        out.append({"t": _hm(b["timestamp"]), "ts": b["timestamp"], "o": b["open"], "h": b["high"], "l": b["low"],
                    "c": b["close"], "closed": bool(b.get("is_bar_closed")), "buy": b.get("buy_vol"),
                    "sell": b.get("sell_vol"), "inst_aggr": b.get("inst_aggr_delta"),
                    "inst_pass": b.get("inst_pass_delta"), "hft_churn": b.get("hft_churn_pct")})
    return out


def analyze(sig: dict, asset: str, timeline: list, bars: list[dict]) -> dict:
    d = sig["dir_num"]
    ep = float(sig["entry_price"])
    path = []                                     # (hh:mm:ss, preço corrente do trade)
    for t, s in timeline:
        path.append((t, float(s["exit_price"])))
    first_seen = timeline[0][0] if timeline else None
    entry_hm = sig["time"]
    late_s = None
    if first_seen:
        h, m, sec = (int(x) for x in first_seen.split(":"))
        eh, em = (int(x) for x in entry_hm.split(":"))
        late_s = (h * 3600 + m * 60 + sec) - (eh * 3600 + em * 60)
    fav = [(p - ep) * d for _, p in path]
    mfe_rec = max(fav) if fav else None
    mae_rec = min(fav) if fav else None
    t_mfe = path[fav.index(mfe_rec)][0] if fav else None
    # a partir das barras M5: de onde o trade entrou até o fim do dia coletado
    after = [b for b in bars if b["ts"] >= sig["timestamp"]]
    excursion = {}
    for n in (3, 6, 12, 24):
        seg = after[:n]
        if seg:
            hi = max(b["h"] for b in seg)
            lo = min(b["l"] for b in seg)
            excursion[f"{n}b"] = {"favor": (hi - ep) if d == 1 else (ep - lo), "contra": (ep - lo) if d == 1 else (hi - ep)}
    day_hi = max((b["h"] for b in after), default=ep)
    day_lo = min((b["l"] for b in after), default=ep)
    mfe_day = (day_hi - ep) if d == 1 else (ep - day_lo)
    realized = (float(sig["exit_price"]) - ep) * d
    mult = POINT_BRL[asset]
    return {
        "id": sig["id"], "asset": asset, "strategy": sig["strategy_id"], "direction": sig["direction"],
        "entry_time": entry_hm, "entry_price": ep, "contracts": sig.get("contracts"),
        "stop_price": sig.get("stop_price"), "tp_price": sig.get("tp_price"), "tp_tag": sig.get("tp_tag"),
        "be_trigger_price": sig.get("be_trigger_price"), "be_stop_price": sig.get("be_stop_price"),
        "exit_time": sig.get("exit_time"), "exit_price": float(sig["exit_price"]), "exit_reason": sig["exit_reason"],
        "status": sig.get("validation_status"), "reason": sig.get("reason"),
        "realized_pts": realized, "realized_brl_1c": realized * mult,
        "first_seen": first_seen, "seen_late_s": late_s,
        "first_seen_price": path[0][1] if path else None,
        "mfe_pts_recorder": mfe_rec, "mae_pts_recorder": mae_rec, "time_of_mfe": t_mfe,
        "mfe_pts_day_after_entry": mfe_day, "excursion_m5": excursion,
        "path": path,
    }


def build(day: str, out: str) -> dict:
    etapa1 = json.load(open(os.path.join(out, "etapa1.json"), encoding="utf-8"))
    tls = load_timelines(os.path.join(out, "recorder.jsonl"), day)
    result = {"date": day, "generated_at": dt.datetime.now(BRT).isoformat(timespec="seconds"), "assets": OrderedDict()}
    for asset in ("WIN", "WDO"):
        a = etapa1[asset]
        bars = bars_of(etapa1, asset, day)
        with open(os.path.join(out, f"bars_{asset}.csv"), "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(bars[0]) if bars else ["t"])
            w.writeheader()
            w.writerows(bars)
        trades = [analyze(s, asset, tls.get((asset, s["id"]), []), bars) for s in a["caminho_a"]["signals_log"]
                  if dt.datetime.fromtimestamp(s["timestamp"], SERVER).strftime("%Y-%m-%d") == day]
        trades.sort(key=lambda t: (t["entry_time"], t["id"]))
        walls = [{"type": w_["type"], "price": w_["price"], "label": w_["label"], "touches": w_.get("touch_count"),
                  "tier": w_.get("wall_tier")} for w_ in a.get("all_walls", [])]
        result["assets"][asset] = {
            "contract": a["active_contract"], "source": a["source"], "open": a["open_price"], "high": a["high_price"],
            "low": a["low_price"], "last": a["last_price"], "vwap": a.get("vwap"), "gamma_flip": a.get("gamma_flip"),
            "max_gamma": a.get("max_gamma"), "min_gamma": a.get("min_gamma"),
            "flow_windows": a["caminho_a"].get("flow_windows"), "walls": walls, "bars": bars, "trades": trades,
        }
    with open(os.path.join(out, "trades.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)
    write_md(result, os.path.join(out, "trades.md"))
    return result


def write_md(res: dict, path: str) -> None:
    L = [f"# Operações de {res['date']} (gerado {res['generated_at']})", ""]
    tot_brl = 0.0
    for asset, a in res["assets"].items():
        L += [f"## {asset} ({a['contract']}) · abertura {a['open']} · máx {a['high']} · mín {a['low']} · último {a['last']}", ""]
        if not a["trades"]:
            L += ["Sem operações.", ""]
            continue
        L += ["| Entrada | Estratégia | Lado | Preço | Saída | Motivo | Pts | R$ (1 ctr) | Visto às | Melhor ponto até a saída | Melhor ponto até agora |",
              "|---|---|---|---|---|---|---|---|---|---|---|"]
        for t in a["trades"]:
            tot_brl += t["realized_brl_1c"]
            late = f"{t['first_seen']} (+{t['seen_late_s'] // 60} min)" if t["seen_late_s"] and t["seen_late_s"] >= 60 else (t["first_seen"] or "-")
            mfe = f"{t['mfe_pts_recorder']:+.1f}" if t["mfe_pts_recorder"] is not None else "-"
            L.append(f"| {t['entry_time']} | {t['strategy']} | {t['direction']} | {t['entry_price']:g} | {t['exit_time']} @ {t['exit_price']:g} "
                     f"| {t['exit_reason']} | {t['realized_pts']:+.1f} | {t['realized_brl_1c']:+.0f} | {late} | {mfe} | {t['mfe_pts_day_after_entry']:+.1f} |")
        L.append("")
    L += [f"Total do dia com 1 contrato por operação: R$ {tot_brl:+.0f}", ""]
    open(path, "w", encoding="utf-8").write("\n".join(L))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date", default=dt.datetime.now(BRT).strftime("%Y-%m-%d"))
    ap.add_argument("--host", default=os.environ.get("DEPLOY_HOST", "app@ks4"))
    ap.add_argument("--container", default="mt5-a")
    ap.add_argument("--out", default=os.path.expanduser("~/.cache/mw-live"))
    ap.add_argument("--offline", action="store_true", help="não baixa nada, reusa os arquivos do dia")
    a = ap.parse_args()
    out = os.path.join(a.out, a.date)
    if not a.offline:
        download(a.date, a.host, a.container, out)
    res = build(a.date, out)
    n = sum(len(x["trades"]) for x in res["assets"].values())
    print(f"{a.date}: {n} operações ({', '.join(f'{k} {len(v['trades'])}' for k, v in res['assets'].items())}) em {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
