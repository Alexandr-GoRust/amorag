#!/usr/bin/env bash
# Doc hygiene check — open-source readiness.
#
# Fails (exit 1) if the repo's public docs and user-facing texts contain:
#   - personal absolute paths (/Users/<name>/...)
#   - the repo's own absolute path on this machine
#   - names of specific agents and clients — they are allowed ONLY inside integrations/
#   - agent-specific tool prefixes, memory files and service commands
#   - names of services unrelated to this project
#
# The documentation is general-purpose: it describes AMORAG, not one agent.
# Everything client-specific (config templates, plugins, per-client caveats)
# lives in integrations/ and is not scanned here.
#
# Scans: README, CHANGELOG and other root docs, all of docs/ (including
# docs/releases/ — past release notes are public documentation too), the
# OpenAPI spec, .env.example, pyproject.toml and the user-facing strings of
# the package (CLI help, MCP tool descriptions).
#
# Usage:  bash scripts/check-doc-hygiene.sh [repo_dir]
set -uo pipefail

REPO="${1:-.}"
cd "$REPO" || { echo "cannot cd $REPO"; exit 2; }

CANDIDATES=(README.md CHANGELOG.md SECURITY.md CONTRIBUTING.md CODE_OF_CONDUCT.md
            THIRD_PARTY_NOTICES.md docs/ .env.example pyproject.toml
            src/amorag/cli.py src/amorag/mcp_server.py src/amorag/__init__.py)
# Путь к корню репозитория на этой машине: в публичной документации его быть не должно.
REPO_PATH_MARKER="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# Skip targets that don't exist yet (e.g. CHANGELOG before the first release).
# bash 3.2 + set -u: пустой массив даёт unbound variable — счётчик вместо ${arr[@]}.
EXISTING=()
target_count=0
for t in "${CANDIDATES[@]}"; do
  if [ -e "$t" ]; then
    EXISTING[target_count]="$t"
    target_count=$((target_count + 1))
  fi
done
[ $target_count -eq 0 ] && { echo "no public docs found in $REPO"; exit 2; }
unset CANDIDATES
TARGETS=("${EXISTING[@]}")

status=0

report() {  # report <label> <grep-args...>
  local label="$1"; shift
  local hits
  hits=$(grep -rn "$@" "${TARGETS[@]}" 2>/dev/null)
  if [ -n "$hits" ]; then
    echo "FAIL — $label"
    echo "$hits" | sed 's/^/    /'
    echo
    status=1
  else
    echo "ok   — $label"
  fi
}

echo "=== doc hygiene: ${TARGETS[*]} ==="
report "personal absolute paths"   -E '/Users/[A-Za-z0-9._-]+'
report "this machine's repo path"  -F "$REPO_PATH_MARKER"
# Имена конкретных агентов и клиентов допустимы только внутри integrations/.
report "names of specific agents"  -i -w -E 'hermes|zcode|minimax|kimi|codex|claude'
report "names of specific agents"  -w -F 'Cursor'
report "agent-specific tool prefixes, memory files, service commands" \
       -E 'mcp__[a-z0-9]+__|MEMORY\.md|USER\.md|launchctl|kickstart'
for svc in askjev typesafe anymodel; do
  report "foreign service '$svc'" -i -F "$svc"
done

echo
if [ $status -eq 0 ]; then
  echo "PASS — docs are free of personal paths, agent names and foreign service names"
else
  echo "FAIL — replace with:"
  echo "  * shell examples   →  ~/<path>  (shell expands it)"
  echo "  * repo paths       →  /path/to/amorag"
  echo "  * agent and client names, their configs and commands  →  integrations/<client>/"
  echo "  * tool names       →  without a client prefix (add_fact, not <client>_add_fact)"
  echo "  * foreign services →  neutral examples (my-agent / other-agent)"
  echo "  * past release notes (docs/releases/) count as public docs too"
fi
exit $status
