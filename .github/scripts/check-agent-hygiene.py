#!/usr/bin/env python3
"""Repository agent-instruction and GitHub Actions hygiene checker.

Pure Python standard library; zero external dependencies.
Validates per-repo AGENTS.md hygiene, single-instruction-file discipline,
vendored skill cleanliness, and GitHub Actions SHA pinning.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

PLACEHOLDER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("purpose placeholder", re.compile(r"<one line:\s*purpose>", re.IGNORECASE)),
    ("owner placeholder", re.compile(r"<product owner>", re.IGNORECASE)),
    ("lifecycle placeholder", re.compile(r"<experimental\|production\|deprecated>", re.IGNORECASE)),
    ("command placeholder", re.compile(r":\s*`?<command>`?\s*$", re.IGNORECASE | re.MULTILINE)),
    ("repo-name placeholder", re.compile(r"<repo-name>", re.IGNORECASE)),
    ("doc placeholder", re.compile(r"<current-state\s+doc>", re.IGNORECASE)),
)

AUTHORITY_CONTRADICTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "self-merge ban",
        re.compile(r"\bnever\s+merge\s+your\s+own\s+pr\b", re.IGNORECASE),
    ),
    (
        "send_only self-authorship rule",
        re.compile(r"self-authorship\s+is\s+send_only", re.IGNORECASE),
    ),
    (
        "third-identity prod merge rule",
        re.compile(r"prod\s+needs\s+a\s+third\s+identity", re.IGNORECASE),
    ),
    (
        "separate human merger requirement",
        re.compile(r"(?:a\s+)?different\s+human\s+must\s+merge", re.IGNORECASE),
    ),
)

DEPRECATED_MODEL_LOCK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("claude-3 model lock", re.compile(r"\bclaude-3(?:[.-][a-z0-9-]+)?\b", re.IGNORECASE)),
    ("gpt-4o model lock", re.compile(r"\bgpt-4o(?:-[a-z0-9-]+)?\b", re.IGNORECASE)),
    ("gemini-2.5 model lock", re.compile(r"\bgemini[- ]2\.5(?:[- ][a-z0-9-]+)?\b", re.IGNORECASE)),
    ("gemini-3 model lock", re.compile(r"\bgemini[- ]3(?:\.\d+)?(?:[- ][a-z0-9-]+)?\b", re.IGNORECASE)),
)

FULL_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
DOCKER_DIGEST_RE = re.compile(r"^docker://.+@sha256:[0-9a-f]{64}$")
USES_LINE_RE = re.compile(r"^\s*(?:-\s*)?uses:\s*(.+?)\s*$")
BLOCK_SCALAR_START_RE = re.compile(r"^(\s*(?:-\s*)?)[A-Za-z0-9_.-]+:\s*[|>][0-9+-]*\s*(?:#.*)?$")
TOP_LEVEL_PERMISSIONS_RE = re.compile(r"^permissions\s*:(.*)$", re.MULTILINE)
H1_RE = re.compile(r"^#\s+(.+?)\s*$")


@dataclass(frozen=True)
class Finding:
    code: str
    path: str
    detail: str
    line: int | None = None


def _clean_yaml_scalar(raw: str) -> str:
    val = raw.strip()
    if len(val) >= 2 and val[0] in ("'", '"') and val[0] in val[1:]:
        end = val.index(val[0], 1)
        return val[1:end].strip()
    hash_idx = val.find(" #")
    if hash_idx != -1:
        val = val[:hash_idx]
    return val.strip()


def _extract_heading_repo_name(heading: str) -> str | None:
    """Extract an explicit repo slug from '# AGENTS.md — <name>' or '# <name> — ...'."""
    h = heading.strip()
    m = re.match(r"^AGENTS\.md\s*[—–:\-]\s*([A-Za-z0-9._-]+)(?:\s|$)", h, re.IGNORECASE)
    if m:
        return m.group(1)
    m = re.match(r"^([A-Za-z0-9._-]+)\s+[—–\-]\s+", h)
    if m and m.group(1).lower() not in ("agents", "agents.md", "agent"):
        return m.group(1)
    return None


def _list_tracked_under(repo_dir: Path, subdir: str) -> list[str]:
    target = repo_dir / subdir
    if not target.exists():
        return []
    if (repo_dir / ".git").exists():
        proc = subprocess.run(
            ["git", "-C", str(repo_dir), "ls-files", "-z", "--", subdir],
            capture_output=True,
            check=False,
        )
        if proc.returncode == 0:
            return [
                p.decode("utf-8", errors="surrogateescape")
                for p in proc.stdout.split(b"\0")
                if p
            ]
    found: list[str] = []
    for root, _dirs, files in os.walk(target):
        for fname in files:
            rel = (Path(root) / fname).relative_to(repo_dir).as_posix()
            found.append(rel)
    return found


def _iter_workflow_uses(text: str) -> list[tuple[int, str]]:
    """Return (lineno, uses_value) outside YAML block scalars."""
    results: list[tuple[int, str]] = []
    in_block = False
    block_indent = 0
    for lineno, line in enumerate(text.splitlines(), start=1):
        stripped = line.lstrip()
        indent = len(line) - len(stripped)
        if in_block:
            if stripped == "" or indent > block_indent:
                continue
            in_block = False
        if not stripped or stripped.startswith("#"):
            continue
        bm = BLOCK_SCALAR_START_RE.match(line)
        if bm:
            in_block = True
            block_indent = len(bm.group(1))
            continue
        m = USES_LINE_RE.match(line)
        if m:
            results.append((lineno, _clean_yaml_scalar(m.group(1))))
    return results


def _validate_claude_symlink(repo_dir: Path, claude_path: Path, agents_path: Path) -> Finding | None:
    if os.path.isabs(os.readlink(claude_path)):
        return Finding(
            code="claude_md_bad_symlink",
            path="CLAUDE.md",
            detail="CLAUDE.md symlink must be relative (AGENTS.md), not absolute",
        )
    if not agents_path.exists():
        return Finding(
            code="claude_md_bad_symlink",
            path="CLAUDE.md",
            detail="CLAUDE.md is a symlink but root AGENTS.md does not exist",
        )
    if not claude_path.exists():
        return Finding(
            code="claude_md_bad_symlink",
            path="CLAUDE.md",
            detail="CLAUDE.md is a broken/dangling symlink",
        )
    repo_root = repo_dir.resolve()
    resolved_target = claude_path.resolve()
    resolved_agents = agents_path.resolve()
    if repo_root not in resolved_target.parents:
        return Finding(
            code="claude_md_bad_symlink",
            path="CLAUDE.md",
            detail="CLAUDE.md symlink points outside the repository",
        )
    if resolved_target != resolved_agents:
        return Finding(
            code="claude_md_bad_symlink",
            path="CLAUDE.md",
            detail="CLAUDE.md symlink must point to root AGENTS.md",
        )
    return None


def check_repo(
    repo_dir: Path,
    *,
    repo_name: str | None = None,
    max_lines: int = 100,
    require_agents_md: bool = True,
    check_action_pins: bool = True,
) -> list[Finding]:
    findings: list[Finding] = []
    agents_path = repo_dir / "AGENTS.md"
    claude_path = repo_dir / "CLAUDE.md"

    if agents_path.exists():
        agents_text = agents_path.read_text(encoding="utf-8", errors="replace")
        lines = agents_text.splitlines()
        if len(lines) > max_lines:
            findings.append(
                Finding(
                    code="agents_oversize",
                    path="AGENTS.md",
                    detail=f"AGENTS.md has {len(lines)} lines (limit: {max_lines})",
                )
            )
        for label, pat in PLACEHOLDER_PATTERNS:
            if pat.search(agents_text):
                findings.append(
                    Finding(
                        code="agents_placeholder",
                        path="AGENTS.md",
                        detail=f"AGENTS.md contains unfilled {label}",
                    )
                )
        if repo_name:
            for lineno, line in enumerate(lines, start=1):
                m = H1_RE.match(line)
                if m:
                    declared = _extract_heading_repo_name(m.group(1))
                    if declared and declared.lower() != repo_name.lower():
                        findings.append(
                            Finding(
                                code="agents_title_mismatch",
                                path="AGENTS.md",
                                line=lineno,
                                detail=(
                                    f"H1 heading names '{declared}', expected '{repo_name}'"
                                ),
                            )
                        )
                    break
        for label, pat in AUTHORITY_CONTRADICTION_PATTERNS:
            if pat.search(agents_text):
                findings.append(
                    Finding(
                        code="release_authority_contradiction",
                        path="AGENTS.md",
                        detail=f"AGENTS.md contains retired release rule ({label})",
                    )
                )
        for label, pat in DEPRECATED_MODEL_LOCK_PATTERNS:
            if pat.search(agents_text):
                findings.append(
                    Finding(
                        code="deprecated_model_lock",
                        path="AGENTS.md",
                        detail=f"AGENTS.md hardcodes legacy model reference ({label})",
                    )
                )
    elif require_agents_md:
        findings.append(
            Finding(
                code="agents_missing",
                path="AGENTS.md",
                detail="Repository is missing root AGENTS.md",
            )
        )

    if claude_path.is_symlink():
        bad = _validate_claude_symlink(repo_dir, claude_path, agents_path)
        if bad is not None:
            findings.append(bad)
    elif claude_path.exists():
        if agents_path.exists():
            findings.append(
                Finding(
                    code="claude_md_duplicate",
                    path="CLAUDE.md",
                    detail="Non-symlink CLAUDE.md duplicates AGENTS.md",
                )
            )
        claude_text = claude_path.read_text(encoding="utf-8", errors="replace")
        for label, pat in AUTHORITY_CONTRADICTION_PATTERNS:
            if pat.search(claude_text):
                findings.append(
                    Finding(
                        code="release_authority_contradiction",
                        path="CLAUDE.md",
                        detail=f"CLAUDE.md contains retired release rule ({label})",
                    )
                )
        for label, pat in DEPRECATED_MODEL_LOCK_PATTERNS:
            if pat.search(claude_text):
                findings.append(
                    Finding(
                        code="deprecated_model_lock",
                        path="CLAUDE.md",
                        detail=f"CLAUDE.md hardcodes legacy model reference ({label})",
                    )
                )

    agents_tracked = _list_tracked_under(repo_dir, ".agents")
    claude_tracked = _list_tracked_under(repo_dir, ".claude")
    agents_skill_dirs = {
        Path(p).parts[2]
        for p in agents_tracked
        if len(Path(p).parts) >= 4 and Path(p).parts[1] == "skills"
    }
    claude_skill_dirs = {
        Path(p).parts[2]
        for p in claude_tracked
        if len(Path(p).parts) >= 4 and Path(p).parts[1] == "skills"
    }
    overlap = sorted(agents_skill_dirs & claude_skill_dirs)
    if overlap:
        findings.append(
            Finding(
                code="duplicate_vendored_skills",
                path=".agents/skills",
                detail=(
                    f"Committed skill directories duplicated across .agents/skills and "
                    f".claude/skills: {', '.join(overlap)}"
                ),
            )
        )
    if len(agents_tracked) > 10:
        findings.append(
            Finding(
                code="excessive_vendored_agent_files",
                path=".agents",
                detail=f"{len(agents_tracked)} committed files under .agents/ (limit: 10)",
            )
        )
    if len(claude_tracked) > 10:
        findings.append(
            Finding(
                code="excessive_vendored_agent_files",
                path=".claude",
                detail=f"{len(claude_tracked)} committed files under .claude/ (limit: 10)",
            )
        )

    if check_action_pins:
        wf_dir = repo_dir / ".github" / "workflows"
        if wf_dir.is_dir():
            for wf in sorted(wf_dir.iterdir()):
                if not wf.is_file() or wf.suffix.lower() not in (".yml", ".yaml"):
                    continue
                rel_wf = wf.relative_to(repo_dir).as_posix()
                text = wf.read_text(encoding="utf-8", errors="replace")
                perm_match = TOP_LEVEL_PERMISSIONS_RE.search(text)
                if not perm_match:
                    findings.append(
                        Finding(
                            code="workflow_missing_permissions",
                            path=rel_wf,
                            detail="Workflow lacks a top-level permissions: block",
                        )
                    )
                elif _clean_yaml_scalar(perm_match.group(1)).lower() == "write-all":
                    findings.append(
                        Finding(
                            code="workflow_broad_permissions",
                            path=rel_wf,
                            detail="Workflow sets overly broad permissions: write-all",
                        )
                    )
                for lineno, ref_val in _iter_workflow_uses(text):
                    if ref_val.startswith("./"):
                        continue
                    if ref_val.startswith("docker://"):
                        if not DOCKER_DIGEST_RE.match(ref_val):
                            findings.append(
                                Finding(
                                    code="unpinned_workflow_action",
                                    path=rel_wf,
                                    line=lineno,
                                    detail=f"Docker action not pinned by sha256 digest: {ref_val}",
                                )
                            )
                        continue
                    if "@" not in ref_val:
                        findings.append(
                            Finding(
                                code="unpinned_workflow_action",
                                path=rel_wf,
                                line=lineno,
                                detail=f"Action missing commit SHA pin: {ref_val}",
                            )
                        )
                        continue
                    ref = ref_val.rsplit("@", 1)[1]
                    if not FULL_SHA_RE.match(ref):
                        findings.append(
                            Finding(
                                code="unpinned_workflow_action",
                                path=rel_wf,
                                line=lineno,
                                detail=f"Action not pinned to 40-hex commit SHA: {ref_val}",
                            )
                        )

    return findings


def run_self_test() -> int:
    with tempfile.TemporaryDirectory(prefix="agent-hygiene-selftest-") as tmp:
        root = Path(tmp)
        clean = root / "clean-repo"
        clean.mkdir()
        (clean / "AGENTS.md").write_text(
            "# AGENTS.md — clean-repo\n\n- (2026-12-31) Run `heavy-gate --cpu -- <command>`.\n",
            encoding="utf-8",
        )
        clean_findings = check_repo(clean, repo_name="clean-repo")
        if clean_findings:
            print(f"self-test failed: clean repo reported {clean_findings}", file=sys.stderr)
            return 1

        broken = root / "broken-repo"
        (broken / ".github" / "workflows").mkdir(parents=True)
        (broken / "AGENTS.md").write_text(
            "# AGENTS.md — wrong-name\n<one line: purpose>\nUse gpt-4o.\nNever merge your own PR.\n",
            encoding="utf-8",
        )
        (broken / "CLAUDE.md").write_text("# duplicate\n", encoding="utf-8")
        (broken / ".github" / "workflows" / "ci.yml").write_text(
            "name: ci\non: push\njobs:\n  t:\n    runs-on: ubuntu-latest\n    steps:\n      - uses: actions/checkout@v4\n",
            encoding="utf-8",
        )
        codes = {f.code for f in check_repo(broken, repo_name="broken-repo")}
        expected = {
            "agents_placeholder",
            "agents_title_mismatch",
            "release_authority_contradiction",
            "deprecated_model_lock",
            "claude_md_duplicate",
            "workflow_missing_permissions",
            "unpinned_workflow_action",
        }
        missing = expected - codes
        if missing:
            print(f"self-test failed: missing expected codes {sorted(missing)}", file=sys.stderr)
            return 1
    print("agent-hygiene self-test passed")
    return 0


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Check repository AGENTS.md and workflow hygiene.")
    parser.add_argument("--repo-dir", default=".", help="Path to repository root")
    parser.add_argument("--repo-name", default="", help="Expected repository name")
    parser.add_argument("--max-lines", type=int, default=100, help="Max allowed AGENTS.md lines")
    parser.add_argument(
        "--require-agents-md",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Require root AGENTS.md to exist",
    )
    parser.add_argument(
        "--check-action-pins",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Check workflow SHA pinning and top-level permissions",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    parser.add_argument("--self-test", action="store_true", help="Run built-in fail-closed self-test")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if args.self_test:
        return run_self_test()

    repo_dir = Path(args.repo_dir).resolve()
    if not repo_dir.is_dir():
        print(f"Repository directory not found: {repo_dir}", file=sys.stderr)
        return 2

    findings = check_repo(
        repo_dir,
        repo_name=args.repo_name or None,
        max_lines=args.max_lines,
        require_agents_md=args.require_agents_md,
        check_action_pins=args.check_action_pins,
    )
    if args.json:
        print(json.dumps({"ok": len(findings) == 0, "findings": [asdict(f) for f in findings]}, indent=2))
    else:
        if not findings:
            print("agent-hygiene: OK")
        else:
            for f in findings:
                loc = f"file={f.path},line={f.line}" if f.line is not None else f"file={f.path}"
                print(f"::error {loc},title={f.code}::{f.detail}")
            print(f"agent-hygiene: {len(findings)} finding(s)", file=sys.stderr)
    return 0 if not findings else 1


if __name__ == "__main__":
    raise SystemExit(main())
