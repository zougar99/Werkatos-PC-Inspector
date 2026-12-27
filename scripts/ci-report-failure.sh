#!/usr/bin/env bash
# Publish a failing build log excerpt as a PR comment.
#
# Why this exists: when a build fails on a runner whose log host is unreachable
# from the development environment, the only readable channel is the PR itself.
# Printing the excerpt here keeps the failure actionable instead of opaque.
set -uo pipefail

TITLE="${1:-Build}"
LOG="${2:-/tmp/build.log}"
PR="${PR_NUMBER:-}"

if [ -z "${PR}" ]; then
  PR=$(gh pr list --head "${GITHUB_REF_NAME:-}" --json number --jq '.[0].number' 2>/dev/null || true)
fi

# Strip ANSI colour codes, then keep the lines that actually describe a problem
# (compiler errors, failing commands, fatal errors) with a little context. Falls
# back to the log tail when nothing matches, so a report is never empty.
clean() {
  local filtered
  filtered=$(sed 's/\x1b\[[0-9;]*m//g' < "${LOG}" \
    | grep -E -A 4 "^(error(\[|:)|warning: unused|FAILED:|CMake Error|CMake Warning|fatal error|-- |ninja: build stopped)" \
    | head -n 120)
  if [ -n "${filtered}" ]; then
    printf '%s\n' "${filtered}"
  fi
  echo
  echo "--- last 200 lines of the log ---"
  sed 's/\x1b\[[0-9;]*m//g' < "${LOG}" | tail -n 200
}

if [ -z "${PR}" ] || [ "${PR}" = "null" ]; then
  echo "No pull request found; printing the excerpt instead."
  clean
  exit 0
fi

{
  echo "### ❌ ${TITLE} failed"
  echo
  echo '```'
  clean || true
  echo '```'
} > /tmp/ci-comment.md

gh pr comment "${PR}" --body-file /tmp/ci-comment.md && echo "Posted failure excerpt to PR #${PR}."
