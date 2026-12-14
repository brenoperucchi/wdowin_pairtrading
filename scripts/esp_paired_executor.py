#!/usr/bin/env python3
"""Executor pareado da ESP_DIV_V22_WIN na conta demo 72033102 (roda no Python do Wine, dentro do container do terminal).

Lê `mw_esp_signals.csv` e, para cada sinal novo, abre 6 pernas reais de 1 contrato, todas no mesmo instante e na mesma
entrada. O CSV vem de scripts/card_signal_feed.mjs (as operações do gráfico/card, regra estável "opção 2", estratégia CARD)
ou, para os sinais da carteira, de scripts/esp_signal_bridge.py. Para o CARD a entrada vale na hora em que a barra de
confirmação fecha (coluna known_time):

    P  saída PUBLICADA: stop do card, sem alvo, sai no sinal oposto do card ou 17:25   magic 72100   (controle)
       (para sinais da carteira: stop, alvo e limite de tempo do próprio sinal)
    A  SL 200  BE 180 -> +20   magic 72101   (nossa saída atual)
    B  SL 300  BE 180 -> +20   magic 72102   (candidata)
    C  SL 200  BE 250 -> +20   magic 72103   (isola o efeito do BE)
    D  SL 350  BE 250 -> +20   magic 72104   (muda os dois)
    E  SL 280  alvo 240, sai em 24 barras   magic 72105   (a saída da carteira aplicada às entradas do card)

Todas vão a mercado na conta (comentário `<TAG>|HHMM|<perna>`). Sem --live viram todas virtuais (ensaio).
Saída: stop, BE ao tocar o gatilho (A a D), 12 barras M5 depois da entrada (E: 24; P: sinal oposto) ou 17:25.
O resultado por sinal (pontos por contrato, sem custo) vai para `esp_paired_results.csv`; cada evento para `esp_paired_audit.csv`.

Sem `--live` nada é enviado: as quatro pernas viram virtuais (ensaio). Uso, dentro do container:
    wine "C:\\Program Files\\Python312\\python.exe" C:\\mw_esp\\esp_paired_executor.py [--live] [--smoke]
"""
from __future__ import annotations

import argparse
import csv
import json
import datetime as dt
import os
import sys
import time

import MetaTrader5 as mt5

TERMINAL = r"C:\MT5-jumba-dois\terminal64.exe"
SIGNALS = r"C:\MT5-jumba-dois\MQL5\Files\mw_esp_signals.csv"
OUTDIR = r"C:\mw_esp"
TICK = 5.0
LEGS = {
    "P": dict(real=True, magic=72100, published=True),
    "A": dict(real=True, magic=72101, sl=200.0, be=180.0, lock=20.0),
    "B": dict(real=True, magic=72102, sl=300.0, be=180.0, lock=20.0),
    "C": dict(real=True, magic=72103, sl=200.0, be=250.0, lock=20.0),
    "D": dict(real=True, magic=72104, sl=350.0, be=250.0, lock=20.0),
    "E": dict(real=True, magic=72105, sl=280.0, tp=240.0, bars=24),
}
MAX_BARS = 12            # barras M5 de permanência (a contar da hora em que o sinal fica conhecido)
EOD_MIN = 17 * 60 + 25
WIN_START, WIN_END = 9 * 60 + 10, 17 * 60       # a página já filtra a janela de cada estratégia
MAX_AGE_S = 90
MAX_SIGNALS_DAY = 12
DEVIATION = 100
TAGS = {"ESP_DIV_V22_WIN": "ESP", "SYM_DIV_WIN": "SDW", "C1a_BRK_WIN": "C1A", "CARD": "CRD"}   # vai no comentário da ordem


def rt(p: float) -> float:
    return round(round(p / TICK) * TICK, 2)


