"""Simulate the developer's affirmative answer in tests backed by a fake gh."""

import os
import shutil
from pathlib import Path
from unittest.mock import patch

from wade.cli.main import cli_main
from wade.services import approval

if __name__ == "__main__":
    fixture = Path(os.environ["WADE_MOCK_GH_STATE"]).parent
    if shutil.which("gh") != str(fixture / "mock_bin/gh"):
        raise SystemExit("Use only with the disposable gh fixture.")
    with (
        patch.object(approval, "can_confirm", return_value=True),
        patch.object(approval.prompts, "confirm", return_value=True),
    ):
        cli_main()
