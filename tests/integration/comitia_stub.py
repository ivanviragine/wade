"""Disposable Comitia process. Only reads its own local fixture inputs."""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

action, *args = sys.argv[1:]
home = Path(os.environ["PANEL_FIXTURE"])
mode = os.environ.get("PANEL_RESULT", "")
with (home / "calls").open("a") as stream:
    print(action, *args, file=stream)


def option(name: str) -> str:
    return args[args.index(name) + 1]


def show(**values: object) -> None:
    assert args[-1] == "--json"
    print(json.dumps(values))


if action in ("check", "run"):
    material = Path(option("--material"))
    assert material.is_absolute() and material.is_file()
    current = hashlib.sha256(material.read_bytes()).hexdigest()
    token = current[:12]
    person = {"tool": "claude", "model": None, "effort": "high"}
    seat = {"id": "one", "role": "participant", "commands": False, **person}
    writer = {**seat, "id": "writer", "role": "report writer"}
    common = {
        "recipe": args[0],
        "goal": option("--goal"),
        "prior": int(option("--prior")) if "--prior" in args else None,
        "format": "panel" if args[0] == "decision-debate" else "answers",
        "approval": "strict",
    }
    if mode.startswith("v2"):
        writer["role"] = "synthesizer"
        common.update(
            version=2,
            integration_version=1,
            recipe_sha="a" * 64,
            origin=option("--origin") if "--origin" in args else None,
            launch_key=option("--launch-key") if "--launch-key" in args else None,
            primary="review",
            declared={"review": "findings"},
        )
    if action == "check":
        show(
            **common,
            plan_id=token,
            root=str(Path.cwd()),
            material=[{"path": str(material), "sha256": "0" if mode == "bad hash" else current}],
            seats=[seat, writer],
            refusals=["Reviewer unavailable"] if mode == "refused" else [],
        )
        sys.exit(2 if mode == "refused" else 0)
    assert "--json" not in args and option("--plan") == token
    if mode == "declined":
        sys.exit(3)
    run = 82 + len(list(home.glob("*.report")))
    (home / f"{run}.input").write_bytes(material.read_bytes())
    findings = []
    if mode in ("blocking", "partial", "fixed") or (
        mode == "interrupted read" and "--prior" in args
    ):
        findings.append(
            dict(
                id="F1",
                title="Need a rollback",
                detail="Describe rollback of the throttle.",
                severity="blocker",
                status="resolved" if mode == "fixed" else "open",
            )
        )
    if mode == "second":
        findings.append(
            dict(
                id="F2",
                title="Need a backup",
                detail="Back up first.",
                severity="blocker",
                status="open",
            )
        )
    differences = [
        dict(topic="Timeout", positions=[{"participant": "one", "position": "Too short"}])
    ]
    report = dict(
        **common,
        run=run,
        status="partial"
        if mode in ("partial", "dropped", "partial empty", "v2 partial", "second")
        else "done",
        approved_via="the terminal",
        material=[str(material)],
        participants=[
            dict(**person, id="one", stated=None if mode == "missing" else len(findings))
        ],
        written_by=person,
        sessions=dict(count=2, reported_cost_usd=None, tokens_by_tool={}),
        failures=[{"who": "two", "cause": "unavailable", "phase": "first view"}]
        if mode == "failure"
        else [],
        findings=findings,
        disagreements=differences,
    )
    if mode.startswith("v2"):
        report.update(
            root=str(Path.cwd()),
            plan_id=token,
            material=[{"path": str(material), "sha256": current}],
            completed=["one"],
            outputs={"review": dict(type="findings", status="partial", value=findings)},
        )
    (home / f"{run}.report").write_text(json.dumps(report))
    if mode == "partial empty":
        sys.exit(1)
elif action == "integration":
    report = json.loads((home / "82.report").read_text())
    assert option("--launch-key") == report["launch_key"]
    show(**report)
elif action == "runs":
    reports = [json.loads(path.read_text()) for path in home.glob("*.report")]
    # A newer run in the same project is unrelated.
    other = {**reports[-1], "run": 990, "material": ["/another/plan.md"], "goal": None}
    show(runs=[*reports, other])
else:
    assert action == "report"
    if mode == "interrupted read" or (mode == "gone" and args[0] == "82"):
        sys.exit(1)

    report = json.loads((home / f"{args[0]}.report").read_text())
    if mode == "sparse":
        report.pop("sessions")
    if mode == "wrong profile":
        report["recipe"] = "other"
    if mode == "wrong run":
        report["run"] = 990
    if mode == "wrong path":
        report["material"] = ["/another/plan.md"]
    if mode == "wrong prior":
        report["prior"] = 1
    show(**report)
