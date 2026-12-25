# -*- coding: utf-8 -*-
"""
core/b3_options_journal.py
==========================
Diário persistente Zero-Repintura para o Radar de Opções B3.

Garante:
1. Snapshot imutável de entrada (preço de execução na pedra, bid/ask, lotes do book,
   spread e timestamp) gravado em `data/b3_options_radar_journal.json` — nunca repintado.
2. Registro automático deduplicado (`AUTO_RADAR`) apenas quando uma oportunidade
   validada está `ACTIVE` ao vivo com book executável nas 2 pontas (`book_executable=True`).
3. Marcação a mercado (MTM) pelo lado real de liquidação no book (`BUY` zera no `bid`,
   `SELL` zera no `ask`), separada da referência `Mid`, eliminando lucro fantasma no t=0.
4. Registro manual (`REAL` / `PAPER`) e encerramento com P&L realizado auditável.
"""

from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import datetime
from typing import Optional

from core.b3_options_strategy_radar import (
    BRT,
    DATA_DIR,
    DEFAULT_LOT,
    is_b3_live_hours,
)

JOURNAL_PATH = os.path.join(DATA_DIR, "b3_options_radar_journal.json")
AUTO_RADAR_MAX_OPEN_POSITIONS = 6
AUTO_RADAR_MAX_OPEN_PER_SYMBOL = 2


def is_auto_radar_enabled() -> bool:
    """Retorna True quando novas entradas automáticas (AUTO_RADAR, Cap-6) estão habilitadas (padrão: false, desligado em 23/12/2026)."""
    return os.getenv("AUTO_RADAR_ENABLED", "false").strip().lower() in ("1", "true", "yes", "on")


def _safe_round(val: Optional[float], ndigits: int = 2) -> Optional[float]:
    if val is None:
        return None
    try:
        return round(float(val), ndigits)
    except (TypeError, ValueError):
        return None


def _freeze_leg(leg: dict) -> dict:
    action = str(leg.get("action") or "BUY").upper()
    bid = float(leg.get("bid") or 0.0)
    ask = float(leg.get("ask") or 0.0)
    price = float(leg.get("price") or 0.0)
    if price <= 0.0:
        price = ask if action == "BUY" else bid
    return {
        "action": action,
        "type": str(leg.get("type") or "CE").upper(),
        "strike": round(float(leg.get("strike") or 0.0), 2),
        "ticker": str(leg.get("ticker") or "").upper(),
        "entry_exec_px": round(price, 2),
        "entry_bid": round(bid, 2),
        "entry_ask": round(ask, 2),
        "entry_mid": round(float(leg.get("mid") or price or 0.0), 2),
        "entry_bid_qty": int(leg.get("bid_qty") or 0),
        "entry_ask_qty": int(leg.get("ask_qty") or 0),
        "entry_spread_pct": _safe_round(leg.get("spread_pct"), 1),
        "entry_quote_status": str(leg.get("quote_status") or "UNKNOWN"),
        "entry_tick_time": leg.get("tick_time"),
    }


