# AGENTS.md — .github

Public Nexartis organization defaults, community health files, workflow templates,
and reusable `workflow_call` GitHub Actions workflows.

## Commands
- `python3 -m pytest .github/scripts/test_agent_hygiene.py`
- `bash .github/scripts/check-pr-text.sh --self-test`
- `actionlint`
- `python3 .github/scripts/check-agent-hygiene.py --repo-dir . --repo-name .github --require-agents-md --check-action-pins`

## Rules
- (2026-12-31) **Public repository.** Never commit internal repository inventories, private domains, internal issue IDs, credentials, or private operational details. Run `nexartis-public-scrub-gate` before committing.
- (2026-12-31) Pin every external GitHub Action to a full 40-hex commit SHA (or `docker://...@sha256:<64-hex>`), declare explicit least-privilege `permissions:`, set `persist-credentials: false` on `actions/checkout`, and pass all workflow inputs and event fields through `env:` before shell use.
- (2026-12-31) Keep reusable workflows backward-compatible for callers pinned by commit SHA and covered by `.github/workflows/selftest.yml`.
- (2026-12-31) Machine-checkable rules belong in `.github/scripts/` and CI gates rather than prose; prune or re-attest dated rules quarterly.

## Pointers
- Reusable workflows: `.github/workflows/reusable-*.yml`
- Policy scripts & tests: `.github/scripts/`
- Starter templates: `workflow-templates/`, `ISSUE_TEMPLATE/`, `PULL_REQUEST_TEMPLATE.md`
