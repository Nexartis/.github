#!/usr/bin/env bash
# Check pull request title, body, and PR commits for zero AI attribution
# and (when REQUIRE_SECTIONS=true) Tested:/Risk: summary lines.
set -euo pipefail

AI_TRAILER_CORE_RE='(claude|codex|copilot|antigravity|gemini|chatgpt|gpt-[0-9a-z]|anthropic|openai|cursor|windsurf|aider|noreply@anthropic\.com|noreply@openai\.com)'
AI_INLINE_CORE_RE='(claude|codex|copilot|antigravity|gemini|chatgpt|gpt-[0-9a-z]|anthropic|openai|cursor(\.(sh|com|ai)|[[:space:]]+(ai|ide|editor|agent))|windsurf|aider[[:space:]]+(ai|cli)|noreply@anthropic\.com|noreply@openai\.com)'
TRAILER_ATTRIB_RE="^[[:space:]]*(co-authored-by|signed-off-by|assisted-by|generated-by|author|committer)[[:space:]]*:(.*[^[:alnum:]_])?${AI_TRAILER_CORE_RE}([^[:alnum:]_]|$)"
INLINE_ATTRIB_RE="(^|[^[:alnum:]_])(generated[[:space:]]+(with|by)|built[[:space:]]+with|written[[:space:]]+by|authored[[:space:]]+by)[[:space:]]+([[:alnum:]_.-]+[[:space:]]+){0,3}[[:punct:]]*${AI_INLINE_CORE_RE}([^[:alnum:]_]|$)"

strip_code() {
  awk '
    /^[[:space:]]*(```|~~~)/ { in_fence = !in_fence; next }
    !in_fence {
      line = $0
      gsub(/`[^`]*`/, "", line)
      print line
    }
  '
}

strip_html_comments() {
  awk '
    {
      line = $0
      while (1) {
        if (in_comment) {
          end_idx = index(line, "-->")
          if (end_idx == 0) { line = ""; break }
          line = substr(line, end_idx + 3)
          in_comment = 0
        } else {
          start_idx = index(line, "<!--")
          if (start_idx == 0) break
          before = substr(line, 1, start_idx - 1)
          rest = substr(line, start_idx + 4)
          end_idx = index(rest, "-->")
          if (end_idx == 0) { line = before; in_comment = 1; break }
          line = before substr(rest, end_idx + 3)
        }
      }
      print line
    }
  '
}

extract_field() {
  local want="$1"
  awk -v want="$want" '
    {
      low = tolower($0)
      if (match(low, "^[[:space:]]*([-*][[:space:]]+)?(#+[[:space:]]*)?\\*{0,2}" want "\\*{0,2}[[:space:]]*:[[:space:]]*\\*{0,2}[[:space:]]*")) {
        rest = substr($0, RLENGTH + 1)
        print rest
        found = 1
        next
      }
      if (found) {
        if ($0 ~ /^[[:space:]]*$/ || $0 ~ /^[[:space:]]*#/ || ($0 ~ /^[[:space:]]*([-*][[:space:]]+)?\*{0,2}[A-Za-z][A-Za-z0-9 _-]*\*{0,2}:/ && low !~ /^[[:space:]]*([-*][[:space:]]+)?https?:/)) {
          found = 0
          next
        }
        print $0
      }
    }
  '
}

non_empty_field_value() {
  # Strip whitespace and bare markdown emphasis/bullet punctuation
  printf '%s' "$1" | sed -E 's/[[:space:]*_`~-]+//g'
}