def compute_position_mtm(
    pos: dict,
    quotes_map: dict[str, dict],
    now_brt: Optional[datetime] = None,
    max_spread_pct: float = 15.0,
) -> dict:
    """
    Calcula MTM conservador no book de liquidação:
      - Perna BUY zera vendendo no `bid` (exige `quote_status == LIVE_BOOK` e `bid > 0`)
      - Perna SELL zera comprando no `ask` (exige `quote_status == LIVE_BOOK` e `ask > 0`)
    Retorna dicionário puro com P&L de liquidação (`pnl_liq_brl`), P&L ref. Mid (`pnl_mid_brl`),
    status de book (`mtm_book_status`) e snapshot por perna (`mtm_legs`).
    """
    dt_now = now_brt or datetime.now(BRT)
    today_iso = dt_now.date().isoformat()
    unit = str(pos.get("unit") or "DEBIT").upper()
    lot = int(pos.get("lot") or DEFAULT_LOT)
    entry_exec = float(pos.get("entry_net_exec") or 0.0)

    legs = pos.get("legs") or []
    mtm_legs: list[dict] = []
    all_live_book = len(legs) > 0
    all_mid_ok = len(legs) > 0
    valid_spreads: list[float] = []
    missing_book_tickers: list[str] = []

    for leg in legs:
        tk = str(leg.get("ticker") or "").upper()
        action = str(leg.get("action") or "BUY").upper()
        q = quotes_map.get(tk) or {}
        q_status = str(q.get("quote_status") or "NONE")
        bid = float(q.get("bid") or 0.0)
        ask = float(q.get("ask") or 0.0)
        last = float(q.get("last") or 0.0)
        mid = float(q.get("mid") or 0.0)
        if mid <= 0.0:
            if bid > 0.0 and ask >= bid:
                mid = round((bid + ask) / 2.0, 2)
            elif last > 0.0:
                mid = last

        sp = q.get("spread_pct")
        if sp is None and bid > 0.0 and ask >= bid and mid > 0.0:
            sp = round(((ask - bid) / mid) * 100.0, 1)
        if sp is not None:
            valid_spreads.append(float(sp))

        if action == "BUY":
            liq_px = bid if (q_status == "LIVE_BOOK" and bid > 0.0) else None
        else:
            liq_px = ask if (q_status == "LIVE_BOOK" and ask > 0.0) else None

        if liq_px is None:
            all_live_book = False
            missing_book_tickers.append(tk or "?")
        if mid <= 0.0:
            all_mid_ok = False

        mtm_legs.append(
            {
                "ticker": tk,
                "action": action,
                "type": str(leg.get("type") or "CE").upper(),
                "strike": round(float(leg.get("strike") or 0.0), 2),
                "bid": round(bid, 2),
                "ask": round(ask, 2),
                "last": round(last, 2),
                "mid": round(mid, 2) if mid > 0.0 else 0.0,
                "bid_qty": int(q.get("bid_qty") or 0),
                "ask_qty": int(q.get("ask_qty") or 0),
                "spread_pct": _safe_round(sp, 1),
                "quote_status": q_status,
                "tick_time": q.get("tick_time"),
                "liq_px": round(liq_px, 2) if liq_px is not None else None,
            }
        )

    mtm_liq_unit: Optional[float] = None
    pnl_liq_brl: Optional[float] = None
    pnl_liq_pct: Optional[float] = None
    mtm_mid_unit: Optional[float] = None
    pnl_mid_brl: Optional[float] = None

    denom = max(abs(entry_exec) * lot, 0.01)

    if all_live_book:
        if unit == "CREDIT":
            mtm_liq_unit = round(
                sum((l["liq_px"] if l["action"] == "SELL" else -l["liq_px"]) for l in mtm_legs),
                4,
            )
            pnl_liq_brl = round((entry_exec - mtm_liq_unit) * lot, 2)
        else:
            mtm_liq_unit = round(
                sum((l["liq_px"] if l["action"] == "BUY" else -l["liq_px"]) for l in mtm_legs),
                4,
            )
            pnl_liq_brl = round((mtm_liq_unit - entry_exec) * lot, 2)
        pnl_liq_pct = round((pnl_liq_brl / denom) * 100.0, 2)

    if all_mid_ok:
        if unit == "CREDIT":
            mtm_mid_unit = round(
                sum((l["mid"] if l["action"] == "SELL" else -l["mid"]) for l in mtm_legs),
                4,
            )
            pnl_mid_brl = round((entry_exec - mtm_mid_unit) * lot, 2)
        else:
            mtm_mid_unit = round(
                sum((l["mid"] if l["action"] == "BUY" else -l["mid"]) for l in mtm_legs),
                4,
            )
            pnl_mid_brl = round((mtm_mid_unit - entry_exec) * lot, 2)

    max_sp = max(valid_spreads) if valid_spreads else None
    if all_live_book:
        if max_sp is not None and max_sp > max_spread_pct:
            mtm_book_status = "SPREAD_LARGO"
            mtm_book_reason = f"Book ativo com spread largo ({max_sp:.1f}% > {max_spread_pct:.0f}%)"
        else:
            mtm_book_status = "BOOK_OK"
            mtm_book_reason = f"Book 2 pontas ativo (spread máx {(max_sp or 0.0):.1f}%)"
    else:
        if not is_b3_live_hours(dt_now) and all_mid_ok:
            mtm_book_status = "EOD_REF"
            mtm_book_reason = "Fora do pregão — exibindo referência EOD/Mid"
        else:
            mtm_book_status = "SEM_BOOK"
            mtm_book_reason = f"Sem book 2 pontas vivo em {', '.join(missing_book_tickers[:3])}"

    # Alertas de saída baseados em liquidação real (ou prazo)
    tp_target = pos.get("tp_target_debit")
    sl_target = pos.get("sl_target_debit")
    deadline = pos.get("exit_deadline_date")
    exit_alert = "OPEN"

    if all_live_book and mtm_liq_unit is not None and unit != "CREDIT":
        if tp_target is not None and mtm_liq_unit >= float(tp_target):
            exit_alert = "TP_HIT"
        elif sl_target is not None and mtm_liq_unit <= float(sl_target):
            exit_alert = "SL_HIT"
    if exit_alert == "OPEN" and deadline and today_iso >= str(deadline):
        exit_alert = "DEADLINE"

    return {
        "last_mtm_at": dt_now.strftime("%d/%m/%Y %H:%M:%S BRT"),
        "mtm_book_status": mtm_book_status,
        "mtm_book_reason": mtm_book_reason,
        "mtm_liq_unit": _safe_round(mtm_liq_unit, 2),
        "mtm_mid_unit": _safe_round(mtm_mid_unit, 2),
        "pnl_liq_brl": pnl_liq_brl,
        "pnl_liq_pct": pnl_liq_pct,
        "pnl_mid_brl": pnl_mid_brl,
        "mtm_legs": mtm_legs,
        "exit_alert": exit_alert,
    }


