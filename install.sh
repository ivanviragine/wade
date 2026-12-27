#!/bin/sh
# install.sh — Install WADE from PyPI using uv tool.
#
# Usage:
#   curl -LsSf https://raw.githubusercontent.com/ivanviragine/wade/wade-v2/install.sh | sh
#   ./install.sh

set -eu

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[0;33m'
NC='\033[0m'

info()  { printf '%b[✓]%b %s\n' "$GREEN" "$NC" "$*"; }
warn()  { printf '%b[!]%b %s\n' "$YELLOW" "$NC" "$*"; }
error() { printf '%b[✗]%b %s\n' "$RED" "$NC" "$*" >&2; }

# ─── Ensure uv ────────────────────────────────────────────────────────────────

original_path=$PATH
if ! command -v uv >/dev/null 2>&1; then
    warn "uv not found — installing uv..."
    # Check curl's exit status before giving the complete installer to sh.
    uv_installer=$(curl -LsSf https://astral.sh/uv/install.sh)
    printf '%s\n' "$uv_installer" | sh
    export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
fi

uv_version=$(uv --version)
info "$uv_version found"

# ─── Install ──────────────────────────────────────────────────────────────────

info "Installing WADE..."
uv tool install wade-cli

# ─── Verify ───────────────────────────────────────────────────────────────────

# An active development environment may put another wade first on PATH.
tool_bin=$(uv tool dir --bin)
PATH=$original_path
if [ -z "$tool_bin" ] || ! version=$("$tool_bin/wade" --version) || [ -z "$version" ]; then
    error "Could not verify wade --version in $tool_bin."
    exit 1
fi

info "WADE installed successfully!"
printf '\n  %s\n\n' "$version"
if [ "$(command -v wade)" != "$tool_bin/wade" ]; then
    warn "Put $tool_bin first on PATH to use this installation. Check with wade --version."
fi
echo "  To get started:  wade init"
echo "  To upgrade:      uv tool upgrade wade-cli"
