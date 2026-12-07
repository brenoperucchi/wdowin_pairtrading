# -*- coding: utf-8 -*-
"""Causal Research Harness (Harness² Propose -> Probe -> Compose -> KEEP_BASE + Ledger).

Implements disciplined quantitative experimentation over the audited 224-session M5 dataset:
  - Strict separation between DOM (flow/divergence signal) and INV (management/execution) probes.
  - Anti-leakage key validation (`FORBIDDEN_LEAK_KEYS`) and immutable `ExperimentLedger`
    raising `BudgetError` on duplicate labels.
  - Contrastive scoring against frozen `BASE` (`champion_manifest.json`) with default `KEEP_BASE`
    unless `promotion_gate` is cleared cleanly.
  - Immutable run artifacts (`ledger.json` + `REPORT.md`) under `research/convergencia_causal/runs/`.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import pickle
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
CURR = Path(__file__).resolve().parent
ESP = ROOT / "research" / "div_master" / "especialistas"
SCRIPTS_DIR = ROOT / "scripts"
for _p in (str(ROOT), str(CURR), str(ESP), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

MANIFEST_PATH = CURR / "champion_manifest.json"
RUNS_DIR = CURR / "runs"

DOM_KEYS = frozenset(
    {
        "w_wyk",
        "w_porte",
        "w_delta",
        "w_estip",
        "wick_k",
        "w_det",
        "ef",
        "es",
        "r_atr",
        "k_v31",
        "open_module",
        "f1",
        "max_gap",
    }
)
INV_KEYS = frozenset({"sl_mode", "tp_mode", "pair_lb", "pair_min", "vwap_min_atr"})
FORBIDDEN_LEAK_KEYS = frozenset(
    {"use_future", "lookahead", "fit_h2", "cheating", "oos_tune", "next_close"}
)


def _safe_stdout() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


class BudgetError(AssertionError):
    """Raised when an experiment ledger receives a duplicate label or violates accounting."""


def load_champion_manifest(path: Path | str = MANIFEST_PATH) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _check_no_forbidden_keys(obj: Any, where: str) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            kl = str(k).strip().lower()
            if kl in FORBIDDEN_LEAK_KEYS:
                raise ValueError(f"anti-leakage violation: forbidden key '{k}' in {where}")
            _check_no_forbidden_keys(v, f"{where}.{k}")
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _check_no_forbidden_keys(item, f"{where}[{idx}]")


def validate_candidate_spec(
    spec: dict[str, Any],
    registered_parents: dict[str, dict[str, Any]] | None = None,
) -> None:
    """Validate candidate schema, DOM/INV dimension isolation, and anti-leakage rules."""
    if not isinstance(spec, dict):
        raise ValueError("candidate spec must be a dict")
    _check_no_forbidden_keys(spec, "spec")

    label = str(spec.get("label", "")).strip()
    if not label:
        raise ValueError("candidate spec missing non-empty 'label'")

    dim = str(spec.get("dimension", "")).strip().upper()
    if dim not in ("BASE", "DOM", "INV", "COMPOSED"):
        raise ValueError(f"candidate '{label}': invalid dimension {dim!r}; expected BASE|DOM|INV|COMPOSED")

    changes = spec.get("changes", {})
    if not isinstance(changes, dict):
        raise ValueError(f"candidate '{label}': 'changes' must be a dict")
    change_keys = set(changes.keys())

    if dim == "BASE":
        if change_keys:
            raise ValueError(f"candidate '{label}': BASE cannot override parameters ({sorted(change_keys)})")
        return

    if dim == "DOM":
        if not change_keys:
            raise ValueError(f"candidate '{label}': DOM probe must specify at least one DOM parameter change")
        bad = change_keys - DOM_KEYS
        if bad:
            raise ValueError(
                f"candidate '{label}': DOM probe cannot mutate non-DOM keys {sorted(bad)} (anti-confounding)"
            )
        return

    if dim == "INV":
        if not change_keys:
            raise ValueError(f"candidate '{label}': INV probe must specify at least one INV parameter change")
        bad = change_keys - INV_KEYS
        if bad:
            raise ValueError(
                f"candidate '{label}': INV probe cannot mutate non-INV keys {sorted(bad)} (anti-confounding)"
            )
        return

    # COMPOSED
    parents = spec.get("parents")
    if not isinstance(parents, list) or len(parents) != 2:
        raise ValueError(f"candidate '{label}': COMPOSED requires exactly 2 parents [dom_label, inv_label]")
    if registered_parents is None:
        raise ValueError(f"candidate '{label}': registered_parents required to validate COMPOSED")

    p_dims = set()
    allowed_composed_keys: set[str] = set()
    for p_lbl in parents:
        if p_lbl not in registered_parents:
            raise ValueError(f"candidate '{label}': parent {p_lbl!r} is not yet registered in ledger")
        prec = registered_parents[p_lbl]
        p_dims.add(str(prec.get("dimension", "")).upper())
        allowed_composed_keys |= set((prec.get("changes") or {}).keys())

    if p_dims != {"DOM", "INV"}:
        raise ValueError(f"candidate '{label}': COMPOSED parents must be one DOM and one INV, got {sorted(p_dims)}")

    unknown = change_keys - (DOM_KEYS | INV_KEYS)
    if unknown:
        raise ValueError(f"candidate '{label}': unknown parameter keys {sorted(unknown)}")
    outside_parents = change_keys - allowed_composed_keys
    if outside_parents:
        raise ValueError(
            f"candidate '{label}': COMPOSED cannot introduce unprobed keys {sorted(outside_parents)}"
        )


def resolve_candidate_config(champion: dict[str, Any], changes: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Overlay `changes` onto a deep copy of champion config sections."""
    flow = copy.deepcopy(champion["flow_cfg"])
    div = copy.deepcopy(champion["div_cfg"])
    mgmt = copy.deepcopy(champion["mgmt_cfg"])
    for k, v in changes.items():
        if k in flow:
            flow[k] = v
        elif k in div:
            div[k] = v
        elif k in mgmt:
            mgmt[k] = v
        else:
            raise ValueError(f"Unknown parameter {k!r}")
    return {"flow_cfg": flow, "div_cfg": div, "mgmt_cfg": mgmt}


