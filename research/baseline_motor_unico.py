# -*- coding: utf-8 -*-
"""Baseline do motor único (core/div_ops_ledger.py + core/div_engines_view.detect) para conferir se um pull mudou algo.

Guarda duas coisas por pregão, WIN e WDO:
  entradas   barras M5 (com a onda de fluxo) e Walls, como o servidor entregou no dia da captura
  resultado  operações de cada saída, rodando o motor barra a barra sobre essas entradas

Depois de um pull, há duas conferências:
  motor  roda o motor atual sobre as ENTRADAS GUARDADAS. Diferença aqui = mudou o código do motor.
  dados  baixa as entradas de novo do servidor e roda o motor atual. Diferença só aqui (e não no "motor") =
         mudou o servidor (onda de fluxo, Walls, barras), não o motor.

Uso:
  python3 research/baseline_motor_unico.py capturar 2026-12-01 2026-12-17 --base http://127.0.0.1:8081 \
      --dir research/baselines/motor_unico_2026-12
  python3 research/baseline_motor_unico.py conferir --dir research/baselines/motor_unico_2026-12            # motor
  python3 research/baseline_motor_unico.py conferir --dir research/baselines/motor_unico_2026-12 --base URL # + dados

Sai com código 1 se alguma conferência deu diferente.
"""
import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
from datetime import date, datetime, timedelta

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
from core.div_ops_ledger import ASSETS, bars_from_series, replay_view  # noqa: E402

OP_KEYS = ("side", "entry_time", "entry_price", "exit_time", "exit_price", "exit_reason", "pts", "status")


def days(a: str, b: str):
    d, end = date.fromisoformat(a), date.fromisoformat(b)
    while d <= end:
        if d.weekday() < 5:
            yield d.isoformat()
        d += timedelta(days=1)


def fetch_inputs(base: str, d: str) -> dict | None:
    e = json.load(urllib.request.urlopen(f"{base}/api/compass/etapa1?date_str={d}&lite=1", timeout=180))
    if str(e.get("selected_date", ""))[:10] != d:
        return None
    out = {}
    for asset in ASSETS:
        w = e.get(asset)
        if not isinstance(w, dict):
            continue
        bars = [{k: b[k] for k in ("time", "open", "high", "low", "close", "wave")}
                for b in bars_from_series((w.get("caminho_a") or {}).get("m5_dealer_vs_flow_series") or [])]
        walls = [{"type": x.get("type"), "price": float(x["price"])}
                 for x in w.get("all_walls") or [] if isinstance(x, dict) and x.get("price") is not None]
        if bars:
            out[asset] = {"contract": w.get("active_contract"), "source": w.get("source"), "bars": bars, "walls": walls}
    return out or None


def run_engine(d: str, inputs: dict) -> dict:
    res = {}
    for asset, x in inputs.items():
        bars = [dict(b, closed=True) for b in x["bars"]]
        view = replay_view(d, bars, x["walls"], asset)
        res[asset] = {mode: [{k: o.get(k) for k in OP_KEYS} for o in m["ops"]] for mode, m in view["exits"].items()}
    return res


def totals(results: dict) -> dict:
    t = {}
    for d, per in results.items():
        for asset, modes in per.items():
            for mode, ops in modes.items():
                done = [o for o in ops if o["status"] == "ENCERRADA"]
                x = t.setdefault(f"{asset}/{mode}", {"ops": 0, "pos": 0, "neg": 0, "pts": 0.0})
                x["ops"] += len(done)
                x["pos"] += sum(1 for o in done if o["pts"] > 0)
                x["neg"] += sum(1 for o in done if o["pts"] <= 0)
                x["pts"] = round(x["pts"] + sum(o["pts"] for o in done), 2)
    return t


def print_totals(t: dict) -> None:
    for k in sorted(t):
        x = t[k]
        print(f"  {k:12s} {x['ops']:3d} op  {x['pos']:3d} positivas / {x['neg']:3d} negativas  {x['pts']:+9.0f} pts")


