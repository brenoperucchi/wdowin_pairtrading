#!/usr/bin/env python3
"""Feed da conta demo 72033102: copia para o MT5 as operações do registro do motor único (core/div_ops_ledger.py).

Não calcula nada. O publicador (scripts/cloud_publisher.py) grava o registro do WIN barra a barra em
`~/.local/state/magicwalls/ops_ledger/WIN_<data>.json`; o gráfico desenha esse mesmo arquivo. Este script só o traduz para
o CSV que o executor (scripts/esp_paired_executor.py) lê dentro do container:

    CARD_OP  saída "stop do card + oposto"  -> perna P (magic 72100)
    FIXA     saída "fixa 280/240"            -> perna E (magic 72105)

Uma linha por operação. `known_time` = barra de entrada (a operação existe a partir da abertura dela); `end_known` =
hora em que o registro encerrou a operação (qualquer motivo): o executor fecha o que ainda estiver aberto nessa hora.
Operações reconstruídas depois do fato (`catchup`) nunca vão para a conta.

Uso:
    python3 scripts/ops_ledger_feed.py              # ao vivo, 08:55 a 18:05 nos dias úteis
    python3 scripts/ops_ledger_feed.py --once --out x.csv
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time

LEDGER_DIR = os.environ.get("MW_OPS_LEDGER_DIR") or os.path.expanduser("~/.local/state/magicwalls/ops_ledger")
OUT = "/home/brenoperucchi/VMs/mt5-wine-lab/prefix-jumba-dois/drive_c/MT5-jumba-dois/MQL5/Files/mw_esp_signals.csv"
LOG_DIR = os.path.expanduser("~/.cache/mw-live")
CSV_HEADER = "id,date,time,direction,entry_price,strategy,stop_price,tp_price,time_limit,known_time,end_known,exit_reason"
MODES = {"card_op": "CARD_OP", "fixo": "FIXA"}


def _num(x) -> str:
    return "" if x is None else f"{float(x):g}"


def ledger_rows(ledger: dict) -> list[str]:
    """Linhas do CSV para as operações ao vivo do registro (sem as reconstruídas)."""
    date = str(ledger.get("date") or "")
    rows = []
    for mode, strat in MODES.items():
        for op in (ledger.get("modes", {}).get(mode) or {}).get("ops", []):
            if op.get("catchup"):
                continue
            closed = op.get("status") == "ENCERRADA"
            rows.append(",".join([
                f"WIN_{date}_{strat}_{op['label']}_{op['entry_time']}", date, str(op.get("trigger_time") or ""),
                op["direction"], _num(op["entry_price"]), strat, _num(op.get("stop_price")), _num(op.get("target_price")),
                "", op["entry_time"], str(op.get("exit_time") or "") if closed else "", str(op.get("exit_reason") or "") if closed else "",
            ]))
    return rows


def write_csv(path: str, rows: list[str]) -> None:
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        fh.write("\r\n".join([CSV_HEADER, *rows]) + "\r\n")
    os.replace(tmp, path)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--ledger-dir", default=LEDGER_DIR)
    ap.add_argument("--interval", type=float, default=1.0)
    ap.add_argument("--start", default="08:55")
    ap.add_argument("--end", default="18:05")
    ap.add_argument("--once", action="store_true")
    a = ap.parse_args()
    os.makedirs(LOG_DIR, exist_ok=True)

    def log(msg: str) -> None:
        line = f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
        print(line, flush=True)
        if not a.once:
            with open(os.path.join(LOG_DIR, f"ops-feed-{dt.date.today()}.log"), "a", encoding="utf-8") as fh:
                fh.write(line + "\n")

    last: list[str] | None = None
    stale_warned = ""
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
        day = now.date().isoformat()
        path = os.path.join(a.ledger_dir, f"WIN_{day}.json")
        try:
            ledger = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {"date": day}
            rows = ledger_rows(ledger)
            if rows != last:
                write_csv(a.out, rows)
                old = set(last or [])
                for r in rows:
                    if r not in old:
                        log(f"CSV {r}")
                last = rows
            # o registro muda a cada barra M5 fechada (n_closed); parado 12 min em pleno pregão = publicador ou 8081 parados
            age_min = (time.time() - os.path.getmtime(path)) / 60 if os.path.exists(path) else None
            stale = "09:15" <= hm <= "17:55" and (age_min is None or age_min > 12)
            if stale and not stale_warned:
                log(f"ATENCAO: registro do dia parado ou ausente ({path}); a conta não recebe operações novas")
                stale_warned = day
            elif not stale and stale_warned:
                log("registro do dia voltou a andar")
                stale_warned = ""
        except Exception as exc:  # noqa: BLE001
            log(f"ERRO: {exc!r}"[:240])
            if a.once:
                return 1
        if a.once:
            return 0
        time.sleep(a.interval)


if __name__ == "__main__":
    sys.exit(main())