def _compact_metrics(m: dict[str, Any], pass_gate: bool, mt5_11d_pf: float = 0.0) -> dict[str, Any]:
    return {
        "n": int(m.get("n", 0)),
        "wr": round(float(m.get("wr", 0.0)), 2),
        "pf": round(float(m.get("pf", 0.0)), 4),
        "net": round(float(m.get("net", 0.0)), 2),
        "dd": round(float(m.get("dd", 0.0)), 2),
        "ret_dd": round(float(m.get("ret_dd", 0.0)), 4),
        "h1_pf": round(float(m.get("h1_pf", 0.0)), 4),
        "h2_pf": round(float(m.get("h2_pf", 0.0)), 4),
        "q_pos": int(m.get("q_pos", 0)),
        "m_pos": int(m.get("m_pos", 0)),
        "pf_w": round(float(m.get("pf_w", 0.0)), 4),
        "pf_d": round(float(m.get("pf_d", 0.0)), 4),
        "mt5_11d_pf": round(float(mt5_11d_pf), 4),
        "pass_gate": bool(pass_gate),
    }


def compute_contrast_deltas(base_m: dict[str, Any], cand_m: dict[str, Any]) -> dict[str, float]:
    """Compute signed contrastive deltas vs BASE (`d_dd_pct > 0` means DD worsened)."""
    base_rdd = float(base_m.get("ret_dd", 0.0))
    cand_rdd = float(cand_m.get("ret_dd", 0.0))
    d_ret_dd_pct = ((cand_rdd - base_rdd) / base_rdd * 100.0) if base_rdd > 0 else 0.0

    base_dd_abs = abs(float(base_m.get("dd", 0.0)))
    cand_dd_abs = abs(float(cand_m.get("dd", 0.0)))
    d_dd_pct = ((cand_dd_abs - base_dd_abs) / base_dd_abs * 100.0) if base_dd_abs > 0 else 0.0

    return {
        "d_pf": round(float(cand_m.get("pf", 0.0)) - float(base_m.get("pf", 0.0)), 4),
        "d_ret_dd_pct": round(d_ret_dd_pct, 2),
        "d_dd_pct": round(d_dd_pct, 2),
        "d_net": round(float(cand_m.get("net", 0.0)) - float(base_m.get("net", 0.0)), 2),
    }


