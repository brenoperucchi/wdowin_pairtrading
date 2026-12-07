# -*- coding: utf-8 -*-
"""Integration & unit tests for Harness² components incorporated into wdo win pair trading."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT / "scripts"
RESEARCH_DIR = ROOT / "research" / "convergencia_causal"
for _p in (str(ROOT), str(SCRIPTS_DIR), str(RESEARCH_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import harness_hooks
import harness_lab
import harness_library
import harness_surface_check


def _pre_payload(cmd: str) -> dict:
    return {
        "toolCall": {
            "id": "call_1",
            "name": "run_command",
            "args": {"CommandLine": cmd},
        }
    }


def _post_payload(path: Path, root: Path) -> dict:
    return {
        "toolCall": {
            "id": "call_2",
            "name": "write_file",
            "args": {"Path": str(path)},
        },
        "workspacePaths": [str(root)],
        "cwd": str(root),
    }


def test_pre_tool_blocks_port_5175() -> None:
    res_kill = harness_hooks.check_pre_tool(_pre_payload("Stop-Process -Id 123 # port 5175"))
    assert res_kill.get("decision") == "deny"
    assert "5175" in res_kill.get("reason", "")

    res_curl = harness_hooks.check_pre_tool(_pre_payload("curl http://127.0.0.1:5175/health"))
    assert res_curl.get("decision") == "deny"

    assert harness_hooks.check_pre_tool(_pre_payload("curl http://127.0.0.1:8080/health")) == {}
    assert harness_hooks.check_pre_tool(_pre_payload("node build-publico.mjs # dist-publico-5176")) == {}


def test_pre_tool_catches_powershell_chaining() -> None:
    res_and = harness_hooks.check_pre_tool(_pre_payload("echo hi && dir"))
    assert res_and.get("decision") == "deny"
    assert "&&" in res_and.get("reason", "")

    res_or = harness_hooks.check_pre_tool(_pre_payload("pytest || exit 1"))
    assert res_or.get("decision") == "deny"
    assert "||" in res_or.get("reason", "")

    # PowerShell semicolon chaining is allowed
    assert harness_hooks.check_pre_tool(_pre_payload("echo hi ; if ($LASTEXITCODE -ne 0) { exit 1 }")) == {}

    # Quoted / here-string code is allowed
    here_cmd = "@'\nconst ok = a && b;\n'@ | C:\\Python313\\python.exe -"
    assert harness_hooks.check_pre_tool(_pre_payload(here_cmd)) == {}


def test_post_tool_flags_terminology_and_antislop(tmp_path: Path) -> None:
    ui_dir = tmp_path / "regime-dashboard" / "src" / "components"
    ui_dir.mkdir(parents=True)

    bad_ui = ui_dir / "BadPanel.jsx"
    bad_ui.write_text(
        'export function BadPanel() {\n'
        '  return <div style={{ backdropFilter: "blur(8px)", color: "#ffd600" }}>Div v3.2 GROSSA</div>;\n'
        '}\n',
        encoding="utf-8",
    )
    res_bad_ui = harness_hooks.check_post_tool(_post_payload(bad_ui, tmp_path), root=tmp_path)
    msg = res_bad_ui.get("overwriteResult", "")
    assert "Div v3.2" in msg
    assert "GROSSA" in msg
    assert "backdrop-filter" in msg
    assert "#ffd600" in msg

    clean_ui = ui_dir / "CleanPanel.jsx"
    clean_ui.write_text(
        '// Comentario mencionando Div v3.2 ignorado\n'
        'export function CleanPanel() {\n'
        '  return <div style={{ color: "#38bdf8", fontWeight: 500 }}>Divergencia FORTE</div>;\n'
        '}\n',
        encoding="utf-8",
    )
    assert harness_hooks.check_post_tool(_post_payload(clean_ui, tmp_path), root=tmp_path) == {}

    bad_py = tmp_path / "broken.py"
    bad_py.write_text("def broken(:\n    pass\n", encoding="utf-8")
    res_py = harness_hooks.check_post_tool(_post_payload(bad_py, tmp_path), root=tmp_path)
    assert "Syntax error" in res_py.get("overwriteResult", "") or "syntax error" in res_py.get("overwriteResult", "")

    clean_py = tmp_path / "clean.py"
    clean_py.write_text("def ok(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
    assert harness_hooks.check_post_tool(_post_payload(clean_py, tmp_path), root=tmp_path) == {}


def test_library_anti_poisoning_and_rebuild(tmp_path: Path) -> None:
    lib = harness_library.ExperienceLibrary(tmp_path / "lib")

    # Rejects missing cue/lesson/evidence
    with pytest.raises(ValueError):
        lib.add_entry(
            "research-causal",
            "missing_fields",
            "Missing fields",
            [{"component": "x", "change": "y", "observed": "z", "verdict": "helped"}],
            {"cue": "", "lesson": "do x", "evidence": "ev", "confidence": "medium", "scope": "procedure"},
        )

    # Rejects high confidence when all edits are confounded (anti-poisoning)
    with pytest.raises(ValueError, match="anti-poisoning"):
        lib.add_entry(
            "research-causal",
            "poison_attempt",
            "Confounded High",
            [{"component": "x", "change": "y", "observed": "mixed", "verdict": "confounded"}],
            {
                "cue": "When mixed",
                "lesson": "Do X",
                "evidence": "Single confounded run",
                "confidence": "high",
                "scope": "procedure",
            },
        )

    # Accepts valid entry and builds synchronized indexes
    p = lib.add_entry(
        "research-causal",
        "valid_entry",
        "Valid Entry",
        [{"component": "wave", "change": "80/20", "observed": "Ret/DD 13.42x", "verdict": "helped"}],
        {
            "cue": "When tuning MT5 flow",
            "lesson": "Use 80/20 Wyckoff/Delta",
            "evidence": "Phase 9B verified",
            "confidence": "high",
            "scope": "workspace_fact",
        },
        tags=["mt5", "flow"],
    )
    assert p.is_file()
    assert lib.validate_all() == []
    assert len(lib.search("80/20")) == 1


def test_surface_check_passes_workspace_and_catches_untriggered_skill(tmp_path: Path) -> None:
    ok, errs, summary = harness_surface_check.run_surface_check(ROOT, check_production=True)
    assert ok, f"Workspace surface check failed: {errs}"
    assert summary["library_entries"] >= 6

    # Build minimal valid temp workspace, then break trigger + hooks
    (tmp_path / ".agent" / "rules").mkdir(parents=True)
    (tmp_path / ".agent" / "skills" / "harness-loop").mkdir(parents=True)
    (tmp_path / ".agent" / "skills" / "untriggered-skill").mkdir(parents=True)

    (tmp_path / ".agent" / "hooks.json").write_text("{broken json", encoding="utf-8")
    (tmp_path / ".agent" / "rules" / "harness-principles.md").write_text(
        "Use `harness-loop` here.\n", encoding="utf-8"
    )
    (tmp_path / ".agent" / "skills" / "harness-loop" / "SKILL.md").write_text(
        "---\nname: harness-loop\ndescription: loop\n---\n# Loop\n", encoding="utf-8"
    )
    (tmp_path / ".agent" / "skills" / "untriggered-skill" / "SKILL.md").write_text(
        "---\nname: untriggered-skill\ndescription: orphaned\n---\n# Orphan\n", encoding="utf-8"
    )

    ok2, errs2, _ = harness_surface_check.run_surface_check(tmp_path, check_production=False)
    assert not ok2
    joined = "\n".join(errs2)
    assert "untriggered" in joined
    assert "invalid JSON" in joined


def test_harness_lab_dimension_isolation_and_ledger() -> None:
    # DOM mutating INV key -> rejected
    with pytest.raises(ValueError, match="anti-confounding"):
        harness_lab.validate_candidate_spec(
            {"label": "bad_dom", "dimension": "DOM", "changes": {"tp_mode": "TP_1.5R"}}
        )

    # INV mutating DOM key -> rejected
    with pytest.raises(ValueError, match="anti-confounding"):
        harness_lab.validate_candidate_spec(
            {"label": "bad_inv", "dimension": "INV", "changes": {"w_wyk": 0.70}}
        )

    # Lookahead leak key -> rejected
    with pytest.raises(ValueError, match="anti-leakage"):
        harness_lab.validate_candidate_spec(
            {"label": "leak", "dimension": "DOM", "changes": {"w_wyk": 0.70, "use_future": True}}
        )

    # Valid DOM, INV, COMPOSED
    reg = {
        "d1": {"label": "d1", "dimension": "DOM", "changes": {"w_wyk": 0.75, "w_delta": 0.25}},
        "i1": {"label": "i1", "dimension": "INV", "changes": {"pair_lb": 8}},
    }
    harness_lab.validate_candidate_spec(
        {
            "label": "c1",
            "dimension": "COMPOSED",
            "parents": ["d1", "i1"],
            "changes": {"w_wyk": 0.75, "w_delta": 0.25, "pair_lb": 8},
        },
        registered_parents=reg,
    )

    # Duplicate label -> BudgetError
    ledger = harness_lab.ExperimentLedger(run_id="test_run", champion_name="WYK80")
    ledger.record({"label": "BASE"})
    with pytest.raises(harness_lab.BudgetError):
        ledger.record({"label": "BASE"})

    # Promotion gate -> KEEP_BASE when gain < 3% or DD worsens > 10%
    gate = {
        "require_pass_gate": True,
        "min_months_positive": 11,
        "min_ret_dd_gain_pct": 3.0,
        "max_dd_worsening_pct": 10.0,
        "require_zero_repaints": True,
    }
    base_rec = {
        "label": "BASE",
        "primary": {"ret_dd": 10.0, "dd": -500.0, "m_pos": 12, "pass_gate": True},
    }
    small_gain = {
        "label": "small_gain",
        "primary": {"ret_dd": 10.2, "dd": -500.0, "m_pos": 12, "pass_gate": True},
        "ref_15r": {"pass_gate": True},
        "repaints": 0,
        "deltas": harness_lab.compute_contrast_deltas(base_rec["primary"], {"ret_dd": 10.2, "dd": -500.0, "pf": 1.6, "net": 5100}),
    }
    dd_worsened = {
        "label": "dd_worsened",
        "primary": {"ret_dd": 11.0, "dd": -600.0, "m_pos": 12, "pass_gate": True},
        "ref_15r": {"pass_gate": True},
        "repaints": 0,
        "deltas": harness_lab.compute_contrast_deltas(base_rec["primary"], {"ret_dd": 11.0, "dd": -600.0, "pf": 1.7, "net": 6600}),
    }
    dec1 = harness_lab.decide_promotion(base_rec, [small_gain, dd_worsened], gate)
    assert dec1["decision"] == "KEEP_BASE"

    winner = {
        "label": "real_winner",
        "primary": {"ret_dd": 10.8, "dd": -510.0, "m_pos": 12, "pass_gate": True},
        "ref_15r": {"pass_gate": True},
        "repaints": 0,
        "deltas": harness_lab.compute_contrast_deltas(base_rec["primary"], {"ret_dd": 10.8, "dd": -510.0, "pf": 1.7, "net": 5508}),
    }
    dec2 = harness_lab.decide_promotion(base_rec, [small_gain, winner], gate)
    assert dec2["decision"] == "ADOPT"
    assert dec2["adopted_label"] == "real_winner"
