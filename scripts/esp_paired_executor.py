#!/usr/bin/env python3
"""Executor da conta demo 72033102: segue as operações do motor único (core/div_ops_ledger.py), as mesmas do gráfico.

Roda no Python do Wine, dentro do container do terminal. Lê `mw_esp_signals.csv`, escrito por scripts/ops_ledger_feed.py
a partir do registro que o publicador grava barra a barra. Não decide entrada nem saída por conta própria:

    CARD_OP  perna P  magic 72100   stop do card + saída no sinal oposto (saída padrão do gráfico)
    FIXA     perna E  magic 72105   stop 280, alvo 240, 24 barras (saída "Fixa 280/240" do gráfico)

- Entrada: a mercado assim que a linha aparece (a operação nasce na abertura da barra `known_time`); linha com mais de
  MAX_AGE_S segundos não abre (sem retroativo).
- Stop e alvo: os PREÇOS do registro, postos na corretora. Se o preço já passou do stop, não abre.
- Saída: quando o registro encerra a operação (`end_known`, qualquer motivo: oposto, tempo, fim do dia, ou stop/alvo que
  a corretora ainda não pegou), fecha a mercado. Rede de segurança: 17:58.
- Contrato: o WIN com o vencimento mais próximo DEPOIS de hoje, lido do próprio MT5 (rola na quarta do vencimento, como a
  B3). Antes, o símbolo era fixo (WINZ26) e a conta parou em 16/12/2026, quando ele venceu.

Sem `--live` nada é enviado (ensaio com pernas virtuais). Uso, dentro do container:
    wine "C:\\Program Files\\Python312\\python.exe" C:\\mw_esp\\esp_paired_executor.py [--live] [--smoke]
"""
from __future__ import annotations

import argparse
import csv
import json
import datetime as dt
import os
import re
import sys
import time

import MetaTrader5 as mt5

TERMINAL = r"C:\MT5-jumba-dois\terminal64.exe"
SIGNALS = r"C:\MT5-jumba-dois\MQL5\Files\mw_esp_signals.csv"
OUTDIR = r"C:\mw_esp"
TICK = 5.0
LEGS = {"P": dict(magic=72100), "E": dict(magic=72105)}
STRATEGY_LEG = {"CARD_OP": "P", "FIXA": "E"}
TAGS = {"CARD_OP": "OPC", "FIXA": "OPF"}       # vai no comentário da ordem
EOD_MIN = 17 * 60 + 58                          # o registro encerra às 17:55; isto é só rede de segurança
WIN_START, WIN_END = 9 * 60, 17 * 60 + 10       # o registro só abre entradas até 17:05
MAX_AGE_S = 90
MAX_SIGNALS_DAY = 30
DEVIATION = 100
WIN_RE = re.compile(r"^WIN[GJMQVZ]\d{2}$")


def rt(p: float) -> float:
    return round(round(p / TICK) * TICK, 2)


def pick_win_symbol(symbols, today: dt.date) -> str:
    """Contrato WIN vigente: o de vencimento mais próximo estritamente depois de hoje (no dia do vencimento já rola)."""
    best = None
    for s in symbols or []:
        if not WIN_RE.match(s.name or "") or not s.expiration_time:
            continue
        exp = dt.datetime.fromtimestamp(s.expiration_time, dt.timezone.utc).date()
        if exp > today and (best is None or exp < best[0]):
            best = (exp, s.name)
    return best[1] if best else ""


def stop_ok(direction: int, ref: float, stop: float | None) -> bool:
    return stop is None or (ref - stop) * direction > 0