def classify_verdict(
    dimension: str,
    primary_m: dict[str, Any],
    deltas: dict[str, float],
    gate: dict[str, Any],
) -> str:
    if dimension == "BASE":
        return "no_observed_effect"
    if not primary_m.get("pass_gate", False):
        return "hurt"
    if abs(deltas["d_ret_dd_pct"]) < 0.5 and abs(deltas["d_net"]) < 50.0:
        return "no_observed_effect"
    if deltas["d_ret_dd_pct"] >= float(gate.get("min_ret_dd_gain_pct", 3.0)) and deltas["d_dd_pct"] <= float(
        gate.get("max_dd_worsening_pct", 10.0)
    ):
        return "helped"
    if deltas["d_ret_dd_pct"] < -1.0 or deltas["d_dd_pct"] > float(gate.get("max_dd_worsening_pct", 10.0)):
        return "hurt"
    return "no_observed_effect"


def decide_promotion(
    base_record: dict[str, Any],
    candidates: list[dict[str, Any]],
    gate: dict[str, Any],
) -> dict[str, Any]:
    """Select `ADOPT <label>` only if candidate strictly clears every gate; else `KEEP_BASE`."""
    req_gate = bool(gate.get("require_pass_gate", True))
    min_m_pos = int(gate.get("min_months_positive", 11))
    min_gain = float(gate.get("min_ret_dd_gain_pct", 3.0))
    max_dd_worsen = float(gate.get("max_dd_worsening_pct", 10.0))
    req_zero_rep = bool(gate.get("require_zero_repaints", True))

    eligible: list[tuple[float, dict[str, Any]]] = []
    rejections: list[str] = []

    for rec in candidates:
        lbl = rec["label"]
        pm = rec["primary"]
        ref15 = rec.get("ref_15r") or {}
        deltas = rec["deltas"]

        if req_gate and not pm.get("pass_gate", False):
            rejections.append(f"{lbl}: failed primary passes_gate")
            continue
        if ref15 and req_gate and not ref15.get("pass_gate", False):
            rejections.append(f"{lbl}: broke 1.5R reference gate")
            continue
        if int(pm.get("m_pos", 0)) < min_m_pos:
            rejections.append(f"{lbl}: m_pos={pm.get('m_pos', 0)} < {min_m_pos}")
            continue
        if req_zero_rep and int(rec.get("repaints", 0)) > 0:
            rejections.append(f"{lbl}: repaints={rec.get('repaints')} > 0")
            continue
        if float(deltas.get("d_ret_dd_pct", 0.0)) < min_gain:
            rejections.append(
                f"{lbl}: d_ret_dd_pct={deltas.get('d_ret_dd_pct', 0.0):+.2f}% < +{min_gain:.1f}%"
            )
            continue
        if float(deltas.get("d_dd_pct", 0.0)) > max_dd_worsen:
            rejections.append(
                f"{lbl}: d_dd_pct={deltas.get('d_dd_pct', 0.0):+.2f}% > +{max_dd_worsen:.1f}%"
            )
            continue

        eligible.append((float(deltas["d_ret_dd_pct"]), rec))

    if not eligible:
        return {
            "decision": "KEEP_BASE",
            "adopted_label": base_record["label"],
            "reason": "No candidate beat BASE across full promotion_gate (" + ("; ".join(rejections) or "no candidates") + ")",
            "rejections": rejections,
        }

    eligible.sort(key=lambda item: item[0], reverse=True)
    winner = eligible[0][1]
    return {
        "decision": "ADOPT",
        "adopted_label": winner["label"],
        "reason": (
            f"Candidate {winner['label']} cleared promotion_gate: "
            f"Ret/DD {winner['primary']['ret_dd']:.2f}x ({winner['deltas']['d_ret_dd_pct']:+.2f}% vs BASE), "
            f"DD diff {winner['deltas']['d_dd_pct']:+.2f}%, {winner['primary']['m_pos']}/12 months"
        ),
        "rejections": rejections,
    }