def diff(base_res: dict, new_res: dict) -> list[str]:
    out = []
    for d in sorted(set(base_res) | set(new_res)):
        a, b = base_res.get(d), new_res.get(d)
        if a is None or b is None:
            out.append(f"{d}: dia {'novo' if a is None else 'ausente agora'}")
            continue
        for asset in sorted(set(a) | set(b)):
            for mode in sorted(set(a.get(asset, {})) | set(b.get(asset, {}))):
                oa, ob = a.get(asset, {}).get(mode), b.get(asset, {}).get(mode)
                if oa != ob:
                    fa = [(o["entry_time"], o["side"], o["pts"]) for o in oa or []]
                    fb = [(o["entry_time"], o["side"], o["pts"]) for o in ob or []]
                    out.append(f"{d} {asset}/{mode}: antes {fa} | agora {fb}")
    return out


def git_head() -> str:
    try:
        return subprocess.check_output(["git", "-C", ROOT, "rev-parse", "--short", "HEAD"], text=True).strip()
    except Exception:
        return "?"


def cmd_capturar(a) -> int:
    os.makedirs(os.path.join(a.dir, "entradas"), exist_ok=True)
    results = {}
    for d in days(a.start, a.end):
        try:
            inp = fetch_inputs(a.base, d)
        except Exception as exc:
            print(f"{d}: sem dados ({exc})")
            continue
        if not inp:
            print(f"{d}: sem pregão")
            continue
        with open(os.path.join(a.dir, "entradas", f"{d}.json"), "w", encoding="utf-8") as f:
            json.dump(inp, f, ensure_ascii=False, separators=(",", ":"))
        results[d] = run_engine(d, inp)
        print(d, {asset: {m: len(o) for m, o in modes.items()} for asset, modes in results[d].items()}, flush=True)
        time.sleep(a.pause)
    meta = {"capturado_em": datetime.now().isoformat(timespec="seconds"), "commit": git_head(), "base": a.base,
            "dias": sorted(results), "totais": totals(results)}
    with open(os.path.join(a.dir, "resultado.json"), "w", encoding="utf-8") as f:
        json.dump({"meta": meta, "resultado": results}, f, ensure_ascii=False, indent=1)
    print(f"\nBaseline gravada em {a.dir} (commit {meta['commit']}, {len(results)} pregões)")
    print_totals(meta["totais"])
    return 0


def cmd_conferir(a) -> int:
    with open(os.path.join(a.dir, "resultado.json"), encoding="utf-8") as f:
        saved = json.load(f)
    base_res = saved["resultado"]
    print(f"Baseline: commit {saved['meta']['commit']}, capturada em {saved['meta']['capturado_em']}; agora: {git_head()}")
    print_totals(saved["meta"]["totais"])
    bad = False

    motor = {}
    for d in base_res:
        with open(os.path.join(a.dir, "entradas", f"{d}.json"), encoding="utf-8") as f:
            motor[d] = run_engine(d, json.load(f))
    dm = diff(base_res, motor)
    print(f"\n[motor] mesmas entradas, código atual: {'IGUAL' if not dm else f'{len(dm)} diferenças'}")
    for line in dm:
        print("  " + line)
    bad |= bool(dm)

    if a.base:
        dados = {}
        for d in base_res:
            try:
                inp = fetch_inputs(a.base, d)
            except Exception as exc:
                print(f"  {d}: sem dados ({exc})")
                continue
            if inp:
                dados[d] = run_engine(d, inp)
            time.sleep(a.pause)
        dd = diff(base_res, dados)
        print(f"\n[dados] entradas novas de {a.base}: {'IGUAL' if not dd else f'{len(dd)} diferenças'}")
        for line in dd:
            print("  " + line)
        print_totals(totals(dados))
        bad |= bool(dd)
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("capturar")
    c.add_argument("start")
    c.add_argument("end")
    c.add_argument("--base", default="http://127.0.0.1:8081")
    c.add_argument("--dir", required=True)
    c.add_argument("--pause", type=float, default=2.0, help="segundos entre dias (não pesar o servidor no pregão)")
    k = sub.add_parser("conferir")
    k.add_argument("--dir", required=True)
    k.add_argument("--base", default="")
    k.add_argument("--pause", type=float, default=2.0)
    a = ap.parse_args()
    return cmd_capturar(a) if a.cmd == "capturar" else cmd_conferir(a)


if __name__ == "__main__":
    raise SystemExit(main())
