"""Child entry point for one native planning session in a browser terminal."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from wade.git.checkout import checkout_locations
from wade.services.delivery import plan_runtime, records
from wade.services.delivery.records import DeliveryError
from wade.utils.hangup import leave_on_hangup


def launch(plan_id: str) -> None:
    checkout, common = checkout_locations(Path.cwd())
    plan = records.plan(common, plan_id)
    if (
        not plan
        or plan.controller != os.getppid()
        or plan.phase != "planning"
        or plan.checkout != checkout
    ):
        raise DeliveryError("Planner launch is no longer assigned to this checkout.")
    plan_runtime.converse(plan)


if __name__ == "__main__":
    leave_on_hangup()
    launch(sys.argv[1])