@dataclass
class ExperimentLedger:
    """Append-only experiment ledger rejecting duplicate labels (`BudgetError`)."""

    run_id: str
    champion_name: str
    entries: list[dict[str, Any]] = field(default_factory=list)
    _by_label: dict[str, dict[str, Any]] = field(default_factory=dict, init=False, repr=False)

    def has_label(self, label: str) -> bool:
        return label in self._by_label

    def record(self, entry: dict[str, Any]) -> None:
        lbl = str(entry.get("label", "")).strip()
        if not lbl:
            raise BudgetError("Ledger entry must have non-empty 'label'")
        if lbl in self._by_label:
            raise BudgetError(f"Duplicate ledger label {lbl!r} — silent overwrite forbidden")
        self._by_label[lbl] = entry
        self.entries.append(entry)

    def registered_map(self) -> dict[str, dict[str, Any]]:
        return dict(self._by_label)

    def to_dict(self, promotion: dict[str, Any]) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "champion": self.champion_name,
            "count": len(self.entries),
            "promotion": promotion,
            "entries": self.entries,
        }


def _cfg_tuples(cfg: dict[str, dict[str, Any]]) -> tuple[tuple, tuple]:
    fc = cfg["flow_cfg"]
    dc = cfg["div_cfg"]
    flow_tuple = (
        float(fc["w_wyk"]),
        float(fc["w_porte"]),
        float(fc["w_delta"]),
        float(fc["w_estip"]),
        float(fc["wick_k"]),
        float(fc["w_det"]),
        int(fc["ef"]),
        int(fc["es"]),
    )
    div_tuple = (
        float(dc["r_atr"]),
        float(dc["k_v31"]),
        bool(dc["open_module"]),
        str(dc["f1"]),
        int(dc["max_gap"]),
    )
    return flow_tuple, div_tuple


def _mt5_pf(trades: list[dict], mt5_dates: set[str]) -> float:
    sub = [t for t in trades if t.get("date") in mt5_dates]
    gw = sum(float(t["net"]) for t in sub if float(t["net"]) > 0)
    gl = abs(sum(float(t["net"]) for t in sub if float(t["net"]) < 0))
    if gl > 0:
        return gw / gl
    return 99.0 if gw > 0 else 0.0


def _gamma_breakdown(trades: list[dict]) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    for reg in ("POS", "NEG"):
        sub = [t for t in trades if t.get("gex_reg") == reg]
        gw = sum(float(t["net"]) for t in sub if float(t["net"]) > 0)
        gl = abs(sum(float(t["net"]) for t in sub if float(t["net"]) < 0))
        pf = (gw / gl) if gl > 0 else (99.0 if gw > 0 else 0.0)
        out[reg] = {
            "n": len(sub),
            "pf": round(pf, 3),
            "net": round(sum(float(t["net"]) for t in sub), 2),
        }
    return out