check_pr_text() {
  local title body require_sections is_draft commits_file
  local -a errs=()
  local -a attrib=()
  local line tested risk

  title="${PR_TITLE:-}"
  body="$(printf '%s' "${PR_BODY:-}" | tr -d '\r' | strip_html_comments)"
  require_sections="${REQUIRE_SECTIONS:-false}"
  is_draft="${PR_DRAFT:-false}"
  commits_file="${COMMITS_FILE:-}"

  while IFS= read -r line; do
    [[ -n "$line" ]] && attrib+=("AI attribution in PR title: '$line'")
  done < <(printf '%s\n' "$title" | strip_code | grep -i -E "${TRAILER_ATTRIB_RE}|${INLINE_ATTRIB_RE}" || true)

  while IFS= read -r line; do
    [[ -n "$line" ]] && attrib+=("AI attribution in PR body: '$line'")
  done < <(printf '%s\n' "$body" | strip_code | grep -i -E "${TRAILER_ATTRIB_RE}|${INLINE_ATTRIB_RE}" || true)

  if [[ -n "$commits_file" && -s "$commits_file" ]]; then
    while IFS= read -r line; do
      [[ -n "$line" ]] && attrib+=("AI attribution in commit ${line}")
    done < <(
      awk '
        /^(commit|merge) [0-9a-f]+$/ {
          c = substr($2, 1, 12)
          in_fence = 0
          next
        }
        /^[[:space:]]*(```|~~~)/ {
          in_fence = !in_fence
          next
        }
        {
          line = $0
          if (!in_fence) {
            gsub(/`[^`]*`/, "", line)
            print c ": " line
          } else if (tolower(line) ~ /^[[:space:]]*(co-authored-by|signed-off-by|assisted-by|generated-by|author|committer)[[:space:]]*:/) {
            print c ": " line
          }
        }
      ' "$commits_file" | grep -i -E "^[0-9a-f]+: (${TRAILER_ATTRIB_RE#^}|.*${INLINE_ATTRIB_RE})" || true
    )
  fi

  if [[ "$require_sections" == "true" ]]; then
    tested="$(non_empty_field_value "$(printf '%s\n' "$body" | extract_field tested)")"
    if [[ -z "$tested" ]]; then
      errs+=("Add a non-empty 'Tested:' line describing verification run at the PR head.")
    fi
    risk="$(non_empty_field_value "$(printf '%s\n' "$body" | extract_field risk)")"
    if [[ -z "$risk" ]]; then
      errs+=("Add a non-empty 'Risk:' line describing blast radius and reversibility.")
    fi
  fi

  if [[ ${#attrib[@]} -eq 0 && ${#errs[@]} -eq 0 ]]; then
    echo "pr-text: OK"
    return 0
  fi

  if [[ "$is_draft" == "true" ]]; then
    for line in ${attrib[@]+"${attrib[@]}"} ${errs[@]+"${errs[@]}"}; do
      echo "::warning title=PR text::$line"
    done
    echo "pr-text: warnings only (draft PR)"
    return 0
  fi

  for line in ${attrib[@]+"${attrib[@]}"} ${errs[@]+"${errs[@]}"}; do
    echo "::error title=PR text::$line"
  done
  return 1
}

run_self_test() {
  local tmp_commits
  tmp_commits="$(mktemp)"
  trap 'rm -f "$tmp_commits"' RETURN

  # 1. Clean PR with sections and ordinary technical prose passes
  if ! PR_TITLE="Fix workflow pin" \
       PR_BODY=$'This component was built with Svelte 5 and custom cursor navigation.\n\n**Tested:** pytest passed\n**Risk:** low, reversible' \
       PR_DRAFT=false \
       REQUIRE_SECTIONS=true \
       COMMITS_FILE="" \
       check_pr_text >/dev/null 2>&1; then
    echo "self-test failed: clean PR rejected" >&2
    return 1
  fi

  # 2. AI attribution in body fails
  if PR_TITLE="Update docs" \
     PR_BODY=$'Summary\n\nCo-Authored-By: Claude <noreply@anthropic.com>' \
     PR_DRAFT=false \
     REQUIRE_SECTIONS=false \
     COMMITS_FILE="" \
     check_pr_text >/dev/null 2>&1; then
    echo "self-test failed: AI attribution in body accepted" >&2
    return 1
  fi

  # 3. Unclosed code fence in commit 1 must NOT hide commit 2 attribution
  printf 'commit 0123456789ab\nfeat: first\n\n```text\nunclosed fence\ncommit fedcba987654\nAuthor: Dev <dev@example.com>\nfeat: second\n\nCo-Authored-By: Claude <noreply@anthropic.com>\n' > "$tmp_commits"
  if PR_TITLE="Add feature" \
     PR_BODY="Clean body" \
     PR_DRAFT=false \
     REQUIRE_SECTIONS=false \
     COMMITS_FILE="$tmp_commits" \
     check_pr_text >/dev/null 2>&1; then
    echo "self-test failed: unclosed fence hid AI attribution in commit 2" >&2
    return 1
  fi

  # 4. Unlinked AI Author line in commit fails
  printf 'commit 112233445566\nAuthor: Claude <noreply@anthropic.com>\nfeat: test\n' > "$tmp_commits"
  if PR_TITLE="Add feature" \
     PR_BODY="Clean body" \
     PR_DRAFT=false \
     REQUIRE_SECTIONS=false \
     COMMITS_FILE="$tmp_commits" \
     check_pr_text >/dev/null 2>&1; then
    echo "self-test failed: AI Author metadata accepted" >&2
    return 1
  fi

  # 5. Empty bold **Tested:** / **Risk:** fails when REQUIRE_SECTIONS=true
  if PR_TITLE="Add feature" \
     PR_BODY=$'**Tested:**\n**Risk:**' \
     PR_DRAFT=false \
     REQUIRE_SECTIONS=true \
     COMMITS_FILE="" \
     check_pr_text >/dev/null 2>&1; then
    echo "self-test failed: empty bold Tested/Risk accepted" >&2
    return 1
  fi

  # 6. Plain-text and markdown inline AI attributions fail
  local bad_inline
  for bad_inline in \
    "Generated with Claude Code" \
    "Generated by ChatGPT" \
    "Written by OpenAI Codex" \
    "Built with Cursor AI" \
    "Generated with [Claude Code](https://example.com)" \
    "Co-Authored-By:Claude"; do
    if PR_TITLE="Add feature" \
       PR_BODY="$bad_inline" \
       PR_DRAFT=false \
       REQUIRE_SECTIONS=false \
       COMMITS_FILE="" \
       check_pr_text >/dev/null 2>&1; then
      echo "self-test failed: inline/compact attribution accepted: $bad_inline" >&2
      return 1
    fi
  done

  # 7. Inline code mention is not flagged
  # shellcheck disable=SC2016
  if ! PR_TITLE="Add pr-text check" \
       PR_BODY='Checks for `Co-Authored-By: Claude` in commit messages.' \
       PR_DRAFT=false \
       REQUIRE_SECTIONS=false \
       COMMITS_FILE="" \
       check_pr_text >/dev/null 2>&1; then
    echo "self-test failed: inline code example falsely rejected" >&2
    return 1
  fi

  echo "pr-text self-test passed"
  return 0
}

if [[ "${1:-}" == "--self-test" ]]; then
  run_self_test
else
  check_pr_text
fi
