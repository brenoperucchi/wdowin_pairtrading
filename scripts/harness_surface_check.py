# -*- coding: utf-8 -*-
"""Harness Surface Validator inspired by `harness2/core/tree.py:validate`.

Verifies:
  1. `.agent/hooks.json`: valid Antigravity schema + command scripts exist & compile.
  2. `.agent/rules/*.md`: context budget (`<= 12 KB` per file, `<= 20 KB` total).
  3. Custom skills in `.agent/skills/` (including `harness-loop`, excluding built-in packs `founder-*`/`gsd-*`):
     frontmatter `name` matches dir, non-empty `description`, verbatim trigger in always-on rules,
     and referenced scripts exist & compile.
  4. `.agent/library/`: schema + index sync + anti-poisoning (`ExperienceLibrary.validate_all()`).
  5. Production read-only sanity: `py_compile` + forbidden terminology scan on live files.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

_CURR = Path(__file__).resolve().parent
if str(_CURR) not in sys.path:
    sys.path.insert(0, str(_CURR))

from harness_hooks import FORBIDDEN_TERMS_RES, _strip_js_comments, _strip_py_comments
from harness_library import ExperienceLibrary

HOOK_EVENTS = frozenset(
    {"SessionStart", "PreToolUse", "PostToolUse", "PreInvocation", "PostInvocation", "Stop"}
)
GROUPED_EVENTS = frozenset({"PreToolUse", "PostToolUse"})
MAX_RULE_FILE_BYTES = 12_000
MAX_RULES_TOTAL_BYTES = 20_000
PREEXISTING_SKILL_PREFIXES = ("founder-", "gsd-")

_PY_SCRIPT_REF_RE = re.compile(r"(?:python(?:3)?(?:\.exe)?\s+(?:-[A-Za-z]+\s+)*)([^\s\"';|&]+\.py)\b")

PRODUCTION_PY_FILES = (
    "core/gex_live_dealer_engine.py",
    "core/div_wall_signal.py",
    "core/confluence_narrator.py",
)
PRODUCTION_TERMINOLOGY_FILES = (
    "core/confluence_narrator.py",
    "core/div_wall_signal.py",
    "regime-dashboard/src/components/ConfluenceNarratorPanel.jsx",
)


def _safe_stdout() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _compile_py(path: Path, errs: list[str], label: str) -> None:
    try:
        src = path.read_text(encoding="utf-8")
        compile(src, str(path), "exec")
    except (SyntaxError, ValueError, OSError) as exc:
        errs.append(f"{label}: failed to compile {path.as_posix()}: {exc}")


def _check_hooks(root: Path, errs: list[str], summary: dict[str, Any]) -> None:
    hooks_path = root / ".agent" / "hooks.json"
    if not hooks_path.is_file():
        errs.append(".agent/hooks.json missing")
        return
    try:
        doc = json.loads(hooks_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        errs.append(f".agent/hooks.json invalid JSON: {exc}")
        return

    hooks_obj = doc.get("hooks") if isinstance(doc, dict) else None
    if not isinstance(hooks_obj, dict) or not hooks_obj:
        errs.append('.agent/hooks.json must contain top-level {"hooks": {...}}')
        return

    agent_dir = root / ".agent"
    handler_count = 0

    for hook_name, spec in hooks_obj.items():
        if not isinstance(spec, dict):
            errs.append(f".agent/hooks.json: hook '{hook_name}' must be an object")
            continue
        if spec.get("enabled") is False:
            continue

        for key, entries in spec.items():
            if key == "enabled":
                continue
            if key not in HOOK_EVENTS:
                errs.append(
                    f".agent/hooks.json: '{hook_name}' unknown event {key!r}; allowed={sorted(HOOK_EVENTS)}"
                )
                continue
            if not isinstance(entries, list):
                errs.append(f".agent/hooks.json: '{hook_name}.{key}' must be a list")
                continue

            for idx, entry in enumerate(entries):
                if key in GROUPED_EVENTS:
                    if not isinstance(entry, dict) or not isinstance(entry.get("hooks"), list):
                        errs.append(
                            f".agent/hooks.json: '{hook_name}.{key}[{idx}]' must have a 'hooks' list"
                        )
                        continue
                    handlers = entry["hooks"]
                else:
                    handlers = entry.get("hooks", []) if isinstance(entry, dict) and "hooks" in entry else [entry]

                for h_idx, h in enumerate(handlers):
                    if not isinstance(h, dict):
                        errs.append(f".agent/hooks.json: '{hook_name}.{key}[{idx}].hooks[{h_idx}]' must be an object")
                        continue
                    if h.get("type") != "command":
                        errs.append(
                            f".agent/hooks.json: '{hook_name}.{key}[{idx}].hooks[{h_idx}]' type must be 'command'"
                        )
                        continue
                    cmd = str(h.get("command", "")).strip()
                    if not cmd:
                        errs.append(
                            f".agent/hooks.json: '{hook_name}.{key}[{idx}].hooks[{h_idx}]' has empty command"
                        )
                        continue
                    handler_count += 1
                    for m in _PY_SCRIPT_REF_RE.finditer(cmd):
                        rel_script = m.group(1).replace("\\", "/")
                        # hooks.json commands run with cwd = .agent/
                        cand_agent = (agent_dir / rel_script).resolve()
                        cand_root = (root / rel_script).resolve()
                        target = cand_agent if cand_agent.is_file() else cand_root
                        if not target.is_file():
                            errs.append(
                                f".agent/hooks.json: script {rel_script!r} in '{hook_name}.{key}' not found on disk"
                            )
                        else:
                            _compile_py(target, errs, f"hooks:{hook_name}")

    summary["hooks_handlers"] = handler_count


def _check_rules(root: Path, errs: list[str], summary: dict[str, Any]) -> str:
    rules_dir = root / ".agent" / "rules"
    if not rules_dir.is_dir():
        errs.append(".agent/rules directory missing")
        return ""

    rule_files = sorted(rules_dir.glob("*.md"))
    total_bytes = 0
    texts: list[str] = []
    for rf in rule_files:
        raw = rf.read_bytes()
        sz = len(raw)
        total_bytes += sz
        if sz > MAX_RULE_FILE_BYTES:
            errs.append(f"{rf.relative_to(root).as_posix()}: {sz} bytes > {MAX_RULE_FILE_BYTES} byte cap")
        texts.append(raw.decode("utf-8", errors="replace"))

    if total_bytes > MAX_RULES_TOTAL_BYTES:
        errs.append(f".agent/rules/*.md total {total_bytes} bytes > {MAX_RULES_TOTAL_BYTES} byte budget")

    if not (rules_dir / "harness-principles.md").is_file():
        errs.append(".agent/rules/harness-principles.md missing")

    summary["rules_count"] = len(rule_files)
    summary["rules_bytes"] = total_bytes
    return "\n\n".join(texts)


def _extract_frontmatter(text: str) -> str:
    m = re.match(r"^---\s*\n(.*?)\n---", text, re.S)
    return m.group(1) if m else ""


def _check_skills(root: Path, always_on_text: str, errs: list[str], summary: dict[str, Any]) -> None:
    skills_dir = root / ".agent" / "skills"
    if not skills_dir.is_dir():
        errs.append(".agent/skills directory missing")
        return

    harness_skill = skills_dir / "harness-loop" / "SKILL.md"
    if not harness_skill.is_file():
        errs.append(".agent/skills/harness-loop/SKILL.md missing")

    checked: list[str] = []
    for d in sorted(skills_dir.iterdir()):
        if not d.is_dir():
            continue
        name = d.name
        if name.startswith(PREEXISTING_SKILL_PREFIXES):
            continue
        skill_md = d / "SKILL.md"
        if not skill_md.is_file():
            errs.append(f".agent/skills/{name}/SKILL.md missing")
            continue

        checked.append(name)
        text = skill_md.read_text(encoding="utf-8", errors="replace")
        fm = _extract_frontmatter(text)
        if not fm:
            errs.append(f".agent/skills/{name}/SKILL.md missing YAML frontmatter")
            continue

        m_name = re.search(r"^name:\s*(\S+)\s*$", fm, re.M)
        if not m_name or m_name.group(1) != name:
            errs.append(
                f".agent/skills/{name}/SKILL.md frontmatter must declare 'name: {name}'"
            )
        if not re.search(r"^description:\s*\S+", fm, re.M):
            errs.append(
                f".agent/skills/{name}/SKILL.md frontmatter must declare a non-empty 'description:'"
            )
        if name not in always_on_text:
            errs.append(
                f"skill '{name}' is untriggered: name '{name}' does not appear verbatim in .agent/rules/*.md"
            )

        for m in _PY_SCRIPT_REF_RE.finditer(text):
            rel_script = m.group(1).replace("\\", "/")
            target = (root / rel_script).resolve()
            if not target.is_file():
                errs.append(f"skill '{name}' references missing script {rel_script!r}")
            else:
                _compile_py(target, errs, f"skill:{name}")

    summary["custom_skills_checked"] = checked


def _check_library(root: Path, errs: list[str], summary: dict[str, Any]) -> None:
    lib = ExperienceLibrary(root / ".agent" / "library")
    lib_errs = lib.validate_all()
    for e in lib_errs:
        errs.append(f"library: {e}")
    if not lib_errs:
        summary["library_domains"] = len(lib.domains())
        summary["library_entries"] = len(lib.all_entries())


def _check_production_sanity(root: Path, errs: list[str], summary: dict[str, Any]) -> None:
    checked_py = 0
    for rel in PRODUCTION_PY_FILES:
        p = root / rel
        if not p.is_file():
            errs.append(f"production file missing: {rel}")
            continue
        _compile_py(p, errs, f"prod:{rel}")
        checked_py += 1

    checked_terms = 0
    for rel in PRODUCTION_TERMINOLOGY_FILES:
        p = root / rel
        if not p.is_file():
            errs.append(f"production terminology file missing: {rel}")
            continue
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        cleaned = _strip_py_comments(lines) if p.suffix == ".py" else _strip_js_comments(lines)
        body = "\n".join(cleaned)
        for label, rx in FORBIDDEN_TERMS_RES:
            if rx.search(body):
                errs.append(f"production terminology in {rel}: {label}")
        checked_terms += 1

    summary["prod_py_checked"] = checked_py
    summary["prod_terminology_checked"] = checked_terms


def run_surface_check(
    root: Path | str = Path("."),
    *,
    check_production: bool = True,
) -> tuple[bool, list[str], dict[str, Any]]:
    """Run all Harness² surface checks against `root`."""
    root_path = Path(root).resolve()
    errs: list[str] = []
    summary: dict[str, Any] = {}

    _check_hooks(root_path, errs, summary)
    always_on = _check_rules(root_path, errs, summary)
    _check_skills(root_path, always_on, errs, summary)
    _check_library(root_path, errs, summary)
    if check_production:
        _check_production_sanity(root_path, errs, summary)

    return len(errs) == 0, errs, summary


def main(argv: list[str] | None = None) -> int:
    _safe_stdout()
    parser = argparse.ArgumentParser(description="Validate Harness² workspace surface")
    parser.add_argument("--root", default=".", help="Workspace root directory")
    parser.add_argument("--skip-production", action="store_true", help="Skip production file checks")
    args = parser.parse_args(argv)

    ok, errs, summary = run_surface_check(
        Path(args.root), check_production=not args.skip_production
    )
    if ok:
        print(
            "SURFACE CHECK OK | "
            f"hooks={summary.get('hooks_handlers', 0)} | "
            f"rules={summary.get('rules_count', 0)} ({summary.get('rules_bytes', 0)}B/{MAX_RULES_TOTAL_BYTES}B) | "
            f"skills={summary.get('custom_skills_checked', [])} | "
            f"library={summary.get('library_entries', 0)} entries ({summary.get('library_domains', 0)} domains) | "
            f"prod_py={summary.get('prod_py_checked', 0)} prod_terms={summary.get('prod_terminology_checked', 0)}"
        )
        return 0

    print("SURFACE CHECK FAILED:")
    for e in errs:
        print(f"  - {e}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
