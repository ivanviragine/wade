#!/usr/bin/env bash
# Run the test suite. Extra args are forwarded to pytest.
# Usage:
#   ./scripts/test.sh              # all tests (excludes live and browser)
#   ./scripts/test.sh tests/unit/  # unit tests only
set -euo pipefail

# Keep Rich/Typer output deterministic even when the caller's terminal advertises
# color support. ANSI sequences otherwise make text assertions environment-dependent.
export NO_COLOR=1

# Avoid launching the macOS developer-tools shim for every Git call.
if [[ $OSTYPE == darwin* && $(command -v git) == /usr/bin/git ]]; then
    git_core=$(git --exec-path)
    if [[ -x "$git_core/git" ]]; then
        export PATH="$git_core:$PATH"
    fi
fi

# Use one file list and its complement so new integration tests stay covered.
if [[ ${1:-} == --integration-shard ]]; then
    shift
    shard=${1:?expected first or second}
    shift
    first=(tests/integration/test_[a-j]*.py)
    case "$shard" in
        first) set -- "${first[@]}" "$@" ;;
        second) set -- tests/integration/ "${first[@]/#/--ignore=}" "$@" ;;
        *) echo "Unknown integration shard: $shard" >&2; exit 2 ;;
    esac
    set -- -n 4 --dist=worksteal -q "$@"
fi

# Parallelize the default and CI integration runs. Keep focused and live runs serial.
if [[ ${WADE_INCLUDE_LIVE:-} != 1 && ( $# == 0 || ( $# == 1 && $1 == tests/integration/ ) ) ]]; then
    set -- -n auto --maxprocesses=8 --dist=worksteal -q "${1:-tests/}"
fi

if [[ "${WADE_INCLUDE_LIVE:-}" == "1" ]]; then
  exec uv run --extra dev python -m pytest "${@:-tests/}" --ignore=tests/browser
fi

exec uv run --extra dev python -m pytest "${@:-tests/}" --ignore=tests/live --ignore=tests/browser
