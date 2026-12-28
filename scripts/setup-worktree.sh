#!/usr/bin/env bash
# Optional manual setup for a WADE development checkout.
# The project now configures its own setup commands in .wade.yml.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

echo "Setting up worktree in ${ROOT_DIR}..."
echo ""

# Create/ensure virtual environment and install dev dependencies
echo "Installing dev dependencies..."
uv sync --locked --all-extras
echo ""

echo "✓ Worktree setup complete!"