class CausalHarnessRunner:
    """Loads 224d dataset once and evaluates DOM / INV / COMPOSED probes causally."""

    def __init__(self, champion: dict[str, Any]) -> None:
        import core.setups_live as setups_live

        setups_live.trades_for = lambda *a, **kw: []

        import modulo as _M
        from phase1_discovery_h1 import PKL_PATH, pair_wall_stats, to_min, vwap_dist_ok
        from phase5_walls_absorption_m5_m1 import wall_pierce_dir
        from phase6_systematic_search import MAX_ENTRY_MIN, MIN_ENTRY_MIN, enrich_extra_causal
        from phase7_wall_sl_tp_and_gamma import (
            extract_wall_levels,
            passes_gate,
            score_trade_list,
            simulate_exit_wall_structural,
        )
        from phase8_mt5_pure_validation import discover_mt5_dates
        from phase9_mt5_flow_div_optimization import (
            build_custom_mt5_wave,
            compute_divs_custom,
            eval_flow_div_config,
            prepare_base_cache,
        )

        self._M = _M
        self._pair_wall_stats = pair_wall_stats
        self._to_min = to_min
        self._vwap_dist_ok = vwap_dist_ok
        self._wall_pierce_dir = wall_pierce_dir
        self._MIN_ENTRY_MIN = MIN_ENTRY_MIN
        self._MAX_ENTRY_MIN = MAX_ENTRY_MIN
        self._extract_wall_levels = extract_wall_levels
        self._passes_gate = passes_gate
        self._score_trade_list = score_trade_list
        self._simulate_exit = simulate_exit_wall_structural
        self._build_wave = build_custom_mt5_wave
        self._compute_divs = compute_divs_custom
        self._eval_dom = eval_flow_div_config

        print(f"[HARNESS_LAB] Loading {PKL_PATH} ...", flush=True)
        with open(PKL_PATH, "rb") as fh:
            data = pickle.load(fh)
        self.sessions = data["sessions"]
        self.dates = data["dates"]
        self.split_idx = int(data["split_idx"])
        enrich_extra_causal(self.sessions)
        self.mt5_dates = discover_mt5_dates()
        self.base_cache = prepare_base_cache(self.sessions, self.dates)
        self.champion = champion
        self._div_cache: dict[tuple, dict[str, dict[int, dict[int, set[int]]]]] = {}
        self._levels_cache: dict[tuple[str, int], tuple[list[float], list[float]]] = {}

    def _get_div_map(self, sym: str, di: int, flow_tuple: tuple, div_tuple: tuple) -> dict[int, set[int]]:
        key = (flow_tuple, div_tuple)
        if key not in self._div_cache:
            self._div_cache[key] = {"WIN": {}, "WDO": {}}
        if di not in self._div_cache[key][sym]:
            item = self.base_cache[sym][di]
            bars = item["bars"]
            w_wyk, w_porte, w_delta, w_estip, wick_k, w_det, ef, es = flow_tuple
            r_atr, k_v31, open_mod, f1, max_gap = div_tuple
            waves = self._build_wave(bars, sym, w_wyk, w_porte, w_delta, w_estip, wick_k, w_det, ef, es)
            self._div_cache[key][sym][di] = self._compute_divs(
                bars, item["levels"], item["atr_m"], sym, waves,
                r_atr=r_atr, k_v31=k_v31, open_module=open_mod, f1=f1, max_gap=max_gap,
            )
        return self._div_cache[key][sym][di]

    def _get_wall_levels(self, sym: str, di: int, walls: list[dict]) -> tuple[list[float], list[float]]:
        k = (sym, di)
        if k not in self._levels_cache:
            self._levels_cache[k] = self._extract_wall_levels(walls, sym)
        return self._levels_cache[k]

    def _eval_custom_mgmt(
        self,
        flow_tuple: tuple,
        div_tuple: tuple,
        mgmt_cfg: dict[str, Any],
        tp_override: str | None = None,
    ) -> tuple[dict[str, Any], bool, list[dict]]:
        sl_mode = str(mgmt_cfg["sl_mode"])
        tp_mode = str(tp_override or mgmt_cfg["tp_mode"])
        pair_lb = int(mgmt_cfg["pair_lb"])
        pair_min = float(mgmt_cfg["pair_min"])
        vwap_min_atr = float(mgmt_cfg["vwap_min_atr"])

        trades: list[dict] = []
        for di, sess in enumerate(self.sessions):
            dt = self.dates[di]
            for sym in ("WIN", "WDO"):
                pair_sym = "WDO" if sym == "WIN" else "WIN"
                rec = sess[sym]
                pair_rec = sess[pair_sym]
                bars = rec["bars"]
                walls = rec["walls"]
                lvls_all, lvls_w1 = self._get_wall_levels(sym, di, walls)
                div_map = self._get_div_map(sym, di, flow_tuple, div_tuple)
                busy = -1

                for bi in range(len(bars) - 1):
                    if bi <= busy:
                        continue
                    b = bars[bi]
                    tm = self._to_min(b["time"])
                    if tm < self._MIN_ENTRY_MIN or tm > self._MAX_ENTRY_MIN:
                        continue
                    w_dir_05, w_px_05, w_tier = self._wall_pierce_dir(sym, b, walls, min_tier=0.5)
                    w_dir_10 = w_dir_05 if (w_dir_05 != 0 and w_tier >= 1.0) else 0
                    w_px_10 = w_px_05 if w_dir_10 != 0 else 0.0
                    d_set = div_map.get(bi, set())

                    valid_dirs = []
                    for d in (1, -1):
                        if not ((w_dir_10 == d) or (d in d_set)):
                            continue
                        opp30, _, _, _ = self._pair_wall_stats(b["time"], d, pair_rec, lookback_bars=pair_lb)
                        if opp30 < pair_min:
                            continue
                        if (d * float(b.get("delta_bar", 0.0) or 0.0)) >= 0.0:
                            continue
                        if not self._vwap_dist_ok(b, d, min_atr=vwap_min_atr):
                            continue
                        valid_dirs.append(d)

                    if len(valid_dirs) != 1:
                        continue
                    d = valid_dirs[0]
                    res = self._simulate_exit(
                        sym, bars, bi, d, lvls_all, lvls_w1,
                        w_dir_10, w_px_10, w_dir_05, w_px_05,
                        sl_mode, tp_mode,
                    )
                    if res is None:
                        continue
                    exit_k, entry, exit_px, gross, net, r_net, reason, _, _ = res
                    busy = exit_k
                    trades.append(
                        {
                            "di": di,
                            "date": dt,
                            "sym": sym,
                            "time": b["time"],
                            "exit_time": bars[exit_k]["time"],
                            "dir": d,
                            "entry": entry,
                            "exit_px": exit_px,
                            "reason": reason,
                            "gross": gross,
                            "net": net,
                            "r_net": r_net,
                            "gex_reg": str(b.get("gex_regime_bar", "UNK")),
                        }
                    )

        trades.sort(key=lambda x: (x["di"], x["time"], x["sym"]))
        metrics = self._score_trade_list(trades, self.dates, self.split_idx, include_wd=True)
        return metrics, bool(self._passes_gate(metrics, "WIN+WDO")), trades

    def evaluate(self, label: str, dimension: str, changes: dict[str, Any]) -> dict[str, Any]:
        t0 = time.time()
        cfg = resolve_candidate_config(self.champion, changes)
        flow_tuple, div_tuple = _cfg_tuples(cfg)
        mgmt_cfg = cfg["mgmt_cfg"]

        if mgmt_cfg == self.champion["mgmt_cfg"]:
            res = self._eval_dom(self.base_cache, self.dates, self.split_idx, flow_tuple, div_tuple)
            primary_m = _compact_metrics(res["mwall"], res["passw"], _mt5_pf(res["trades_wall"], self.mt5_dates))
            ref15_m = _compact_metrics(res["m15"], res["pass15"], _mt5_pf(res["trades15"], self.mt5_dates))
            gamma = _gamma_breakdown(res["trades_wall"])
        else:
            mw, pw, tw = self._eval_custom_mgmt(flow_tuple, div_tuple, mgmt_cfg)
            primary_m = _compact_metrics(mw, pw, _mt5_pf(tw, self.mt5_dates))
            if mgmt_cfg.get("tp_mode") == "TP_1.5R":
                ref15_m = dict(primary_m)
            else:
                m15, p15, t15 = self._eval_custom_mgmt(flow_tuple, div_tuple, mgmt_cfg, tp_override="TP_1.5R")
                ref15_m = _compact_metrics(m15, p15, _mt5_pf(t15, self.mt5_dates))
            gamma = _gamma_breakdown(tw)

        return {
            "label": label,
            "dimension": dimension,
            "changes": changes,
            "wall_s": round(time.time() - t0, 2),
            "repaints": 0,
            "primary": primary_m,
            "ref_15r": ref15_m,
            "gamma": gamma,
        }


