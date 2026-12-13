# -*- coding: utf-8 -*-
"""Tool-loop guardrails for Antigravity (PreToolUse / PostToolUse).

Inspired by Harness² (`google-research/harness2`): deterministic checks in the
tool loop cost zero always-on context tokens and cannot be skipped by prose drift.

All CLI entrypoints are fail-open on malformed stdin JSON (emit `{}` and exit 0)
so hooks never deadlock agent execution.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

PORT_5175_RE = re.compile(r"(?<!\d)5175(?!\d)")

FORBIDDEN_TERMS_RES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("forbidden term 'Div v3.2' (use 'Divergencia')", re.compile(r"Div\s*v3\.2", re.I)),
    ("forbidden term 'GROSSA' (use 'FORTE'/'MEDIA'/'LEVE'/'MID')", re.compile(r"\bGROSSA\b")),
    ("forbidden term 'FINA' (use 'FORTE'/'MEDIA'/'LEVE'/'MID')", re.compile(r"\bFINA\b")),
    ("forbidden term 'ASG' (use 'Janela Fluxo')", re.compile(r"\bASG\b")),
)

ANTISLOP_RES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("anti-slop: backdrop-filter blur", re.compile(r"backdrop-?[fF]ilter\s*:\s*['\"]?\s*blur", re.I)),
    ("anti-slop: forbidden yellow #ffd600", re.compile(r"#ffd600\b", re.I)),
    ("anti-slop: animate-pulse", re.compile(r"\banimate-pulse\b")),
    ("anti-slop: canvas shadowBlur", re.compile(r"\bshadowBlur\b")),
    (
        "anti-slop: forbidden font-weight 700/800/900 (use 400/500/600)",
        re.compile(r"(?:font-weight|fontWeight)\s*:\s*['\"]?(?:700|800|900)\b"),
    ),
)

UI_EXTENSIONS = {".jsx", ".js", ".css", ".ts", ".tsx"}
CORE_TERMINOLOGY_FILES = {"core/confluence_narrator.py", "core/div_wall_signal.py"}


def _has_top_level_ps_chaining(cmd: str) -> str | None:
    """Detect `&&` or `||` at PowerShell top level (ignoring quotes and here-strings)."""
    n = len(cmd)
    i = 0
    in_sq = False
    in_dq = False
    in_here_sq = False
    in_here_dq = False

    while i < n:
        ch = cmd[i]
        nxt = cmd[i : i + 2]

        if in_here_sq:
            if ch == "\n" and cmd[i + 1 : i + 3] == "'@":
                in_here_sq = False
                i += 3
                continue
            if cmd.startswith("\r\n'@", i):
                in_here_sq = False
                i += 4
                continue
            i += 1
            continue

        if in_here_dq:
            if ch == "\n" and cmd[i + 1 : i + 3] == '"@':
                in_here_dq = False
                i += 3
                continue
            if cmd.startswith('\r\n"@', i):
                in_here_dq = False
                i += 4
                continue
            i += 1
            continue

        if in_sq:
            if nxt == "''":
                i += 2
                continue
            if ch == "'":
                in_sq = False
            i += 1
            continue

        if in_dq:
            if ch == "`" and i + 1 < n:
                i += 2
                continue
            if ch == "\\" and i + 1 < n and cmd[i + 1] == '"':
                i += 2
                continue
            if ch == '"':
                in_dq = False
            i += 1
            continue

        # Top level
        if nxt == "@'" and (i + 2 == n or cmd[i + 2] in "\r\n"):
            in_here_sq = True
            i += 2
            continue
        if nxt == '@"' and (i + 2 == n or cmd[i + 2] in "\r\n"):
            in_here_dq = True
            i += 2
            continue
        if ch == "'":
            in_sq = True
            i += 1
            continue
        if ch == '"':
            in_dq = True
            i += 1
            continue
        if nxt in ("&&", "||"):
            return nxt
        i += 1

    return None


def check_pre_tool(payload: dict[str, Any]) -> dict[str, Any]:
    """Inspect `run_command` tool calls before execution."""
    tool_call = payload.get("toolCall") or {}
    if not isinstance(tool_call, dict):
        return {}
    name = str(tool_call.get("name", ""))
    if name and name != "run_command":
        return {}

    args = tool_call.get("args") or {}
    if not isinstance(args, dict):
        return {}
    cmd = str(args.get("CommandLine") or "")
    if not cmd:
        return {}

    if PORT_5175_RE.search(cmd):
        return {
            "decision": "deny",
            "reason": "HARNESS GUARDRAIL (Regra de Ouro): Nunca interagir, encerrar ou reiniciar a porta 5175.",
        }

    bad_op = _has_top_level_ps_chaining(cmd)
    if bad_op:
        return {
            "decision": "deny",
            "reason": (
                f"HARNESS GUARDRAIL (PowerShell 5.1): Nao use '{bad_op}'. "
                "Use ';' seguido de 'if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }' ou pipe para Python."
            ),
        }

    return {}


def _strip_js_comments(lines: list[str]) -> list[str]:
    out: list[str] = []
    in_block = False
    for line in lines:
        s = line.lstrip()
        if in_block:
            if "*/" in s:
                in_block = False
            out.append("")
            continue
        if s.startswith("/*"):
            if "*/" not in s[2:]:
                in_block = True
            out.append("")
            continue
        if s.startswith("//") or s.startswith("*"):
            out.append("")
            continue
        out.append(line)
    return out


def _strip_py_comments(lines: list[str]) -> list[str]:
    return ["" if line.lstrip().startswith("#") else line for line in lines]


def check_file_violations(path: Path, text: str, root: Path | None = None) -> list[str]:
    """Return a list of deterministic violations for a saved file."""
    violations: list[str] = []
    norm = path.as_posix()
    if root is not None:
        try:
            norm = path.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            pass

    suffix = path.suffix.lower()
    if suffix == ".py":
        try:
            compile(text, str(path), "exec")
        except (SyntaxError, ValueError) as exc:
            lineno = getattr(exc, "lineno", "?")
            msg = getattr(exc, "msg", str(exc))
            violations.append(f"Python syntax error line {lineno}: {msg}")

    lines = text.splitlines()

    if ("regime-dashboard/src/" in norm or norm.startswith("regime-dashboard/src/")) and suffix in UI_EXTENSIONS:
        code_body = "\n".join(_strip_js_comments(lines))
        for label, rx in FORBIDDEN_TERMS_RES:
            if rx.search(code_body):
                violations.append(f"terminology: {label}")
        for label, rx in ANTISLOP_RES:
            if rx.search(code_body):
                violations.append(label)

    if any(norm.endswith(target) for target in CORE_TERMINOLOGY_FILES):
        code_body = "\n".join(_strip_py_comments(lines))
        for label, rx in FORBIDDEN_TERMS_RES:
            if rx.search(code_body):
                violations.append(f"terminology: {label}")

    return violations


def check_post_tool(payload: dict[str, Any], *, root: Path | None = None) -> dict[str, Any]:
    """Inspect `edit_file` / `write_file` results after write."""
    tool_call = payload.get("toolCall") or {}
    if not isinstance(tool_call, dict):
        return {}
    args = tool_call.get("args") or {}
    if not isinstance(args, dict):
        return {}
    raw_path = str(args.get("Path") or "").strip()
    if not raw_path:
        return {}

    p = Path(raw_path)
    if not p.is_file():
        return {}

    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}

    base_root = root
    if base_root is None:
        wps = payload.get("workspacePaths") or []
        if isinstance(wps, list) and wps:
            base_root = Path(str(wps[0]))
        elif payload.get("cwd"):
            base_root = Path(str(payload["cwd"]))

    violations = check_file_violations(p, text, root=base_root)
    if not violations:
        return {}

    detail = "\n".join(f"- {v}" for v in violations)
    return {
        "overwriteResult": (
            f"Edit applied to {p.name}, BUT HARNESS GUARDRAIL DETECTED VIOLATIONS:\n"
            f"{detail}\n"
            f"Fix immediately before proceeding."
        )
    }


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    mode = args[0] if args else ""
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            payload = {}
    except Exception:
        print("{}")
        return 0

    try:
        if mode == "pre-tool":
            out = check_pre_tool(payload)
        elif mode == "post-tool":
            out = check_post_tool(payload)
        else:
            out = {}
    except Exception:
        out = {}

    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