class Exec:
    def __init__(self, symbol: str, live: bool):
        self.sym, self.live = symbol, live
        self.done: set[str] = set()
        self.day = None
        self.n_today = 0
        self.real: dict[int, dict] = {}      # ticket -> info
        self.virt: list[dict] = []
        self.res: dict[str, dict] = {}       # id -> {leg: (entry, exit, pts, why)}
        self.end_at: dict[str, dt.datetime] = {}   # id -> hora do sinal oposto do card (fim da janela da perna P)
        self.meta: dict[str, dict] = {}
        os.makedirs(OUTDIR, exist_ok=True)
        self._load_done()

    def save_state(self) -> None:
        """Pernas reais abertas (ticket -> dados): permite reassumir depois de um reinício do serviço."""
        st = {str(t): dict(sid=i["sid"], leg=i["leg"], d=i["d"], bar=i["bar"].isoformat(), tag=i.get("tag", ""),
                           tl=i["tl"].isoformat() if i.get("tl") else None, strat=i.get("strat", "")) for t, i in self.real.items()}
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
        t = tk.time if tk else time.time()
        return dt.datetime.fromtimestamp(t, dt.timezone.utc).replace(tzinfo=None)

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
        out = []
        for row in csv.DictReader(open(SIGNALS, encoding="utf-8")):
            if row.get("id"):
                out.append(row)
        return out

    def adopt(self) -> None:
        """Reassume posições abertas das pernas (reinício do serviço no meio do pregão): sem isto perderiam BE e saída."""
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
                parts = (p.comment or "").split("|")
                if len(parts) < 3:
                    continue
                opened = dt.datetime.fromtimestamp(p.time, dt.timezone.utc).replace(tzinfo=None)
                m = dict(sid=f"WIN_{parts[1][:2]}:{parts[1][2:]}_adotada", leg=leg, d=1 if p.type == mt5.POSITION_TYPE_BUY else -1,
                         bar=opened.replace(hour=int(parts[1][:2]), minute=int(parts[1][2:]), second=0, microsecond=0).isoformat(),
                         tag=parts[0], tl=None, strat="")
            info = dict(sid=m["sid"], leg=leg, d=m["d"], bar=dt.datetime.fromisoformat(m["bar"]), open=p.price_open, c=LEGS[leg],
                        tag=m.get("tag", ""), strat=m.get("strat", ""), tl=dt.datetime.fromisoformat(m["tl"]) if m.get("tl") else None)
            self.real[p.ticket] = info
            self.meta.setdefault(info["sid"], dict(dir=info["d"], hhmm="", signal_price=None, fill=None, age=0, strat=info["strat"]))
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
            if sid in self.done:
                continue
            # sinal do card: a entrada vale no fechamento da barra de confirmação (known_time); da carteira: abertura da barra
            entry_dt = dt.datetime.strptime(f"{s['date']} {s.get('known_time') or s['time']}", "%Y-%m-%d %H:%M")
            age = (now - entry_dt).total_seconds()
            if age < 0:
                continue
            mod = entry_dt.hour * 60 + entry_dt.minute
            if age > MAX_AGE_S:
                self.mark(sid, f"EXPIRADO age={age:.0f}")
                self.audit("EXPIRED", sid, "-", f"{age:.0f}", "", "sinal velho, nao abre")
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
        sid = s["id"]
        buy = s["direction"] == "COMPRA"
        d = 1 if buy else -1
        tk = self.tick()
        ref = tk.ask if buy else tk.bid
        hhmm = (s.get("known_time") or s["time"]).replace(":", "")
        strat = s.get("strategy") or "ESP_DIV_V22_WIN"
        tag = TAGS.get(strat, strat[:3].upper())
        sig_px = float(s["entry_price"])
        pub_sl = abs(sig_px - float(s["stop_price"])) if s.get("stop_price") else None
        pub_tp = abs(float(s["tp_price"]) - sig_px) if s.get("tp_price") else None
        tl = None
        if s.get("time_limit"):
            h, m = (int(x) for x in s["time_limit"].split(":"))
            tl = entry_dt.replace(hour=h, minute=m, second=0, microsecond=0)
        self.meta[sid] = dict(dir=d, hhmm=hhmm, signal_price=sig_px, fill=None, age=age, strat=strat)
        self.res[sid] = {}
        fill_ref = None
        for leg, c in LEGS.items():
            sl_pts = pub_sl if c.get("published") else c["sl"]
            tp_pts = pub_tp if c.get("published") else c.get("tp")
            if sl_pts is None:
                self.audit("SKIP_LEG", sid, leg, "", "", "sinal sem stop publicado")
                continue
            if self.live:
                req = dict(action=mt5.TRADE_ACTION_DEAL, symbol=self.sym, volume=1.0,
                           type=mt5.ORDER_TYPE_BUY if buy else mt5.ORDER_TYPE_SELL, price=ref,
                           sl=rt(ref - d * sl_pts), deviation=DEVIATION, magic=c["magic"], comment=f"{tag}|{hhmm}|{leg}")
                if tp_pts:
                    req["tp"] = rt(ref + d * tp_pts)
                r = self.send(req)
                if r is None or r.retcode not in (mt5.TRADE_RETCODE_DONE, mt5.TRADE_RETCODE_PLACED):
                    req.pop("sl"); req.pop("tp", None)
                    r = self.send(req)               # algumas corretoras recusam stop/alvo junto da ordem a mercado
                ok = r is not None and r.retcode in (mt5.TRADE_RETCODE_DONE, mt5.TRADE_RETCODE_PLACED)
                self.audit("OPEN" if ok else "OPEN_FAIL", sid, leg, f"{ref}", f"{getattr(r, 'price', '')}",
                           f"ret={getattr(r, 'retcode', None)} {strat} sinal={s['entry_price']} age={age:.0f}s")
                if ok:
                    pos = self.find_position(c["magic"], f"{tag}|{hhmm}|{leg}")
                    if pos:
                        self.real[pos.ticket] = dict(sid=sid, leg=leg, d=d, bar=entry_dt, open=pos.price_open, c=c, tag=tag,
                                                     strat=strat, tl=tl if c.get("published") else None)
                        fill_ref = fill_ref or pos.price_open
                        if leg == "P":
                            self.meta[sid]["fill"] = pos.price_open
                        self.set_sltp(pos.ticket, rt(pos.price_open - d * sl_pts), rt(pos.price_open + d * tp_pts) if tp_pts else 0.0, sid, leg)
                        self.save_state()
            else:
                self.virt.append(dict(sid=sid, leg=leg, d=d, bar=entry_dt, entry=ref, sl=ref - d * sl_pts,
                                      tp=(ref + d * tp_pts) if tp_pts else None, tl=tl if c.get("published") else None,
                                      c=c, be_done=False, open=True, sid_strat=strat))
                self.audit("VIRTUAL_OPEN", sid, leg, f"{ref}", "", f"{strat} sinal={s['entry_price']} age={age:.0f}s")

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
                           deviation=DEVIATION, magic=p.magic, comment=f"ESP|{why}"[:30]))
        self.audit("CLOSE" if r is not None and r.retcode == mt5.TRADE_RETCODE_DONE else "CLOSE_FAIL", info["sid"], info["leg"],
                   f"{getattr(r, 'price', '')}", "", f"{why} ret={getattr(r, 'retcode', None)}")

    # ---------- gestão ----------
    def due(self, bar: dt.datetime, now: dt.datetime, tl=None, c=None, sid="", strat=""):
        c = c or {}
        if now.hour * 60 + now.minute >= EOD_MIN:
            return "17:25"
        if c.get("published") and strat == "CARD":
            end = self.end_at.get(sid)             # perna P do card: fica até o sinal oposto do card
            return "sinal oposto" if end is not None and now >= end else None
        if tl is not None:
            return "limite publicado" if now >= tl else None
        bars = c.get("bars", MAX_BARS)
        if now >= bar + dt.timedelta(minutes=5 * bars):
            return f"{bars} barras"
        return None

    def step_manage(self) -> None:
        now, tk = self.now(), self.tick()
        # pernas reais
        live = {p.ticket: p for p in (mt5.positions_get(symbol=self.sym) or [])}
        for t, info in list(self.real.items()):
            p = live.get(t)
            if p is None:
                self.finish_real(t, info)
                continue
            d, c = info["d"], info["c"]
            why = self.due(info["bar"], now, info.get("tl"), c, info["sid"], info.get("strat", ""))
            if why:
                self.close_pos(p, info, why)
                continue
            if "be" not in c:
                continue                      # perna publicada: stop e alvo ficam na corretora
            px = tk.bid if d == 1 else tk.ask
            be_done = p.sl and (p.sl - (p.price_open + d * c["lock"])) * d >= -1e-6
            if not be_done and (px - p.price_open) * d >= c["be"]:
                if self.set_sl(t, rt(p.price_open + d * c["lock"]), info["sid"], info["leg"]):
                    self.audit("BE", info["sid"], info["leg"], f"{px}", "", "stop para entrada+trava")
        # pernas virtuais
        for v in self.virt:
            if not v["open"]:
                continue
            d, c = v["d"], v["c"]
            px = tk.bid if d == 1 else tk.ask
            why = self.due(v["bar"], now, v.get("tl"), c, v["sid"], v.get("sid_strat", ""))
            hit = (px - v["sl"]) * d <= 0 or (v.get("tp") is not None and (px - v["tp"]) * d >= 0)
            if hit or why:
                exit_px = (v["sl"] - d * TICK) if hit else px
                v["open"] = False
                pts = (exit_px - v["entry"]) * d
                self.record(v["sid"], v["leg"], v["entry"], exit_px, pts, "STOP/BE" if hit else why)
                continue
            if "be" in c and not v["be_done"] and (px - v["entry"]) * d >= c["be"]:
                v["sl"], v["be_done"] = v["entry"] + d * c["lock"], True
                self.audit("VIRTUAL_BE", v["sid"], v["leg"], f"{px}", "", "")

    def finish_real(self, ticket: int, info: dict) -> None:
        deals = mt5.history_deals_get(position=ticket) or []
        ins = [x for x in deals if x.entry == mt5.DEAL_ENTRY_IN]
        outs = [x for x in deals if x.entry == mt5.DEAL_ENTRY_OUT]
        del self.real[ticket]
        self.save_state()
        if not (ins and outs):
            self.audit("CLOSED_NO_DEALS", info["sid"], info["leg"], "", "", "sem deals no historico")
            return
        d = info["d"]
        ex = outs[-1]
        self.record(info["sid"], info["leg"], ins[0].price, ex.price, (ex.price - ins[0].price) * d, f"reason={ex.reason}")

    def record(self, sid: str, leg: str, entry: float, exit_px: float, pts: float, why: str) -> None:
        self.audit("RESULT", sid, leg, f"{entry}", f"{exit_px}", f"pts={pts:+.1f} {why}")
        m = self.meta.get(sid, {})
        # uma linha por perna, gravada na hora (sobrevive a reinício do serviço)
        newl = not os.path.exists(self._p("esp_paired_legs.csv"))
        with open(self._p("esp_paired_legs.csv"), "a", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            if newl:
                w.writerow(["id", "estrategia", "perna", "lado", "preco_sinal", "entrada", "saida", "pts", "motivo"])
            w.writerow([sid, m.get("strat", ""), leg, m.get("dir"), m.get("signal_price"), entry, exit_px, f"{pts:+.1f}", why])
        self.res.setdefault(sid, {})[leg] = (entry, exit_px, pts, why)
        r = self.res[sid]
        if all(k in r for k in LEGS):
            new = not os.path.exists(self._p("esp_paired_results.csv"))
            with open(self._p("esp_paired_results.csv"), "a", encoding="utf-8", newline="") as fh:
                w = csv.writer(fh)
                if new:
                    w.writerow(["id", "estrategia", "lado", "preco_sinal", "preco_fill_P", "idade_s"] + [f"{k}_pts" for k in LEGS] + [f"{k}_motivo" for k in LEGS])
                w.writerow([sid, m.get("strat", ""), m.get("dir"), m.get("signal_price"), m.get("fill"), f"{m.get('age', 0):.0f}"]
                           + [f"{r[k][2]:+.1f}" for k in LEGS] + [r[k][3] for k in LEGS])

    def all_closed(self) -> bool:
        return not self.real and all(not v["open"] for v in self.virt)


def smoke(ex: Exec) -> int:
    """Ordem de teste de 1 contrato (magic 72199): abre, põe o stop, fecha. Só para validar a mecânica."""
    marker = os.path.join(OUTDIR, f"smoke_ok_{dt.date.today()}")
    if os.path.exists(marker):
        print("smoke já passou hoje, nada a fazer")
        return 0
    tk = ex.tick()
    print("tick", tk.bid, tk.ask, "hora do servidor", ex.now())
    req = dict(action=mt5.TRADE_ACTION_DEAL, symbol=ex.sym, volume=1.0, type=mt5.ORDER_TYPE_BUY, price=tk.ask,
               deviation=DEVIATION, magic=72199, comment="ESP|TEST|T")
    r = ex.send(req)
    print("abertura:", r)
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
    ap.add_argument("--live", action="store_true", help="envia ordens reais (A a D) na conta")
    ap.add_argument("--smoke", action="store_true", help="1 ordem de teste (abre, stop, fecha) e sai")
    ap.add_argument("--symbol", default="WINZ26")
    ap.add_argument("--until", default="17:30", help="hora do servidor para encerrar")
    ap.add_argument("--no-window", action="store_true", help="só para teste: ignora a janela 10:00-16:00")
    ap.add_argument("--signals", default=SIGNALS, help="CSV de sinais (padrão: o da ponte)")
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
    mt5.symbol_select(a.symbol, True)
    ex = Exec(a.symbol, a.live)
    if a.smoke:
        return smoke(ex)
    ex.audit("INIT", "-", "-", "", "", f"live={a.live} simbolo={a.symbol}")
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
