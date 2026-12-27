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

# Strip ANSI colour codes so the comment is readable.
clean() {
  sed 's/\x1b\[[0-9;]*m//g' | tail -n 90
}

if [ -z "${PR}" ] || [ "${PR}" = "null" ]; then
  echo "No pull request found; printing the excerpt instead."
  clean < "${LOG}"
  exit 0
fi

{
  echo "### ❌ ${TITLE} failed"
  echo
  echo '```'
  clean < "${LOG}" || true
  echo '```'
} > /tmp/ci-comment.md

gh pr comment "${PR}" --body-file /tmp/ci-comment.md && echo "Posted failure excerpt to PR #${PR}."
