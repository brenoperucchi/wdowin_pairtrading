# -*- coding: utf-8 -*-
"""Persistent per-domain Experience Library inspired by Harness².

Layout:
    <root>/INDEX.md
    <root>/<domain>/INDEX.md
    <root>/<domain>/entries/<entry_id>/EXPERIENCE.md

Every entry stores structured edits (`helped | hurt | no_observed_effect | confounded`)
and a transferable lesson (`cue`, `lesson`, `evidence`, `confidence`, `scope`) with
anti-poisoning validation (blocks `high` confidence when all edits are `confounded`,
and blocks evaluation/grader leak terms).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

DEFAULT_ROOT = Path(".agent/library")
VALID_VERDICTS = ("helped", "hurt", "no_observed_effect", "confounded")
VALID_CONFIDENCE = ("high", "medium", "low")
VALID_SCOPE = ("workspace_fact", "procedure")
LEAK_TERMS = ("answer key", "grading rubric", "grader expects")

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


def _safe_stdout() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _norm_slug(value: str, label: str) -> str:
    s = re.sub(r"\s+", "-", str(value).strip().lower())
    if not _SLUG_RE.match(s):
        raise ValueError(f"Invalid {label} slug {value!r}; expected [a-z0-9][a-z0-9_-]*")
    return s


def _clean_line(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def assert_no_leak_terms(text: str) -> None:
    low = text.lower()
    for term in LEAK_TERMS:
        if term in low:
            raise ValueError(f"Forbidden leak term {term!r} found in library content")


def has_experience(
    exp: dict | None,
    edits: Sequence[dict] | None = None,
) -> tuple[bool, str]:
    """Validate structured experience payload and enforce anti-confounding guard."""
    if not isinstance(exp, dict):
        return False, "experience must be a dict"
    for req in ("cue", "lesson", "evidence"):
        val = exp.get(req)
        if not isinstance(val, str) or not val.strip():
            return False, f"missing or empty required field '{req}'"
    conf = str(exp.get("confidence", "")).strip().lower()
    if conf not in VALID_CONFIDENCE:
        return False, f"invalid confidence {conf!r}; expected one of {VALID_CONFIDENCE}"
    scope = str(exp.get("scope", "")).strip().lower()
    if scope not in VALID_SCOPE:
        return False, f"invalid scope {scope!r}; expected one of {VALID_SCOPE}"

    if edits is not None:
        if not isinstance(edits, Sequence) or len(edits) == 0:
            return False, "edits must be a non-empty list"
        verdicts: list[str] = []
        for idx, ed in enumerate(edits):
            if not isinstance(ed, dict):
                return False, f"edit[{idx}] must be a dict"
            for req_ed in ("component", "change", "observed", "verdict"):
                if not str(ed.get(req_ed, "")).strip():
                    return False, f"edit[{idx}] missing '{req_ed}'"
            v = str(ed["verdict"]).strip().lower()
            if v not in VALID_VERDICTS:
                return False, f"edit[{idx}] invalid verdict {v!r}; expected {VALID_VERDICTS}"
            verdicts.append(v)
        if conf == "high" and verdicts and all(v == "confounded" for v in verdicts):
            return False, "anti-poisoning: confidence='high' is forbidden when all edits are 'confounded'"

    return True, ""


def _predominant_verdict(edits: Sequence[dict]) -> str:
    verdicts = [str(e.get("verdict", "")).strip().lower() for e in edits if e.get("verdict")]
    for priority in ("hurt", "helped", "no_observed_effect", "confounded"):
        if priority in verdicts:
            return priority
    return verdicts[0] if verdicts else "confounded"


@dataclass
class ParsedEntry:
    domain: str
    entry_id: str
    title: str
    tags: list[str]
    verdict: str
    edits: list[dict]
    experience: dict
    path: Path


def parse_experience_md(path: Path, domain: str, entry_id: str) -> ParsedEntry:
    """Parse an `EXPERIENCE.md` file back into structured fields."""
    text = path.read_text(encoding="utf-8")
    assert_no_leak_terms(text)

    title_m = re.search(r"^#\s+(.+)$", text, re.M)
    title = title_m.group(1).strip() if title_m else entry_id

    tags_m = re.search(r"^-\s*tags:\s*(.*)$", text, re.M)
    tags = [t.strip() for t in tags_m.group(1).split(",") if t.strip()] if tags_m else []

    verdict_m = re.search(r"^-\s*verdict:\s*`?([a-z_]+)`?\s*$", text, re.M)
    verdict = verdict_m.group(1).strip() if verdict_m else ""

    edits: list[dict] = []
    edits_sec = re.search(r"^##\s+What each edit did\s*\n(.*?)(?=^##\s+|\Z)", text, re.M | re.S)
    if edits_sec:
        blocks = re.split(r"(?=^-\s*component:\s*)", edits_sec.group(1).strip(), flags=re.M)
        for blk in blocks:
            blk = blk.strip()
            if not blk:
                continue
            ed: dict[str, str] = {}
            for key in ("component", "change", "observed", "verdict"):
                m = re.search(rf"^[-\s]*{key}:\s*(.+)$", blk, re.M)
                if m:
                    ed[key] = m.group(1).strip()
            if ed:
                edits.append(ed)

    exp: dict[str, str] = {}
    exp_sec = re.search(r"^##\s+Transferable lesson\s*\n(.*?)(?=^##\s+|\Z)", text, re.M | re.S)
    if exp_sec:
        for key in ("cue", "lesson", "evidence", "confidence", "scope"):
            m = re.search(rf"^-\s*\*\*{key}\*\*:\s*(.+)$", exp_sec.group(1), re.M)
            if m:
                exp[key] = m.group(1).strip()

    if not verdict and edits:
        verdict = _predominant_verdict(edits)

    return ParsedEntry(
        domain=domain,
        entry_id=entry_id,
        title=title,
        tags=tags,
        verdict=verdict,
        edits=edits,
        experience=exp,
        path=path,
    )


class ExperienceLibrary:
    """Manage per-domain experience directories and synchronized indexes."""

    def __init__(self, root: Path | str = DEFAULT_ROOT) -> None:
        self.root = Path(root)

    def domains(self) -> list[str]:
        if not self.root.is_dir():
            return []
        return sorted(
            p.name
            for p in self.root.iterdir()
            if p.is_dir() and (p / "entries").is_dir()
        )

    def entry_path(self, domain: str, entry_id: str) -> Path:
        d = _norm_slug(domain, "domain")
        eid = _norm_slug(entry_id, "entry_id")
        return self.root / d / "entries" / eid / "EXPERIENCE.md"

    def entries(self, domain: str) -> list[ParsedEntry]:
        d = _norm_slug(domain, "domain")
        entries_dir = self.root / d / "entries"
        if not entries_dir.is_dir():
            return []
        out: list[ParsedEntry] = []
        for p in sorted(entries_dir.iterdir()):
            if not p.is_dir():
                continue
            exp_file = p / "EXPERIENCE.md"
            if exp_file.is_file():
                out.append(parse_experience_md(exp_file, d, p.name))
        return out

    def all_entries(self) -> list[ParsedEntry]:
        out: list[ParsedEntry] = []
        for d in self.domains():
            out.extend(self.entries(d))
        return out

    def add_entry(
        self,
        domain: str,
        entry_id: str,
        title: str,
        edits: Sequence[dict],
        experience: dict,
        tags: Iterable[str] = (),
    ) -> Path:
        d = _norm_slug(domain, "domain")
        eid = _norm_slug(entry_id, "entry_id")
        clean_title = _clean_line(title)
        if not clean_title:
            raise ValueError("title must not be empty")

        ok, err = has_experience(experience, edits)
        if not ok:
            raise ValueError(err)

        clean_tags = [_clean_line(t) for t in tags if _clean_line(t)]
        verdict = _predominant_verdict(edits)

        lines = [
            f"# {clean_title}",
            "",
            f"- id: `{eid}`",
            f"- domain: `{d}`",
            f"- tags: {', '.join(clean_tags) if clean_tags else 'none'}",
            f"- verdict: `{verdict}`",
            "",
            "## What each edit did",
        ]
        for ed in edits:
            lines.extend(
                [
                    f"- component: {_clean_line(ed['component'])}",
                    f"  change: {_clean_line(ed['change'])}",
                    f"  observed: {_clean_line(ed['observed'])}",
                    f"  verdict: {str(ed['verdict']).strip().lower()}",
                ]
            )
        lines.extend(
            [
                "",
                "## Transferable lesson",
                f"- **cue**: {_clean_line(experience['cue'])}",
                f"- **lesson**: {_clean_line(experience['lesson'])}",
                f"- **evidence**: {_clean_line(experience['evidence'])}",
                f"- **confidence**: {str(experience['confidence']).strip().lower()}",
                f"- **scope**: {str(experience['scope']).strip().lower()}",
                "",
            ]
        )

        body = "\n".join(lines)
        assert_no_leak_terms(body)

        dest = self.entry_path(d, eid)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(body, encoding="utf-8")

        self.rebuild_index(d)
        self.rebuild_master_index()
        return dest

    def render_domain_index(self, domain: str) -> str:
        d = _norm_slug(domain, "domain")
        items = self.entries(d)
        rows = [
            f"# Experience Library — {d}",
            "",
            "Generated from disk by `scripts/harness_library.py`. Read `cue` and `lesson` before repeating work in this domain.",
            "",
        ]
        if not items:
            rows.append("_(empty domain)_")
            rows.append("")
            return "\n".join(rows)

        rows.extend(
            [
                "| Entry | Verdict | Confidence | Scope | Cue |",
                "|---|---|---|---|---|",
            ]
        )
        for item in items:
            cue = item.experience.get("cue", "").replace("|", "/")
            conf = item.experience.get("confidence", "?")
            scope = item.experience.get("scope", "?")
            rel = f"./entries/{item.entry_id}/EXPERIENCE.md"
            rows.append(
                f"| [{item.title}]({rel}) (`{item.entry_id}`) | `{item.verdict}` | `{conf}` | `{scope}` | {cue} |"
            )
        rows.append("")
        return "\n".join(rows)

    def rebuild_index(self, domain: str) -> Path:
        d = _norm_slug(domain, "domain")
        dom_dir = self.root / d
        dom_dir.mkdir(parents=True, exist_ok=True)
        idx = dom_dir / "INDEX.md"
        idx.write_text(self.render_domain_index(d), encoding="utf-8")
        return idx

    def render_master_index(self) -> str:
        doms = self.domains()
        total = 0
        rows = [
            "# Workspace Experience Library (Harness²)",
            "",
            "Persistent cross-session lessons distilled from verified executions (`helped | hurt | no_observed_effect | confounded`).",
            "",
        ]
        if not doms:
            rows.append("_(library is empty)_")
            rows.append("")
            return "\n".join(rows)

        rows.extend(
            [
                "## Domains",
                "",
                "| Domain | Entries | Index |",
                "|---|---:|---|",
            ]
        )
        all_items: list[ParsedEntry] = []
        for d in doms:
            ents = self.entries(d)
            total += len(ents)
            all_items.extend(ents)
            rows.append(f"| `{d}` | {len(ents)} | [{d}/INDEX.md](./{d}/INDEX.md) |")

        rows.extend(["", f"**Total entries**: {total}", "", "## Entries Summary", ""])
        for item in all_items:
            lesson = item.experience.get("lesson", "")
            rel = f"./{item.domain}/entries/{item.entry_id}/EXPERIENCE.md"
            rows.append(
                f"- **[{item.domain}/{item.entry_id}]({rel})** (`{item.verdict}`, `{item.experience.get('confidence', '?')}`): {lesson}"
            )
        rows.append("")
        return "\n".join(rows)

    def rebuild_master_index(self) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        idx = self.root / "INDEX.md"
        idx.write_text(self.render_master_index(), encoding="utf-8")
        return idx

    def rebuild_all(self) -> list[Path]:
        written: list[Path] = []
        for d in self.domains():
            written.append(self.rebuild_index(d))
        written.append(self.rebuild_master_index())
        return written

    def validate_all(self) -> list[str]:
        """Validate every domain, entry, anti-poisoning rule, and index sync."""
        errs: list[str] = []
        if not self.root.is_dir():
            return [f"library root missing: {self.root}"]

        doms = self.domains()
        if not doms:
            errs.append(f"no domain directories with entries found in {self.root}")
            return errs

        for d in doms:
            entries_dir = self.root / d / "entries"
            entry_dirs = [p for p in sorted(entries_dir.iterdir()) if p.is_dir()]
            if not entry_dirs:
                errs.append(f"domain '{d}' has empty entries/")
                continue
            for ed_dir in entry_dirs:
                exp_file = ed_dir / "EXPERIENCE.md"
                if not exp_file.is_file():
                    errs.append(f"{d}/entries/{ed_dir.name}: missing EXPERIENCE.md")
                    continue
                try:
                    parsed = parse_experience_md(exp_file, d, ed_dir.name)
                except Exception as exc:
                    errs.append(f"{d}/entries/{ed_dir.name}: parse/leak error: {exc}")
                    continue
                ok, reason = has_experience(parsed.experience, parsed.edits)
                if not ok:
                    errs.append(f"{d}/entries/{ed_dir.name}: {reason}")

            dom_idx = self.root / d / "INDEX.md"
            if not dom_idx.is_file():
                errs.append(f"{d}/INDEX.md missing")
            else:
                expected_dom = self.render_domain_index(d)
                actual_dom = dom_idx.read_text(encoding="utf-8")
                if actual_dom != expected_dom:
                    errs.append(f"{d}/INDEX.md out of sync with disk (run rebuild)")

        master_idx = self.root / "INDEX.md"
        if not master_idx.is_file():
            errs.append("INDEX.md missing at library root")
        else:
            expected_master = self.render_master_index()
            actual_master = master_idx.read_text(encoding="utf-8")
            if actual_master != expected_master:
                errs.append("root INDEX.md out of sync with disk (run rebuild)")

        return errs

    def search(self, query: str) -> list[dict]:
        q = query.strip().lower()
        hits: list[dict] = []
        for item in self.all_entries():
            haystack = " ".join(
                [
                    item.domain,
                    item.entry_id,
                    item.title,
                    " ".join(item.tags),
                    item.experience.get("cue", ""),
                    item.experience.get("lesson", ""),
                    item.experience.get("evidence", ""),
                ]
            ).lower()
            if not q or q in haystack:
                hits.append(
                    {
                        "domain": item.domain,
                        "id": item.entry_id,
                        "title": item.title,
                        "verdict": item.verdict,
                        "confidence": item.experience.get("confidence", ""),
                        "scope": item.experience.get("scope", ""),
                        "cue": item.experience.get("cue", ""),
                        "lesson": item.experience.get("lesson", ""),
                        "path": item.path.as_posix(),
                    }
                )
        return hits


def main(argv: list[str] | None = None) -> int:
    _safe_stdout()
    parser = argparse.ArgumentParser(description="Harness² Experience Library manager")
    parser.add_argument("--root", default=str(DEFAULT_ROOT), help="Library root directory")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("rebuild", help="Rebuild domain and root INDEX.md files from disk")
    sub.add_parser("validate", help="Validate all entries and index consistency")

    p_list = sub.add_parser("list", help="List entries")
    p_list.add_argument("--domain", default="")

    p_search = sub.add_parser("search", help="Search entries by keyword")
    p_search.add_argument("query")

    p_add = sub.add_parser("add", help="Add or update an experience entry")
    p_add.add_argument("--domain", required=True)
    p_add.add_argument("--id", required=True)
    p_add.add_argument("--title", required=True)
    p_add.add_argument("--cue", required=True)
    p_add.add_argument("--lesson", required=True)
    p_add.add_argument("--evidence", required=True)
    p_add.add_argument("--confidence", required=True, choices=VALID_CONFIDENCE)
    p_add.add_argument("--scope", required=True, choices=VALID_SCOPE)
    p_add.add_argument("--edit-json", required=True, help="JSON list of edit dicts (or single edit dict)")
    p_add.add_argument("--tags", default="", help="Comma-separated tags")

    args = parser.parse_args(argv)
    lib = ExperienceLibrary(args.root)

    if args.cmd == "rebuild":
        written = lib.rebuild_all()
        print(f"Rebuilt {len(written)} index file(s).")
        return 0

    if args.cmd == "validate":
        errs = lib.validate_all()
        if errs:
            for e in errs:
                print(f"ERROR: {e}")
            return 1
        doms = lib.domains()
        entries = lib.all_entries()
        print(f"OK: {len(entries)} valid entries across {len(doms)} domains ({', '.join(doms)}).")
        return 0

    if args.cmd == "list":
        items = lib.entries(args.domain) if args.domain else lib.all_entries()
        for item in items:
            print(f"[{item.domain}/{item.entry_id}] verdict={item.verdict} conf={item.experience.get('confidence')} :: {item.title}")
        print(f"Total: {len(items)}")
        return 0

    if args.cmd == "search":
        hits = lib.search(args.query)
        for h in hits:
            print(f"[{h['domain']}/{h['id']}] ({h['verdict']}, {h['confidence']}) {h['title']}")
            print(f"  cue:    {h['cue']}")
            print(f"  lesson: {h['lesson']}")
        print(f"Matches: {len(hits)}")
        return 0

    if args.cmd == "add":
        raw_edits = json.loads(args.edit_json)
        edits = [raw_edits] if isinstance(raw_edits, dict) else list(raw_edits)
        tags = [t.strip() for t in args.tags.split(",") if t.strip()]
        exp = {
            "cue": args.cue,
            "lesson": args.lesson,
            "evidence": args.evidence,
            "confidence": args.confidence,
            "scope": args.scope,
        }
        out_path = lib.add_entry(args.domain, args.id, args.title, edits, exp, tags=tags)
        print(f"Saved entry: {out_path.as_posix()}")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