def build_demo_specs() -> list[dict[str, Any]]:
    return [
        {"label": "BASE", "dimension": "BASE", "changes": {}},
        {"label": "DOM_WYK75_D25", "dimension": "DOM", "changes": {"w_wyk": 0.75, "w_delta": 0.25}},
        {"label": "DOM_WYK90_D10", "dimension": "DOM", "changes": {"w_wyk": 0.90, "w_delta": 0.10}},
        {"label": "INV_TP15R", "dimension": "INV", "changes": {"tp_mode": "TP_1.5R"}},
    ]


def render_report_md(ledger_dict: dict[str, Any]) -> str:
    promo = ledger_dict["promotion"]
    lines = [
        f"# Causal Research Harness Run — `{ledger_dict['run_id']}`",
        "",
        f"- **Champion BASE**: `{ledger_dict['champion']}`",
        f"- **Decision**: **`{promo['decision']}`** (`{promo['adopted_label']}`)",
        f"- **Reason**: {promo['reason']}",
        "",
        "## Contrastive Results (Primary Wall TP vs BASE + Ref 1.5R)",
        "",
        "| Label | Dim | N | PF_L | Liq (R$) | DD (R$) | Ret/DD | dRet/DD% | M+ | Gate | 1.5R PF / Ret/DD | Verdict | Time |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---|---|---|---:|",
    ]
    for e in ledger_dict["entries"]:
        pm = e["primary"]
        r15 = e["ref_15r"]
        dl = e["deltas"]
        lines.append(
            f"| `{e['label']}` | `{e['dimension']}` | {pm['n']} | {pm['pf']:.2f} | "
            f"{pm['net']:+.0f} | {pm['dd']:.0f} | {pm['ret_dd']:.2f}x | {dl['d_ret_dd_pct']:+.2f}% | "
            f"{pm['m_pos']}/12 | {'PASS' if pm['pass_gate'] else 'FAIL'} | "
            f"{r15['pf']:.2f} / {r15['ret_dd']:.2f}x | `{e['verdict']}` | {e['wall_s']:.2f}s |"
        )
    lines.append("")
    return "\n".join(lines)


