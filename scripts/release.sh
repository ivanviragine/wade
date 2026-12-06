#!/usr/bin/env bash
# Compatibility entry point for older checkout instructions.
set -euo pipefail
echo "Releases are prepared by the Prepare Release workflow." >&2
echo "Merge the reviewed release PR to publish; see docs/dev/releases.md." >&2
exit 1
