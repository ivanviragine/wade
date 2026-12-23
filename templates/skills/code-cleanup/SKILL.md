---
name: code-cleanup
description: Simplify the proposed change while preserving its behavior and verification.
---

# Implementation cleanup

Inspect the complete change against the task and the starting code. Remove
temporary diagnostics, unused additions and accidental duplication introduced
by this change. Prefer the project's existing helpers where they fit. Keep
unrelated edits intact and avoid broad refactors or formatting churn.

Check that the simpler version preserves behavior, error handling, security
boundaries and regression coverage. Keep documentation and examples aligned.
Never weaken a test or check to make the change pass. Where execution is
allowed, rerun affected checks after edits and use the final results as evidence.