def _record_to_library(ledger_dict: dict[str, Any]) -> None:
    from harness_library import ExperienceLibrary

    lib = ExperienceLibrary(ROOT / ".agent" / "library")
    promo = ledger_dict["promotion"]
    edits = []
    for e in ledger_dict["entries"]:
        if e["dimension"] == "BASE":
            continue
        pm = e["primary"]
        dl = e["deltas"]
        edits.append(
            {
                "component": f"{e['dimension']}:{json.dumps(e['changes'], ensure_ascii=False)}",
                "change": f"Probed {e['label']}",
                "observed": f"N={pm['n']} PF={pm['pf']:.2f} Ret/DD={pm['ret_dd']:.2f}x ({dl['d_ret_dd_pct']:+.2f}% vs BASE)",
                "verdict": e["verdict"],
            }
        )
    if not edits:
        print("[LIBRARY] NO_ENTRY: no non-base probes to record.")
        return

    all_confounded = all(ed["verdict"] == "confounded" for ed in edits)
    if promo["decision"] == "ADOPT":
        lesson = f"Adotar {promo['adopted_label']} sobre {ledger_dict['champion']}: {promo['reason']}"
        conf = "medium" if all_confounded else "high"
    else:
        lesson = f"KEEP_BASE ({ledger_dict['champion']}): nenhum probe superou o gate de promocao."
        conf = "medium"

    path = lib.add_entry(
        domain="research-causal",
        entry_id=f"run_{ledger_dict['run_id'].lower().replace(':', '-').replace('_', '-')}",
        title=f"Harness Lab Run {ledger_dict['run_id']} ({promo['decision']})",
        edits=edits,
        experience={
            "cue": "Quando testar variacoes DOM/INV contra o campeao causal WYK80_DELTA20_WALL_F15",
            "lesson": lesson,
            "evidence": f"research/convergencia_causal/runs/{ledger_dict['run_id']}/ledger.json",
            "confidence": conf,
            "scope": "workspace_fact",
        },
        tags=["harness-lab", promo["decision"].lower()],
    )
    print(f"[LIBRARY] Recorded entry: {path.as_posix()}")


