"""Init service auth helpers — gh auth check and ClickUp token validation.

Small provider-authentication utilities used by the provider-setup wizard. Leaf
module — imports nothing from siblings.
"""

from __future__ import annotations

__all__ = [
    "_check_gh_auth",
    "_validate_clickup_token",
]


def _check_gh_auth() -> bool:
    """Check whether the ``gh`` CLI is authenticated."""
    import subprocess

    try:
        subprocess.run(
            ["gh", "auth", "status"],
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
        return True
    except (subprocess.CalledProcessError, FileNotFoundError, subprocess.TimeoutExpired):
        return False


def _validate_clickup_token(token: str) -> bool:
    """Validate a ClickUp API token by hitting the authenticated user endpoint."""
    from wade.utils.http import HTTPClient

    try:
        with HTTPClient(
            base_url="https://api.clickup.com",
            headers={"Authorization": token, "Content-Type": "application/json"},
            timeout=10.0,
        ) as client:
            client.get("/api/v2/user")
        return True
    except Exception:
        return False
