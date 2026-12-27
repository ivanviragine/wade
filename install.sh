#!/bin/sh
# install.sh — Install WADE from PyPI using uv tool.
#
# Usage:
#   curl -LsSf https://raw.githubusercontent.com/ivanviragine/wade/main/install.sh | sh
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

if ! command -v wade >/dev/null 2>&1; then
    error "wade not found. Add uv's tool bin directory to PATH, then run wade --version."
    echo '  export PATH="$HOME/.local/bin:$PATH"' >&2
    exit 1
fi

if ! version=$(wade --version) || [ -z "$version" ]; then
    error "Could not verify the installation. Run wade --version to diagnose."
    exit 1
fi

info "WADE installed successfully!"
printf '\n  %s\n\n' "$version"
echo "  To get started:  wade init"
echo "  To upgrade:      uv tool upgrade wade-cli"