class B3OptionsJournal:
    def __init__(self, journal_path: str = JOURNAL_PATH):
        self._path = journal_path
        self._lock = threading.RLock()

    def _load_unlocked(self) -> dict:
        if not os.path.exists(self._path):
            return {"version": 1, "entries": []}
        try:
            with open(self._path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get("entries"), list):
                return data
        except Exception:
            pass
        return {"version": 1, "entries": []}

    def _save_unlocked(self, data: dict) -> None:
        os.makedirs(os.path.dirname(self._path), exist_ok=True)
        tmp = f"{self._path}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self._path)

    @staticmethod
    def _build_dedup_key(entry_date_brt: str, symbol: str, key_id: str, expiry: str) -> str:
        return f"{entry_date_brt}|{symbol.upper()}|{key_id.upper()}|{expiry}"

    def sync_auto_recommendations(
        self,
        screener_result: dict,
        now_brt: Optional[datetime] = None,
        max_open_positions: int = AUTO_RADAR_MAX_OPEN_POSITIONS,
        max_open_per_symbol: int = AUTO_RADAR_MAX_OPEN_PER_SYMBOL,
        auto_enabled: Optional[bool] = None,
    ) -> dict:
        """
        Grava automaticamente oportunidades `ACTIVE` que tenham book executável (`book_executable=True`
        e `data_source == 'MT5_LIVE'`). Nunca sobrescreve entradas já existentes (Zero Repintura),
        evita duplicar mesma estrutura `(symbol, setup_id, expiry)` já `OPEN` entre pregões
        e respeita o teto operacional Cap-6 (máx. 6 abertas / 2 por ativo).
        """
        enabled = is_auto_radar_enabled() if auto_enabled is None else bool(auto_enabled)
        if not enabled:
            return {
                "added": 0,
                "added_ids": [],
                "skipped_no_book": 0,
                "skipped_already_open": 0,
                "skipped_cap_limit": 0,
                "paused": True,
                "reason": "AUTO_RADAR_ENABLED=false",
            }

        dt_now = now_brt or datetime.now(BRT)
        today_iso = dt_now.date().isoformat()
        created_ts = dt_now.strftime("%d/%m/%Y %H:%M:%S BRT")
        opps = (screener_result or {}).get("validated_opportunities") or []

        added_ids: list[str] = []
        skipped = 0
        skipped_already_open = 0
        skipped_cap_limit = 0

        with self._lock:
            data = self._load_unlocked()
            entries = data["entries"]
            existing_keys = {e.get("dedup_key") for e in entries if e.get("mode") == "AUTO_RADAR"}
            # O-10: teto Cap-6 / 2 por ativo conta AUTO_RADAR + PAPER e deduplica por (ativo, setup) entre vencimentos
            open_tracked = [e for e in entries if e.get("mode") in ("AUTO_RADAR", "PAPER") and e.get("status") == "OPEN"]
            open_struct_keys = {
                (
                    str(e.get("symbol") or "").upper(),
                    str(e.get("setup_id") or "").upper(),
                )
                for e in open_tracked
            }
            open_auto_total = len(open_tracked)
            open_auto_by_sym: dict[str, int] = {}
            for e in open_tracked:
                esym = str(e.get("symbol") or "").upper()
                if esym:
                    open_auto_by_sym[esym] = open_auto_by_sym.get(esym, 0) + 1

            for opp in opps:
                if str(opp.get("status")) != "ACTIVE":
                    continue
                if str(opp.get("data_source")) != "MT5_LIVE" or not bool(opp.get("book_executable")):
                    skipped += 1
                    continue
                legs = opp.get("legs") or []
                if not legs:
                    continue

                sym = str(opp.get("symbol") or "").upper()
                setup_id = str(opp.get("id") or "")
                expiry = str(opp.get("expiry") or "")
                dedup_key = self._build_dedup_key(today_iso, sym, setup_id, expiry)
                if dedup_key in existing_keys:
                    continue
                struct_key = (sym, setup_id.upper())
                if struct_key in open_struct_keys:
                    skipped_already_open += 1
                    continue
                if open_auto_total >= max_open_positions or open_auto_by_sym.get(sym, 0) >= max_open_per_symbol:
                    skipped_cap_limit += 1
                    continue

                frozen_legs = [_freeze_leg(l) for l in legs]
                entry_exec = round(float(opp.get("debit") or 0.0), 2)
                if entry_exec <= 0.0:
                    continue
                entry_mid = round(float(opp.get("net_mid") or entry_exec), 2)
                spread_cost = round(float(opp.get("spread_cost_unit") or 0.0), 4)
                pos_id = f"auto_{today_iso.replace('-', '')}_{sym}_{setup_id}_{expiry.replace('-', '')}"

                rec = {
                    "id": pos_id,
                    "mode": "AUTO_RADAR",
                    "status": "OPEN",
                    "dedup_key": dedup_key,
                    "created_at_brt": created_ts,
                    "entry_date_brt": today_iso,
                    "symbol": sym,
                    "expiry": expiry,
                    "bdays_entry": int(opp.get("bdays") or 0),
                    "setup_id": setup_id,
                    "strategy_id": setup_id,
                    "name": str(opp.get("name") or opp.get("short_label") or setup_id),
                    "unit": "DEBIT",
                    "lot": DEFAULT_LOT,
                    "spot_entry": _safe_round(opp.get("spot"), 2),
                    "iv_entry": _safe_round(opp.get("atm_iv"), 2),
                    "vrp_entry": _safe_round(opp.get("vrp"), 2),
                    "iv_rank_entry": _safe_round(opp.get("iv_rank60"), 1),
                    "data_source_entry": str(opp.get("data_source")),
                    "book_status_entry": str(opp.get("book_status") or "BOOK_OK"),
                    "entry_net_exec": entry_exec,
                    "entry_net_mid": entry_mid,
                    "entry_spread_cost_unit": spread_cost,
                    "entry_price_overridden": False,
                    "tp_target_debit": _safe_round(opp.get("tp_target_debit"), 2),
                    "sl_target_debit": _safe_round(opp.get("sl_target_debit"), 2),
                    "exit_deadline_date": opp.get("exit_deadline_date"),
                    "exit_rule": str(opp.get("exit_rule") or ""),
                    "notes": "Registro automático zero-repintura (Book 2 pontas validado)",
                    "legs": frozen_legs,
                    "last_mtm_at": created_ts,
                    "mtm_book_status": str(opp.get("book_status") or "BOOK_OK"),
                    "mtm_book_reason": str(opp.get("book_reason") or "Entrada recém-registrada"),
                    "mtm_liq_unit": None,
                    "mtm_mid_unit": entry_mid,
                    "pnl_liq_brl": round(-spread_cost * DEFAULT_LOT, 2) if spread_cost > 0 else 0.0,
                    "pnl_liq_pct": round((-spread_cost / max(entry_exec, 0.01)) * 100.0, 2) if spread_cost > 0 else 0.0,
                    "pnl_mid_brl": 0.0,
                    "mfe_liq_brl": None,
                    "mae_liq_brl": None,
                    "mtm_legs": [],
                    "exit_alert": "OPEN",
                    "closed_at_brt": None,
                    "exit_unit": None,
                    "realized_pnl_brl": None,
                    "realized_pnl_pct": None,
                    "exit_reason": None,
                    "exit_book_snapshot": None,
                }
                entries.insert(0, rec)
                existing_keys.add(dedup_key)
                open_struct_keys.add(struct_key)
                open_auto_total += 1
                open_auto_by_sym[sym] = open_auto_by_sym.get(sym, 0) + 1
                added_ids.append(pos_id)

            if added_ids:
                self._save_unlocked(data)

        return {
            "added": len(added_ids),
            "added_ids": added_ids,
            "skipped_no_book": skipped,
            "skipped_already_open": skipped_already_open,
            "skipped_cap_limit": skipped_cap_limit,
        }

    def register_position(self, payload: dict, now_brt: Optional[datetime] = None) -> dict:
        """Registra manualmente uma operação PAPER (simulada) com snapshot congelado de entrada."""
        dt_now = now_brt or datetime.now(BRT)
        today_iso = dt_now.date().isoformat()
        created_ts = dt_now.strftime("%d/%m/%Y %H:%M:%S BRT")

        # O Radar de Opções opera exclusivamente em PAPER (simulado) + AUTO_RADAR (automático).
        mode = "PAPER"

        symbol = str(payload.get("symbol") or "").strip().upper()
        expiry = str(payload.get("expiry") or "").strip()
        if not symbol or not expiry:
            raise ValueError("Campos obrigatórios ausentes: symbol e expiry")

        legs = [_freeze_leg(l) for l in (payload.get("legs") or [])]
        if not legs:
            raise ValueError("É necessário informar ao menos uma perna para registrar")

        unit = str(payload.get("unit") or "DEBIT").upper()
        if unit not in ("DEBIT", "CREDIT"):
            unit = "DEBIT"
        lot = max(1, int(payload.get("lot") or DEFAULT_LOT))

        calc_net_exec = float(payload.get("entry_net_exec") or payload.get("netEntry") or 0.0)
        override_px = payload.get("entry_net_exec_override")
        overridden = False
        if override_px is not None and str(override_px).strip() != "":
            val_ov = float(override_px)
            if val_ov > 0:
                calc_net_exec = val_ov
                overridden = True
        if calc_net_exec <= 0.0:
            raise ValueError("Preço líquido de entrada deve ser maior que zero")

        entry_mid = float(payload.get("entry_net_mid") or payload.get("net_mid") or calc_net_exec)
        spread_cost = float(payload.get("entry_spread_cost_unit") or payload.get("spread_cost_unit") or 0.0)
        setup_id = payload.get("setup_id") or payload.get("setupId")
        strategy_id = str(payload.get("strategy_id") or setup_id or payload.get("key") or "custom")
        name = str(payload.get("name") or strategy_id)

        pos_id = f"usr_{dt_now.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        rec = {
            "id": pos_id,
            "mode": mode,
            "status": "OPEN",
            "dedup_key": f"{today_iso}|{symbol}|{strategy_id}|{expiry}|{pos_id}",
            "created_at_brt": created_ts,
            "entry_date_brt": today_iso,
            "symbol": symbol,
            "expiry": expiry,
            "bdays_entry": int(payload.get("bdays") or 0),
            "setup_id": setup_id,
            "strategy_id": strategy_id,
            "name": name,
            "unit": unit,
            "lot": lot,
            "spot_entry": _safe_round(payload.get("spot_entry") or payload.get("spotEntry"), 2),
            "iv_entry": _safe_round(payload.get("iv_entry"), 2),
            "vrp_entry": _safe_round(payload.get("vrp_entry"), 2),
            "iv_rank_entry": _safe_round(payload.get("iv_rank_entry"), 1),
            "data_source_entry": str(payload.get("data_source_entry") or payload.get("dataSource") or "MANUAL"),
            "book_status_entry": str(payload.get("book_status_entry") or payload.get("bookStatus") or "MANUAL"),
            "entry_net_exec": round(calc_net_exec, 2),
            "entry_net_mid": round(entry_mid, 2),
            "entry_spread_cost_unit": round(spread_cost, 4),
            "entry_price_overridden": overridden,
            "tp_target_debit": _safe_round(payload.get("tp_target_debit") or payload.get("tpTargetDebit"), 2),
            "sl_target_debit": _safe_round(payload.get("sl_target_debit") or payload.get("slTargetDebit"), 2),
            "exit_deadline_date": payload.get("exit_deadline_date") or payload.get("exitDeadlineDate"),
            "exit_rule": str(payload.get("exit_rule") or payload.get("exitRule") or ""),
            "notes": str(payload.get("notes") or ""),
            "legs": legs,
            "last_mtm_at": created_ts,
            "mtm_book_status": str(payload.get("book_status_entry") or payload.get("bookStatus") or "MANUAL"),
            "mtm_book_reason": "Aguardando próxima atualização MTM",
            "mtm_liq_unit": None,
            "mtm_mid_unit": round(entry_mid, 2),
            "pnl_liq_brl": None,
            "pnl_liq_pct": None,
            "pnl_mid_brl": None,
            "mfe_liq_brl": None,
            "mae_liq_brl": None,
            "mtm_legs": [],
            "exit_alert": "OPEN",
            "closed_at_brt": None,
            "exit_unit": None,
            "realized_pnl_brl": None,
            "realized_pnl_pct": None,
            "exit_reason": None,
            "exit_book_snapshot": None,
        }

        with self._lock:
            data = self._load_unlocked()
            data["entries"].insert(0, rec)
            self._save_unlocked(data)
        return rec

    def _apply_close_unlocked(
        self,
        pos: dict,
        exit_unit: float,
        reason: str,
        dt_now: datetime,
        book_snapshot: Optional[list[dict]] = None,
    ) -> dict:
        unit = str(pos.get("unit") or "DEBIT").upper()
        lot = int(pos.get("lot") or DEFAULT_LOT)
        entry_exec = float(pos.get("entry_net_exec") or 0.0)
        ex_val = float(exit_unit)

        if unit == "CREDIT":
            realized = round((entry_exec - ex_val) * lot, 2)
        else:
            realized = round((ex_val - entry_exec) * lot, 2)
        denom = max(abs(entry_exec) * lot, 0.01)
        realized_pct = round((realized / denom) * 100.0, 2)

        pos["status"] = "CLOSED"
        pos["closed_at_brt"] = dt_now.strftime("%d/%m/%Y %H:%M:%S BRT")
        pos["exit_unit"] = round(ex_val, 2)
        pos["realized_pnl_brl"] = realized
        pos["realized_pnl_pct"] = realized_pct
        pos["exit_reason"] = str(reason or "Manual")
        if book_snapshot is not None:
            pos["exit_book_snapshot"] = book_snapshot
        return pos

    def close_position(
        self,
        pos_id: str,
        exit_unit: float,
        reason: str = "Manual",
        now_brt: Optional[datetime] = None,
    ) -> dict:
        dt_now = now_brt or datetime.now(BRT)
        with self._lock:
            data = self._load_unlocked()
            target = next((e for e in data["entries"] if e.get("id") == pos_id), None)
            if target is None:
                raise KeyError(f"Operação não encontrada: {pos_id}")
            if target.get("status") == "CLOSED":
                return target
            self._apply_close_unlocked(
                target,
                exit_unit=float(exit_unit),
                reason=reason,
                dt_now=dt_now,
                book_snapshot=target.get("mtm_legs") or None,
            )
            self._save_unlocked(data)
            return target

    def delete_position(self, pos_id: str) -> dict:
        with self._lock:
            data = self._load_unlocked()
            idx = next((i for i, e in enumerate(data["entries"]) if e.get("id") == pos_id), None)
            if idx is None:
                raise KeyError(f"Operação não encontrada: {pos_id}")
            if data["entries"][idx].get("mode") == "AUTO_RADAR":
                raise PermissionError("Registros AUTO_RADAR são trilha auditável e não podem ser removidos manualmente.")
            removed = data["entries"].pop(idx)
            self._save_unlocked(data)
            return {"ok": True, "deleted_id": removed.get("id")}

    def refresh_open_positions(self, radar, mt5_lock=None, now_brt: Optional[datetime] = None) -> dict:
        """Atualiza MTM de todas as posições abertas com book real e encerra AUTO_RADAR em TP/SL/Prazo."""
        dt_now = now_brt or datetime.now(BRT)
        with self._lock:
            data = self._load_unlocked()
            open_list = [e for e in data["entries"] if e.get("status") == "OPEN"]
            if not open_list:
                return self._build_state_unlocked(data, dt_now)

            tickers: list[str] = []
            seen: set[str] = set()
            for pos in open_list:
                for leg in pos.get("legs") or []:
                    tk = str(leg.get("ticker") or "").upper()
                    if tk and tk not in seen:
                        seen.add(tk)
                        tickers.append(tk)

        quotes_map: dict[str, dict] = {}
        if tickers and radar is not None:
            try:
                q_res = radar.fetch_ticker_quotes(tickers, mt5_lock=mt5_lock, include_book=True)
                quotes_map = (q_res or {}).get("quotes") or {}
            except Exception:
                quotes_map = {}

        if not quotes_map:
            with self._lock:
                return self._build_state_unlocked(self._load_unlocked(), dt_now)

        today_iso = dt_now.date().isoformat()
        hm = dt_now.hour * 60 + dt_now.minute

        with self._lock:
            data = self._load_unlocked()
            changed = False
            for pos in data["entries"]:
                if pos.get("status") != "OPEN":
                    continue
                mtm = compute_position_mtm(pos, quotes_map, now_brt=dt_now)
                pos["last_mtm_at"] = mtm["last_mtm_at"]
                pos["mtm_book_status"] = mtm["mtm_book_status"]
                pos["mtm_book_reason"] = mtm["mtm_book_reason"]
                pos["mtm_liq_unit"] = mtm["mtm_liq_unit"]
                pos["mtm_mid_unit"] = mtm["mtm_mid_unit"]
                pos["pnl_liq_brl"] = mtm["pnl_liq_brl"]
                pos["pnl_liq_pct"] = mtm["pnl_liq_pct"]
                pos["pnl_mid_brl"] = mtm["pnl_mid_brl"]
                pos["mtm_legs"] = mtm["mtm_legs"]
                pos["exit_alert"] = mtm["exit_alert"]

                pnl_liq = mtm["pnl_liq_brl"]
                if pnl_liq is not None:
                    cur_mfe = pos.get("mfe_liq_brl")
                    cur_mae = pos.get("mae_liq_brl")
                    pos["mfe_liq_brl"] = round(max(pnl_liq, float(cur_mfe)), 2) if cur_mfe is not None else round(pnl_liq, 2)
                    pos["mae_liq_brl"] = round(min(pnl_liq, float(cur_mae)), 2) if cur_mae is not None else round(pnl_liq, 2)
                changed = True

                # Encerramento automático apenas para AUTO_RADAR com book executável (TP/SL) ou prazo D-1 EOD
                if pos.get("mode") == "AUTO_RADAR":
                    if mtm["mtm_book_status"] == "BOOK_OK" and mtm["mtm_liq_unit"] is not None:
                        if mtm["exit_alert"] == "TP_HIT":
                            self._apply_close_unlocked(
                                pos, mtm["mtm_liq_unit"], "TP 50% (Auto Book)", dt_now, mtm["mtm_legs"]
                            )
                        elif mtm["exit_alert"] == "SL_HIT":
                            self._apply_close_unlocked(
                                pos, mtm["mtm_liq_unit"], "SL -50% (Auto Book)", dt_now, mtm["mtm_legs"]
                            )
                    deadline = pos.get("exit_deadline_date")
                    if (
                        pos.get("status") == "OPEN"
                        and deadline
                        and (today_iso > str(deadline) or (today_iso == str(deadline) and hm >= 16 * 60 + 40))
                    ):
                        # O-9: saída por prazo exige book executável real; nunca fecha pelo último negócio/mid velho
                        if (
                            mtm["mtm_book_status"] == "BOOK_OK"
                            and mtm["mtm_liq_unit"] is not None
                            and float(mtm["mtm_liq_unit"]) > 0
                        ):
                            pos.pop("exit_pending_reason", None)
                            self._apply_close_unlocked(
                                pos, float(mtm["mtm_liq_unit"]), "Prazo D-1 / Venc. (Auto Book)", dt_now, mtm["mtm_legs"]
                            )
                        else:
                            pos["exit_alert"] = "PENDENTE_BOOK"
                            pos["exit_pending_reason"] = (
                                f"Prazo ({deadline}) atingido sem book executável ({mtm['mtm_book_status']}); "
                                "aguardando liquidez real."
                            )

            if changed:
                self._save_unlocked(data)
            return self._build_state_unlocked(data, dt_now)

    def get_state(self, now_brt: Optional[datetime] = None) -> dict:
        dt_now = now_brt or datetime.now(BRT)
        with self._lock:
            data = self._load_unlocked()
            return self._build_state_unlocked(data, dt_now)

    @staticmethod
    def _build_state_unlocked(data: dict, dt_now: datetime) -> dict:
        entries = list(data.get("entries") or [])
        open_entries = [e for e in entries if e.get("status") == "OPEN"]
        closed_entries = [e for e in entries if e.get("status") == "CLOSED"]

        def _summarize(mode_filter: Optional[str] = None) -> dict:
            o_list = [e for e in open_entries if (mode_filter is None or e.get("mode") == mode_filter)]
            c_list = [e for e in closed_entries if (mode_filter is None or e.get("mode") == mode_filter)]
            open_liq = sum(float(e["pnl_liq_brl"]) for e in o_list if e.get("pnl_liq_brl") is not None)
            open_liq_known = sum(1 for e in o_list if e.get("pnl_liq_brl") is not None)
            realized = sum(float(e.get("realized_pnl_brl") or 0.0) for e in c_list)
            wins = sum(1 for e in c_list if float(e.get("realized_pnl_brl") or 0.0) > 0.0)
            return {
                "open_count": len(o_list),
                "open_with_book_count": open_liq_known,
                "open_pnl_liq_brl": round(open_liq, 2),
                "closed_count": len(c_list),
                "wins_count": wins,
                "win_rate_pct": round((wins / len(c_list)) * 100.0, 1) if c_list else None,
                "realized_pnl_brl": round(realized, 2),
                "total_pnl_brl": round(open_liq + realized, 2),
            }

        return {
            "ok": True,
            "open": open_entries,
            "closed": closed_entries,
            "summary": {
                "ALL": _summarize(None),
                "AUTO_RADAR": _summarize("AUTO_RADAR"),
                "REAL": _summarize("REAL"),
                "PAPER": _summarize("PAPER"),
            },
            "updated_at_brt": dt_now.strftime("%d/%m/%Y %H:%M:%S BRT"),
        }


b3_options_journal_singleton = B3OptionsJournal()
