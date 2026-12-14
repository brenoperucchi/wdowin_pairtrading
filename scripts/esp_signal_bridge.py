#!/usr/bin/env python3
"""Ponte de sinais publicados (WIN: ESP, SYM_DIV_WIN, C1a_BRK_WIN): motor do ks4 -> arquivo CSV lido pelo robô MagicWalls_ESP_Paired (MT5 local).

Só leitura no ks4 (um GET em /api/compass/etapa1?lite=1 pelo SSH). Grava `mw_esp_signals.csv` na pasta MQL5/Files do
terminal, de forma atômica, e registra em `~/.cache/mw-live/bridge-AAAA-MM-DD.log` a hora em que viu cada sinal pela
primeira vez (latência = hora vista menos abertura da barra de entrada). Esse log é a prova ao vivo de que a ESP aparece
na hora e não 5 minutos depois.

Uso:
    python3 scripts/esp_signal_bridge.py                 # roda de 09:55 a 17:05 nos dias úteis e sai
    python3 scripts/esp_signal_bridge.py --once --out /caminho/saida.csv   # uma leitura (teste)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import time

FILES_DIR = ("/home/brenoperucchi/VMs/mt5-wine-lab/prefix-jumba-dois/drive_c/MT5-jumba-dois/MQL5/Files")
OUT_NAME = "mw_esp_signals.csv"
STRATEGIES = {"ESP_DIV_V22_WIN", "SYM_DIV_WIN", "C1a_BRK_WIN"}   # entradas de WIN que a página publica e que copiamos
LOG_DIR = os.path.expanduser("~/.cache/mw-live")
REMOTE_PY = ("import urllib.request,sys\n"
             "sys.stdout.buffer.write(urllib.request.urlopen('http://127.0.0.1:8080'+sys.argv[1],timeout=20).read())\n")
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "ControlMaster=auto",
       "-o", "ControlPath=~/.ssh/cm-mwesp-%r@%h:%p", "-o", "ControlPersist=600"]


def fetch(host: str, container: str) -> dict:
    cmd = SSH + [host, f"podman exec -i {container} python3 - '/api/compass/etapa1?lite=1'"]
    p = subprocess.run(cmd, input=REMOTE_PY.encode(), capture_output=True, timeout=30)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode(errors="replace").strip()[:200])
    return json.loads(p.stdout)


def esp_signals(d: dict) -> list[dict]:
    win = d.get("WIN") or {}
    day = win.get("session_date")
    out = []
    for s in (win.get("caminho_a") or {}).get("signals_log") or []:
        if s.get("strategy_id") not in STRATEGIES or s.get("is_prev_day"):
            continue
        out.append({"id": s["id"], "date": day, "time": s["time"], "direction": s["direction"],
                    "entry_price": s["entry_price"], "exit_reason": s.get("exit_reason"), "strategy": s["strategy_id"],
                    "stop_price": s.get("stop_price"), "tp_price": s.get("tp_price"), "time_limit": s.get("time_limit")})
    out.sort(key=lambda x: x["time"])
    return out


def write_csv(path: str, sigs: list[dict]) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", newline="") as fh:
        fh.write("id,date,time,direction,entry_price,strategy,stop_price,tp_price,time_limit\r\n")
        for s in sigs:
            fh.write(",".join("" if v is None else str(v) for v in (s["id"], s["date"], s["time"], s["direction"], s["entry_price"],
                     s["strategy"], s["stop_price"], s["tp_price"], s["time_limit"])) + "\r\n")
    os.replace(tmp, path)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default=os.environ.get("DEPLOY_HOST", "app@ks4"))
    ap.add_argument("--container", default="mt5-a")
    ap.add_argument("--out", default=os.path.join(FILES_DIR, OUT_NAME))
    ap.add_argument("--interval", type=float, default=4.0)
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--start", default="09:55")
    ap.add_argument("--end", default="17:05")
    a = ap.parse_args()

    os.makedirs(LOG_DIR, exist_ok=True)
    seen: dict[str, str] = {}
    fails = 0

    def log(msg: str) -> None:
        line = f"{dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')} {msg}"
        print(line, flush=True)
        if not a.once:                    # a leitura única (teste) não suja o log real de latência
            with open(os.path.join(LOG_DIR, f"bridge-{dt.date.today()}.log"), "a", encoding="utf-8") as fh:
                fh.write(line + "\n")

    while True:
        now = dt.datetime.now()
        hm = now.strftime("%H:%M")
        if not a.once:
            if now.weekday() >= 5 or hm > a.end:
                log("fora da janela, encerrando")
                return 0
            if hm < a.start:
                time.sleep(20)
                continue
        t0 = time.time()
        try:
            sigs = esp_signals(fetch(a.host, a.container))
            fails = 0
        except Exception as exc:  # noqa: BLE001
            fails += 1
            log(f"ERRO ao ler o ks4 ({fails}): {exc}")
            if a.once:
                return 1
            time.sleep(a.interval)
            continue
        write_csv(a.out, sigs)
        for s in sigs:
            if s["id"] in seen:
                continue
            seen[s["id"]] = now.strftime("%H:%M:%S")
            h, m = (int(x) for x in s["time"].split(":"))
            bar = now.replace(hour=h, minute=m, second=0, microsecond=0)
            lat = (now - bar).total_seconds()
            log(f"NOVO {s['id']} {s['direction']} @ {s['entry_price']} entrada {s['time']} visto {seen[s['id']]} "
                f"(+{lat:.0f}s da abertura da barra) estado={s['exit_reason']}")
        if a.once:
            print(f"{len(sigs)} sinais ESP gravados em {a.out} ({time.time() - t0:.2f}s)")
            return 0
        time.sleep(max(0.5, a.interval - (time.time() - t0)))


if __name__ == "__main__":
    sys.exit(main())
