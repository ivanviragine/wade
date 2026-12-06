#!/usr/bin/env bash
set -euo pipefail
uv run --frozen --no-sync python scripts/check_package.py "$@"