class Exec:
    def __init__(self, symbol: str, live: bool):
        self.sym, self.live = symbol, live
        self.done: set[str] = set()
        self.day = None
        self.n_today = 0
        self.real: dict[int, dict] = {}      # ticket -> info
        self.virt: list[dict] = []
        self.end_at: dict[str, dt.datetime] = {}   # id -> hora em que o registro encerrou a operação
        self.end_why: dict[str, str] = {}
        self.meta: dict[str, dict] = {}
        os.makedirs(OUTDIR, exist_ok=True)
        self._load_done()

    def save_state(self) -> None:
        """Pernas reais abertas (ticket -> dados): permite reassumir depois de um reinício do serviço."""
        st = {str(t): dict(sid=i["sid"], leg=i["leg"], d=i["d"], bar=i["bar"].isoformat(), tag=i.get("tag", ""),
                           strat=i.get("strat", "")) for t, i in self.real.items()}
        tmp = self._p("esp_paired_state.json.tmp")
        open(tmp, "w", encoding="utf-8").write(json.dumps(st))
        os.replace(tmp, self._p("esp_paired_state.json"))

    # ---------- arquivos ----------
    def _p(self, name: str) -> str:
        return os.path.join(OUTDIR, name)

    def _load_done(self) -> None:
        if os.path.exists(self._p("esp_paired_done.csv")):
            for line in open(self._p("esp_paired_done.csv"), encoding="utf-8"):
                if line.strip():
                    self.done.add(line.split(",")[0])

    def mark(self, sid: str, why: str) -> None:
        self.done.add(sid)
        with open(self._p("esp_paired_done.csv"), "a", encoding="utf-8") as fh:
            fh.write(f"{sid},{why}\n")

    def audit(self, ev: str, sid: str, leg: str, a="", b="", note="") -> None:
        line = f"{self.now()},{ev},{sid},{leg},{a},{b},{note}"
        print(line, flush=True)
        with open(self._p("esp_paired_audit.csv"), "a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    # ---------- mercado ----------
    def tick(self):
        return mt5.symbol_info_tick(self.sym)

    def now(self) -> dt.datetime:
        tk = self.tick()
        if tk:
            return dt.datetime.fromtimestamp(tk.time, dt.timezone.utc).replace(tzinfo=None)
        # Sem tick (conexão caiu, símbolo não carregado): relógio da máquina em BRT, como no fim do dia. O relógio do sistema
        # em UTC dava ~3 h à frente e o due() via 17:58 passado às 15:00, fechando as pernas reais (revisão de 21/12).
        return dt.datetime.now()

    def fills(self):
        fm = mt5.symbol_info(self.sym).filling_mode
        order = []
        if fm & 2:
            order.append(mt5.ORDER_FILLING_IOC)
        order.append(mt5.ORDER_FILLING_RETURN)
        if fm & 1:
            order.append(mt5.ORDER_FILLING_FOK)
        return order

    def send(self, req: dict):
        last = None
        for f in self.fills():
            r = mt5.order_send({**req, "type_filling": f, "type_time": mt5.ORDER_TIME_GTC})
            last = r
            if r is not None and r.retcode in (mt5.TRADE_RETCODE_DONE, mt5.TRADE_RETCODE_PLACED):
                return r
            if r is not None and r.retcode != 10030:      # 10030 = filling não suportado: tenta o próximo
                break
        return last

    # ---------- sinais ----------
    def read_signals(self):
        if not os.path.exists(SIGNALS):
            return []
        return [row for row in csv.DictReader(open(SIGNALS, encoding="utf-8")) if row.get("id")]

    def adopt(self) -> None:
        """Reassume posições abertas das pernas (reinício do serviço no meio do pregão)."""
        legs = {c["magic"]: leg for leg, c in LEGS.items()}
        try:
            st = json.load(open(self._p("esp_paired_state.json"), encoding="utf-8"))
        except (OSError, ValueError):
            st = {}
        for p in mt5.positions_get(symbol=self.sym) or []:
            leg = legs.get(p.magic)
            if not leg or p.ticket in self.real:
                continue
            m = st.get(str(p.ticket))
            if m is None:
                self.audit("ADOPT_SKIP", "-", leg, f"{p.ticket}", "", "posição da perna sem estado salvo: fica com stop/alvo da corretora")
                continue
            info = dict(sid=m["sid"], leg=leg, d=m["d"], bar=dt.datetime.fromisoformat(m["bar"]), open=p.price_open,
                        tag=m.get("tag", ""), strat=m.get("strat", ""))
            self.real[p.ticket] = info
            self.meta.setdefault(info["sid"], dict(dir=info["d"], signal_price=None, fill=p.price_open, age=0, strat=info["strat"]))
            self.audit("ADOPT", info["sid"], leg, f"{p.price_open}", f"{p.sl}", f"ticket={p.ticket} tp={p.tp}")
        self.save_state()

    def step_signals(self) -> None:
        now = self.now()
        if self.day != now.date():
            self.day, self.n_today = now.date(), 0
        for s in self.read_signals():
            sid = s["id"]
            if s.get("end_known"):
                self.end_at[sid] = dt.datetime.strptime(f"{s['date']} {s['end_known']}", "%Y-%m-%d %H:%M")
                self.end_why[sid] = s.get("exit_reason") or "registro"
            if sid in self.done:
                continue
            if s.get("strategy") not in STRATEGY_LEG:
                self.mark(sid, f"ESTRATEGIA_DESCONHECIDA {s.get('strategy')}")
                continue
            if s.get("end_known"):
                self.mark(sid, "JA_ENCERRADA")       # o registro fechou antes de a conta ver a entrada
                continue
            entry_dt = dt.datetime.strptime(f"{s['date']} {s['known_time']}", "%Y-%m-%d %H:%M")
            age = (now - entry_dt).total_seconds()
            if age < 0:
                continue
            mod = entry_dt.hour * 60 + entry_dt.minute
            if age > MAX_AGE_S:
                self.mark(sid, f"EXPIRADO age={age:.0f}")
                self.audit("EXPIRED", sid, "-", f"{age:.0f}", "", "linha velha, nao abre")
                continue
            if not (WIN_START <= mod < WIN_END):
                self.mark(sid, "FORA_JANELA")
                continue
            if self.n_today >= MAX_SIGNALS_DAY:
                self.mark(sid, "LIMITE_DIA")
                self.audit("SKIP", sid, "-", "", "", "limite diario")
                continue
            self.n_today += 1
            self.mark(sid, "ABERTO" if self.live else "ENSAIO")
            self.open_signal(s, entry_dt, age)

    def open_signal(self, s: dict, entry_dt: dt.datetime, age: float) -> None:
        sid, strat = s["id"], s["strategy"]
        leg = STRATEGY_LEG[strat]
        c = LEGS[leg]
        buy = s["direction"] == "COMPRA"
        d = 1 if buy else -1
        tk = self.tick()
        ref = tk.ask if buy else tk.bid
        tag = TAGS[strat]
        hhmm = s["known_time"].replace(":", "")
        sl = rt(float(s["stop_price"])) if s.get("stop_price") else None
        tp = rt(float(s["tp_price"])) if s.get("tp_price") else None
        self.meta[sid] = dict(dir=d, signal_price=float(s["entry_price"]), fill=None, age=age, strat=strat)
        if sl is None or not stop_ok(d, ref, sl):
            self.audit("SKIP_STOP", sid, leg, f"{ref}", f"{sl}", "sem stop ou preço já além do stop do registro")
            return
        comment = f"{tag}|{hhmm}|{leg}"
        if not self.live:
            self.virt.append(dict(sid=sid, leg=leg, d=d, bar=entry_dt, entry=ref, sl=sl, tp=tp, open=True, strat=strat))
            self.audit("VIRTUAL_OPEN", sid, leg, f"{ref}", f"sl={sl} tp={tp}", f"{strat} registro={s['entry_price']} age={age:.0f}s")
            return
        req = dict(action=mt5.TRADE_ACTION_DEAL, symbol=self.sym, volume=1.0,
                   type=mt5.ORDER_TYPE_BUY if buy else mt5.ORDER_TYPE_SELL, price=ref,
                   sl=sl, deviation=DEVIATION, magic=c["magic"], comment=comment)
        if tp:
            req["tp"] = tp
        r = self.send(req)
        if r is None or r.retcode not in (mt5.TRADE_RETCODE_DONE, mt5.TRADE_RETCODE_PLACED):
            req.pop("sl"); req.pop("tp", None)
            r = self.send(req)               # algumas corretoras recusam stop/alvo junto da ordem a mercado
        ok = r is not None and r.retcode in (mt5.TRADE_RETCODE_DONE, mt5.TRADE_RETCODE_PLACED)
        self.audit("OPEN" if ok else "OPEN_FAIL", sid, leg, f"{ref}", f"{getattr(r, 'price', '')}",
                   f"ret={getattr(r, 'retcode', None)} {strat} registro={s['entry_price']} sl={sl} tp={tp} age={age:.0f}s")
        if not ok:
            return
        pos = self.find_position(c["magic"], comment)
        if pos:
            self.real[pos.ticket] = dict(sid=sid, leg=leg, d=d, bar=entry_dt, open=pos.price_open, tag=tag, strat=strat)
            self.meta[sid]["fill"] = pos.price_open
            if not (pos.sl and (not tp or pos.tp)):
                self.set_sltp(pos.ticket, sl, tp or 0.0, sid, leg)
            self.save_state()

    def find_position(self, magic: int, comment: str):
        for p in mt5.positions_get(symbol=self.sym) or []:
            if p.magic == magic and p.comment == comment and p.ticket not in self.real:
                return p
        return None

    def set_sltp(self, ticket: int, sl: float, tp: float, sid: str, leg: str) -> bool:
        r = mt5.order_send(dict(action=mt5.TRADE_ACTION_SLTP, symbol=self.sym, position=ticket, sl=sl, tp=tp))
        ok = r is not None and r.retcode == mt5.TRADE_RETCODE_DONE
        self.audit("SL" if ok else "SL_FAIL", sid, leg, f"{sl}", f"{tp}", f"ret={getattr(r, 'retcode', None)}")
        return ok

    def set_sl(self, ticket: int, sl: float, sid: str, leg: str, tp: float = 0.0) -> bool:
        return self.set_sltp(ticket, sl, tp, sid, leg)

    def close_pos(self, p, info: dict, why: str) -> None:
        tk = self.tick()
        buy = p.type == mt5.POSITION_TYPE_BUY
        r = self.send(dict(action=mt5.TRADE_ACTION_DEAL, symbol=self.sym, volume=p.volume, position=p.ticket,
                           type=mt5.ORDER_TYPE_SELL if buy else mt5.ORDER_TYPE_BUY, price=tk.bid if buy else tk.ask,
                           deviation=DEVIATION, magic=p.magic, comment=f"OP|{why}"[:30]))
        self.audit("CLOSE" if r is not None and r.retcode == mt5.TRADE_RETCODE_DONE else "CLOSE_FAIL", info["sid"], info["leg"],
                   f"{getattr(r, 'price', '')}", "", f"{why} ret={getattr(r, 'retcode', None)}")

    # ---------- gestão ----------
    def due(self, now: dt.datetime, sid: str):
        """Hora de fechar: quando o registro encerrou a operação, ou a rede de segurança do fim do dia."""
        end = self.end_at.get(sid)
        if end is not None and now >= end:
            return f"registro:{self.end_why.get(sid, '')}"
        if now.hour * 60 + now.minute >= EOD_MIN:
            return "17:58"
        return None

    def step_manage(self) -> None:
        now, tk = self.now(), self.tick()
        live = {p.ticket: p for p in (mt5.positions_get(symbol=self.sym) or [])}
        for t, info in list(self.real.items()):
            p = live.get(t)
            if p is None:
                self.finish_real(t, info)
                continue
            why = self.due(now, info["sid"])
            if why:
                self.close_pos(p, info, why)
        for v in self.virt:
            if not v["open"]:
                continue
            d = v["d"]
            px = tk.bid if d == 1 else tk.ask
            why = self.due(now, v["sid"])
            hit_sl = (px - v["sl"]) * d <= 0
            hit_tp = v.get("tp") is not None and (px - v["tp"]) * d >= 0
            if hit_sl or hit_tp or why:
                exit_px = v["sl"] if hit_sl else v["tp"] if hit_tp else px
                v["open"] = False
                self.record(v["sid"], v["leg"], v["entry"], exit_px, (exit_px - v["entry"]) * d,
                            "stop" if hit_sl else "alvo" if hit_tp else why)

    def finish_real(self, ticket: int, info: dict) -> None:
        deals = mt5.history_deals_get(position=ticket) or []
        ins = [x for x in deals if x.entry == mt5.DEAL_ENTRY_IN]
        outs = [x for x in deals if x.entry == mt5.DEAL_ENTRY_OUT]
        del self.real[ticket]
        self.save_state()
        if not (ins and outs):
            self.audit("CLOSED_NO_DEALS", info["sid"], info["leg"], "", "", "sem deals no historico")
            return
        ex = outs[-1]
        self.record(info["sid"], info["leg"], ins[0].price, ex.price, (ex.price - ins[0].price) * info["d"], f"reason={ex.reason}")

    def record(self, sid: str, leg: str, entry: float, exit_px: float, pts: float, why: str) -> None:
        """Uma linha por operação, gravada na hora; compara com o preço de entrada do registro (signal_price)."""
        self.audit("RESULT", sid, leg, f"{entry}", f"{exit_px}", f"pts={pts:+.1f} {why}")
        m = self.meta.get(sid, {})
        path = self._p("ops_results.csv")
        new = not os.path.exists(path)
        with open(path, "a", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            if new:
                w.writerow(["id", "estrategia", "perna", "lado", "entrada_registro", "entrada_conta", "saida", "pts", "motivo", "idade_s"])
            w.writerow([sid, m.get("strat", ""), leg, m.get("dir"), m.get("signal_price"), entry, exit_px, f"{pts:+.1f}", why,
                        f"{m.get('age', 0):.0f}"])

    def all_closed(self) -> bool:
        return not self.real and all(not v["open"] for v in self.virt)


def smoke(ex: Exec) -> int:
    """Ordem de teste de 1 contrato (magic 72199): abre, põe o stop, fecha. Só para validar a mecânica."""
    marker = os.path.join(OUTDIR, f"smoke_ok_{dt.date.today()}")
    if os.path.exists(marker):
        print("smoke já passou hoje, nada a fazer")
        return 0
    # na abertura o leilão pode atrasar uns minutos: tenta de novo por até ~6 min antes de desistir do dia
    r = None
    for attempt in range(12):
        tk = ex.tick()
        if tk is not None and tk.ask > 0:
            print("simbolo", ex.sym, "tick", tk.bid, tk.ask, "hora do servidor", ex.now(), "tentativa", attempt + 1)
            req = dict(action=mt5.TRADE_ACTION_DEAL, symbol=ex.sym, volume=1.0, type=mt5.ORDER_TYPE_BUY, price=tk.ask,
                       deviation=DEVIATION, magic=72199, comment="OP|TEST|T")
            r = ex.send(req)
            print("abertura:", r)
            if r is not None and r.retcode == mt5.TRADE_RETCODE_DONE:
                break
        else:
            print("sem preço ainda para", ex.sym, "tentativa", attempt + 1)
        time.sleep(30)
    if r is None or r.retcode != mt5.TRADE_RETCODE_DONE:
        return 1
    time.sleep(1.5)
    pos = [p for p in mt5.positions_get(symbol=ex.sym) or [] if p.magic == 72199]
    if not pos:
        print("posicao nao encontrada")
        return 1
    p = pos[0]
    print("posicao:", p.ticket, p.price_open, "sl", p.sl)
    print("stop ok:", ex.set_sl(p.ticket, rt(p.price_open - 200), "TEST", "T"))
    time.sleep(1.0)
    p = mt5.positions_get(ticket=p.ticket)[0]
    print("sl agora:", p.sl)
    ex.close_pos(p, dict(sid="TEST", leg="T"), "smoke")
    time.sleep(1.5)
    left = [q.ticket for q in mt5.positions_get(symbol=ex.sym) or [] if q.magic == 72199]
    print("posicoes restantes magic 72199:", left)
    if left:
        return 1
    open(marker, "w").write(ex.now().isoformat())
    return 0


def main() -> int:
    global SIGNALS, OUTDIR, WIN_START, WIN_END
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--live", action="store_true", help="envia ordens reais na conta demo")
    ap.add_argument("--smoke", action="store_true", help="1 ordem de teste (abre, stop, fecha) e sai")
    ap.add_argument("--symbol", default="", help="força o contrato (padrão: o WIN vigente pelo vencimento no MT5)")
    ap.add_argument("--check", action="store_true", help="só mostra conta e contrato escolhido, sem ordens")
    ap.add_argument("--until", default="18:00", help="hora do servidor para encerrar")
    ap.add_argument("--no-window", action="store_true", help="só para teste: ignora a janela de entrada")
    ap.add_argument("--signals", default=SIGNALS, help="CSV de sinais (padrão: o do feed)")
    ap.add_argument("--outdir", default=OUTDIR, help="pasta de auditoria/resultados")
    a = ap.parse_args()
    SIGNALS, OUTDIR = a.signals, a.outdir
    if a.no_window:
        WIN_START, WIN_END = 0, 24 * 60
    if not mt5.initialize(path=TERMINAL, portable=True):
        print("initialize falhou", mt5.last_error())
        return 1
    acc = mt5.account_info()
    if acc.login != 72033102 or acc.trade_mode != mt5.ACCOUNT_TRADE_MODE_DEMO:
        print("conta inesperada, abortando:", acc.login, acc.trade_mode)
        return 1
    sym = a.symbol or pick_win_symbol(mt5.symbols_get("WIN*"), dt.date.today())
    if not sym:
        print("nenhum contrato WIN vigente encontrado no MT5")
        return 1
    mt5.symbol_select(sym, True)
    if a.check:
        tk = mt5.symbol_info_tick(sym)
        print("conta", acc.login, "demo", "contrato", sym, "tick", getattr(tk, "bid", None), getattr(tk, "ask", None))
        return 0
    ex = Exec(sym, a.live)
    if a.smoke:
        return smoke(ex)
    ex.audit("INIT", "-", "-", "", "", f"live={a.live} simbolo={sym}")
    ex.adopt()
    hh, mm = (int(x) for x in a.until.split(":"))
    while True:
        try:
            ex.step_signals()
            ex.step_manage()
        except Exception as exc:  # noqa: BLE001
            ex.audit("ERRO", "-", "-", "", "", repr(exc)[:200])
            if not mt5.terminal_info():
                mt5.initialize(path=TERMINAL, portable=True)
        n = ex.now()
        wall = dt.datetime.now()      # relógio da máquina (BRT): garante o fim em feriado, sem tick novo
        if ((n.hour, n.minute) >= (hh, mm) or (wall.hour, wall.minute) >= (hh, mm + 5)) and ex.all_closed():
            ex.audit("FIM", "-", "-", "", "", "")
            return 0
        time.sleep(1.0)


if __name__ == "__main__":
    sys.exit(main())
