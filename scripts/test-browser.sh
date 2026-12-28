#!/usr/bin/env bash
# Drive wade ui in Chromium against disposable repositories and stand-in tools.
# Usage:
#   ./scripts/test-browser.sh              # all browser tests
#   ./scripts/test-browser.sh -k terminal  # extra args are forwarded to pytest
set -euo pipefail

export NO_COLOR=1

# CI also needs the system libraries. A no-op once this version is installed.
if [[ "${CI:-}" == "true" ]]; then
  uv run playwright install --with-deps chromium
else
  uv run playwright install chromium
fi

exec uv run python -m pytest tests/browser "$@"
