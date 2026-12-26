"""Disposable Magoo process. Check pinned Git inputs and keep reports outside the checkout."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

args = sys.argv[1:]
home = Path(os.environ["MAGOO_FIXTURE"])
mode = os.getenv("MAGOO_MODE", "clean")
with (home / "calls").open("a") as calls:
    print(json.dumps(args), file=calls)


def flag(name: str) -> str:
    return args[args.index(name) + 1]


def emit(data: dict[str, Any], code: int = 0) -> None:
    print(json.dumps(data))
    sys.exit(code)


def ref(name: str) -> str:
    return subprocess.check_output(["git", "rev-parse", name], text=True).strip()


assert args.pop() == "--json"
if args[0] == "report":
    emit(json.loads((home / args[1]).read_text()))

checking = args[0] == "check"
if checking:
    args.pop(0)
kind, label = args[:2]
assert flag("--post") == "never" and kind in {"pr", "branch"}
profile = flag("--recipe")
prior = int(flag("--prior")) if "--prior" in args else None
if prior:
    assert json.loads((home / str(prior)).read_text())["target"]["kind"] == kind
base = ref("origin/integration")
pull = None
if kind == "pr":
    assert label == "107" and "--base" not in args
    head = ref("origin/wade/42")
    pull = dict(
        hostname="github.com",
        base_nwo="example/wrong" if mode == "wrong repo" else "example/test",
        number=107,
        reviewed_head_sha=head,
        reviewed_base_sha=base,
    )
else:
    assert flag("--base") == base
    head = ref(label)
first = head == base
if first:
    assert label == base and kind == "branch"
elif kind == "branch":
    assert label == "wade/42"
target = dict(
    kind=kind,
    label=label,
    base="integration" if pull else base,
    checkout_revision=head,
    base_revision=base,
    pull_request=pull,
    files_changed=int(not first),
    diff_sha256="1" * 64,
    material_digest="2" * 64,
    omissions=0,
)
seats = [
    dict(
        id=name,
        stage=name,
        tool="claude",
        model="changed" if mode in ("change", "changed-and-blocked") and not first else "model",
        effort="high",
        companies=["example"],
        restrictions={"file_edits": "enforced", "shell_writes": "enforced"},
        mcp=[],
        search_commands=False,
        skills=[],
        lenses=[],
    )
    for name in ("baseline", "reviewer", "challenger", "synthesizer", "final-challenge")
]
identifier = hashlib.sha256(json.dumps([target, profile, prior, seats]).encode()).hexdigest()[:12]
common = dict(recipe=profile, plan_id=identifier, seats=seats, target=target, prior=prior)
if checking:
    if mode == "base" and not first:
        target["base_revision"] = "a" * 40
    if mode == "wrong head" and not first:
        target["checkout_revision"] = "a" * 40
    if mode == "refused":
        emit(dict(refusals=["Seat cannot run"]), 2)
    emit(
        dict(
            **common,
            root=str(Path.cwd()),
            post="never",
            repo_workspace="owned",
            max_sessions=10,
            turn_timeout=120,
            refusals=[],
            inputs_digest="3" * 64,
            mcp_digests={},
            provider_overrides={},
            require_baseline_isolation=False,
            related_repositories=[],
        )
    )

assert flag("--plan") == identifier and not first
if mode == "started-error":
    emit(
        dict(
            exit_code=2,
            outcome="error",
            trustworthy=False,
            gate_passed=None,
            error="Failed",
            run=51,
        ),
        2,
    )
if mode == "decline":
    emit(
        dict(
            exit_code=2, outcome="error", trustworthy=False, gate_passed=None, error="Plan changed"
        ),
        2,
    )
number = 51 + len(list(home.glob("[0-9]*")))
if mode == "incomplete":
    emit(
        dict(
            run=number,
            exit_code=4,
            trustworthy=False,
            gate_passed=False,
            gate_reasons=["Challenger stage did not complete", "Final challenge missing"],
        ),
        4,
    )
stage = {"status": "confirmed"}
receipts = dict(
    recipe=profile,
    method_version="1.15",
    overall_passed=True,
    reasons=[],
    baseline=stage,
    reviewers=[dict(**stage, seat_id="reviewer", lenses_missing=[])],
    challenger=stage,
    reconciler=dict(**stage, baseline_seal_intact=True),
    final_challenge=stage if mode != "partial" else {"status": "pending"},
)
findings = []
block = mode in ("p0", "p1", "p2", "held", "drop", "changed-and-blocked") and not prior
block = block or mode == "dispute"
if block or (prior and mode != "drop"):
    findings.append(
        dict(
            id="F1",
            title="Retry is unbounded",
            priority=mode.upper() if mode.startswith("p") else "P1",
            location="fix.py:1-3",
            status="open" if block else "resolved",
            evidence="No upper bound",
            impact="Repeated calls",
            action="Cap it.",
        )
    )
status = "findings" if block and mode != "held" else "clean"
code = (
    (2 if mode == "p0" else 1)
    if block and mode in ("p0", "p1", "drop", "changed-and-blocked", "dispute")
    else 0
)
if mode == "relabeled":
    target.update(kind="branch", pull_request=None)
if mode == "profile":
    common.update(recipe="quick")
if mode == "plan":
    common.update(plan_id="f" * 12)
if mode == "wrong prior":
    common.update(prior=777)
result = dict(
    **common,
    run=number,
    exit_code=code,
    trustworthy=True,
    gate_passed=mode != "fail",
    gate_reasons=[],
    classification_errors=[],
    status=status,
    classification_status=status,
    findings=findings if status == "findings" or prior else [],
    held_back=[dict(finding=item) for item in findings] if mode == "held" and block else [],
    disagreements=[
        dict(topic="Retry delay", positions=[dict(participant="one", position="Add jitter")])
    ],
    receipts=receipts,
)
history = dict(
    **result,
    usage=dict(
        count=5,
        reported_cost_usd=0.03,
        cost_reported_by=["claude"],
        tokens_by_tool={
            "claude": dict(turns=3, reported_turns={}),
            "codex": dict(turns=2, reported_turns={}),
        },
    ),
)
(home / str(number)).write_text(json.dumps(history))
emit(result, code)
