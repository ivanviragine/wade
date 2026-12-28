#!/usr/bin/env bash
# Run manual live AI smoke tests (canonical: claude + haiku).
# This lane validates API-key-backed Claude headless execution.
# It does not validate Claude Code's interactive `/login` session auth path.
set -euo pipefail

if [[ "${RUN_LIVE_AI_TESTS:-}" != "1" ]]; then
  echo "RUN_LIVE_AI_TESTS must be set to 1."
  exit 1
fi

export WADE_LIVE_AI_TOOL="${WADE_LIVE_AI_TOOL:-claude}"
export WADE_LIVE_AI_MODEL="${WADE_LIVE_AI_MODEL:-claude-haiku-4.5}"
export WADE_LIVE_AI_TIMEOUT="${WADE_LIVE_AI_TIMEOUT:-45}"

if [[ "${WADE_LIVE_AI_TOOL}" != "claude" ]]; then
  echo "This optional smoke test supports only WADE_LIVE_AI_TOOL=claude (got '${WADE_LIVE_AI_TOOL}')."
  exit 1
fi
if [[ -z "${ANTHROPIC_API_KEY:-}" ]]; then
  echo "ANTHROPIC_API_KEY is required for this API-key-backed live AI smoke test."
  exit 1
fi
if ! command -v claude >/dev/null 2>&1; then
  echo "claude CLI is required but not found in PATH."
  exit 1
fi
if ! [[ "${WADE_LIVE_AI_TIMEOUT}" =~ ^[1-9][0-9]*$ ]]; then
  echo "WADE_LIVE_AI_TIMEOUT must be a positive integer (got '${WADE_LIVE_AI_TIMEOUT}')."
  exit 1
fi

exec env WADE_INCLUDE_LIVE=1 ./scripts/test.sh \
  tests/live/test_wade_live_ai.py \
  -v \
  --tb=short \
  -m "live_ai" \
  "$@"