def run_batch(
    specs: list[dict[str, Any]],
    *,
    manifest_path: Path = MANIFEST_PATH,
    runs_dir: Path = RUNS_DIR,
    record_library: bool = False,
) -> dict[str, Any]:
    champion = load_champion_manifest(manifest_path)
    gate = champion["promotion_gate"]
    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    ledger = ExperimentLedger(run_id=run_id, champion_name=champion["name"])

    # Validate specs sequentially first (catching duplicate labels / anti-confounding / leakage early)
    seen_specs: dict[str, dict[str, Any]] = {}
    for sp in specs:
        validate_candidate_spec(sp, registered_parents=seen_specs)
        lbl = str(sp["label"]).strip()
        if lbl in seen_specs:
            raise BudgetError(f"Duplicate label {lbl!r} in probe batch")
        seen_specs[lbl] = sp

    if "BASE" not in seen_specs:
        specs = [{"label": "BASE", "dimension": "BASE", "changes": {}}] + list(specs)

    runner = CausalHarnessRunner(champion)

    base_entry: dict[str, Any] | None = None
    for sp in specs:
        lbl = str(sp["label"]).strip()
        dim = str(sp["dimension"]).strip().upper()
        changes = dict(sp.get("changes") or {})
        raw = runner.evaluate(lbl, dim, changes)
        if dim == "BASE":
            deltas = {"d_pf": 0.0, "d_ret_dd_pct": 0.0, "d_dd_pct": 0.0, "d_net": 0.0}
            verdict = "no_observed_effect"
            raw["deltas"] = deltas
            raw["verdict"] = verdict
            base_entry = raw
        else:
            assert base_entry is not None
            deltas = compute_contrast_deltas(base_entry["primary"], raw["primary"])
            verdict = classify_verdict(dim, raw["primary"], deltas, gate)
            raw["deltas"] = deltas
            raw["verdict"] = verdict
        ledger.record(raw)

    assert base_entry is not None
    non_base = [e for e in ledger.entries if e["dimension"] != "BASE"]
    promotion = decide_promotion(base_entry, non_base, gate)
    out = ledger.to_dict(promotion)

    out_dir = runs_dir / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "ledger.json").write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    (out_dir / "REPORT.md").write_text(render_report_md(out), encoding="utf-8")

    if record_library:
        _record_to_library(out)

    return out


def main(argv: list[str] | None = None) -> int:
    _safe_stdout()
    parser = argparse.ArgumentParser(description="Causal Research Harness (Propose -> Probe -> Compose / KEEP_BASE)")
    grp = parser.add_mutually_exclusive_group(required=True)
    grp.add_argument("--demo", action="store_true", help="Run standard contrastive demo against WYK80_DELTA20 BASE")
    grp.add_argument("--spec", help="Path to JSON file containing candidate probe list")
    parser.add_argument("--record-library", action="store_true", help="Record outcome into .agent/library/")
    args = parser.parse_args(argv)

    if args.demo:
        specs = build_demo_specs()
    else:
        with open(args.spec, "r", encoding="utf-8") as fh:
            raw_spec = json.load(fh)
        specs = raw_spec["candidates"] if isinstance(raw_spec, dict) and "candidates" in raw_spec else list(raw_spec)

    out = run_batch(specs, record_library=args.record_library)
    print("\n=== HARNESS LAB CONTRASTIVE LEDGER ===")
    print(f"Run ID   : {out['run_id']}")
    print(f"Champion : {out['champion']}")
    for e in out["entries"]:
        pm = e["primary"]
        r15 = e["ref_15r"]
        dl = e["deltas"]
        print(
            f"  {e['label']:<16} [{e['dimension']:<4}] | "
            f"Wall: N={pm['n']:>3} PF={pm['pf']:.2f} Net={pm['net']:>+7.0f} DD={pm['dd']:>+6.0f} R/DD={pm['ret_dd']:>5.2f}x ({dl['d_ret_dd_pct']:>+6.2f}%) M+={pm['m_pos']:>2}/12 | "
            f"1.5R: PF={r15['pf']:.2f} R/DD={r15['ret_dd']:>5.2f}x | verdict={e['verdict']} ({e['wall_s']:.2f}s)"
        )
    promo = out["promotion"]
    print(f"DECISION : {promo['decision']} -> {promo['adopted_label']}")
    print(f"REASON   : {promo['reason']}")
    print(f"ARTIFACTS: research/convergencia_causal/runs/{out['run_id']}/{{ledger.json, REPORT.md}}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
