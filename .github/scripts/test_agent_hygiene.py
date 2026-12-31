"""Tests for .github/scripts/check-agent-hygiene.py."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

SCRIPT_PATH = Path(__file__).resolve().parent / "check-agent-hygiene.py"
SPEC = importlib.util.spec_from_file_location("check_agent_hygiene", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
MOD = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MOD
SPEC.loader.exec_module(MOD)


def _write_clean_repo(root: Path, name: str = "demo-repo") -> Path:
    repo = root / name
    (repo / ".github" / "workflows").mkdir(parents=True)
    (repo / "AGENTS.md").write_text(
        f"# AGENTS.md — {name}\n\n"
        "- (2026-12-31) Run `heavy-gate --cpu -- <command>` for heavy suites.\n",
        encoding="utf-8",
    )
    (repo / ".github" / "workflows" / "ci.yml").write_text(
        "name: ci\n"
        "on: push\n"
        "permissions:\n"
        "  contents: read\n"
        "jobs:\n"
        "  test:\n"
        "    runs-on: ubuntu-latest\n"
        "    steps:\n"
        "      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4\n"
        "      - run: |\n"
        "          echo 'uses: actions/checkout@v4'\n",
        encoding="utf-8",
    )
    return repo


def test_clean_repo_passes(tmp_path: Path) -> None:
    repo = _write_clean_repo(tmp_path)
    assert MOD.check_repo(repo, repo_name="demo-repo") == []


def test_self_test_passes() -> None:
    assert MOD.run_self_test() == 0


def test_missing_agents_md_flagged_when_required(tmp_path: Path) -> None:
    repo = tmp_path / "empty"
    repo.mkdir()
    codes = [f.code for f in MOD.check_repo(repo, repo_name="empty", require_agents_md=True)]
    assert codes == ["agents_missing"]
    assert MOD.check_repo(repo, repo_name="empty", require_agents_md=False) == []


def test_oversize_agents_md_flagged(tmp_path: Path) -> None:
    repo = _write_clean_repo(tmp_path)
    (repo / "AGENTS.md").write_text("# AGENTS.md — demo-repo\n" + ("line\n" * 105), encoding="utf-8")
    codes = [f.code for f in MOD.check_repo(repo, repo_name="demo-repo", max_lines=100)]
    assert "agents_oversize" in codes


def test_placeholders_and_title_mismatch_flagged(tmp_path: Path) -> None:
    repo = _write_clean_repo(tmp_path)
    (repo / "AGENTS.md").write_text(
        "# AGENTS.md — wrong-repo\n- <one line: purpose>. Owner: <product owner>.\n- install: `<command>`\n",
        encoding="utf-8",
    )
    findings = MOD.check_repo(repo, repo_name="demo-repo")
    codes = {f.code for f in findings}
    assert {"agents_title_mismatch", "agents_placeholder"}.issubset(codes)
    title_f = next(f for f in findings if f.code == "agents_title_mismatch")
    assert title_f.line == 1


def test_release_contradiction_and_deprecated_model_lock(tmp_path: Path) -> None:
    repo = _write_clean_repo(tmp_path)
    (repo / "AGENTS.md").write_text(
        "# AGENTS.md — demo-repo\n"
        "- Self-authorship is send_only and prod needs a third identity.\n"
        "- Always route to claude-3-5-sonnet or gemini-2.5-pro.\n",
        encoding="utf-8",
    )
    codes = {f.code for f in MOD.check_repo(repo, repo_name="demo-repo")}
    assert "release_authority_contradiction" in codes
    assert "deprecated_model_lock" in codes


def test_claude_md_symlink_validation(tmp_path: Path) -> None:
    repo = _write_clean_repo(tmp_path)
    (repo / "CLAUDE.md").symlink_to("AGENTS.md")
    assert MOD.check_repo(repo, repo_name="demo-repo") == []

    # Broken symlink must fail
    (repo / "CLAUDE.md").unlink()
    (repo / "CLAUDE.md").symlink_to("DOES_NOT_EXIST.md")
    codes = [f.code for f in MOD.check_repo(repo, repo_name="demo-repo")]
    assert "claude_md_bad_symlink" in codes

    # Symlink pointing to another file inside repo must fail
    (repo / "OTHER.md").write_text("# other\n", encoding="utf-8")
    (repo / "CLAUDE.md").unlink()
    (repo / "CLAUDE.md").symlink_to("OTHER.md")
    codes = [f.code for f in MOD.check_repo(repo, repo_name="demo-repo")]
    assert "claude_md_bad_symlink" in codes

    # Regular file duplicate must fail
    (repo / "CLAUDE.md").unlink()
    (repo / "CLAUDE.md").write_text("# duplicate\n", encoding="utf-8")
    codes = [f.code for f in MOD.check_repo(repo, repo_name="demo-repo")]
    assert "claude_md_duplicate" in codes


def test_duplicate_vendored_skills_and_excessive_files(tmp_path: Path) -> None:
    repo = _write_clean_repo(tmp_path)
    for base in (".agents/skills/demo", ".claude/skills/demo"):
        d = repo / base
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text("# skill\n", encoding="utf-8")
    for idx in range(11):
        (repo / ".agents" / f"extra-{idx}.txt").write_text("x\n", encoding="utf-8")
    codes = {f.code for f in MOD.check_repo(repo, repo_name="demo-repo")}
    assert {"duplicate_vendored_skills", "excessive_vendored_agent_files"}.issubset(codes)


def test_unpinned_actions_and_permissions(tmp_path: Path) -> None:
    repo = _write_clean_repo(tmp_path)
    (repo / ".github" / "workflows" / "bad.yml").write_text(
        "name: bad\n"
        "on: push\n"
        "permissions: write-all # temporary\n"
        "jobs:\n"
        "  x:\n"
        "    runs-on: ubuntu-latest\n"
        "    steps:\n"
        "      - name: |\n"
        "          multiline step name\n"
        "        uses: actions/checkout@v4\n"
        "      - uses: docker://rhysd/actionlint:latest\n"
        "      - uses: ./local-action\n",
        encoding="utf-8",
    )
    findings = MOD.check_repo(repo, repo_name="demo-repo", check_action_pins=True)
    codes = [f.code for f in findings]
    assert "workflow_broad_permissions" in codes
    unpinned = [f for f in findings if f.code == "unpinned_workflow_action"]
    assert len(unpinned) == 2
    assert all(f.line is not None and f.path == ".github/workflows/bad.yml" for f in unpinned)
    assert MOD.check_repo(repo, repo_name="demo-repo", check_action_pins=False) == []
