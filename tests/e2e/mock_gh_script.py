"""Stateful mock `gh` script source for deterministic E2E tests."""

from __future__ import annotations

MOCK_GH_SCRIPT = """\
#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

LOG = Path(os.environ["WADE_MOCK_GH_LOG"])
STATE = Path(os.environ["WADE_MOCK_GH_STATE"])
REPO_URL = "https://github.com/test/e2e-project"


def _log_invocation(argv: list[str]) -> None:
    with LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(argv))
        f.write("\\n")


def _default_state() -> dict[str, object]:
    return {
        "next_issue": 1,
        "issues": {},
        "labels": {},
    }


def _load_state() -> dict[str, object]:
    try:
        loaded = json.loads(STATE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return _default_state()
    if not isinstance(loaded, dict):
        raise ValueError(
            f"mock-gh state at {STATE} must be a JSON object, got {type(loaded).__name__}"
        )
    return loaded


def _save_state(state: dict[str, object]) -> None:
    STATE.write_text(json.dumps(state), encoding="utf-8")


def _find_flag(args: list[str], *names: str) -> str | None:
    for i, arg in enumerate(args):
        if arg in names and i + 1 < len(args):
            return args[i + 1]
    return None


def _find_all_flags(args: list[str], *names: str) -> list[str]:
    values: list[str] = []
    i = 0
    while i < len(args):
        if args[i] in names and i + 1 < len(args):
            values.append(args[i + 1])
            i += 2
            continue
        i += 1
    return values


def _issue_labels_as_json(labels: list[str]) -> list[dict[str, str]]:
    return [{"name": name, "color": "ededed", "description": ""} for name in labels]


def _handle_issue(args: list[str], state: dict[str, object]) -> int:
    if not args:
        return 1
    action = args[0]
    issues = state.setdefault("issues", {})
    assert isinstance(issues, dict)

    if action == "create":
        title = _find_flag(args, "--title", "-t") or "Untitled issue"
        body = _find_flag(args, "--body", "-b") or ""
        body_file = _find_flag(args, "--body-file")
        if body_file:
            try:
                body = Path(body_file).read_text(encoding="utf-8")
            except OSError:
                body = ""
        labels = _find_all_flags(args, "--label", "-l")

        issue_num = int(state.get("next_issue", 1))
        state["next_issue"] = issue_num + 1
        issues[str(issue_num)] = {
            "title": title,
            "body": body,
            "state": "OPEN",
            "labels": labels,
        }
        _save_state(state)
        print(f"{REPO_URL}/issues/{issue_num}")
        return 0

    if action == "list":
        state_filter = (_find_flag(args, "--state") or "open").lower()
        required_label = _find_flag(args, "--label")
        search_query = _find_flag(args, "--search") or ""
        excluded_labels: set[str] = set()
        for token in search_query.split():
            if token.startswith("-label:") and len(token) > len("-label:"):
                excluded_labels.add(token[len("-label:") :])
        items: list[dict[str, object]] = []
        for num, raw in issues.items():
            if not isinstance(raw, dict):
                continue
            raw_state = str(raw.get("state", "OPEN")).upper()
            if state_filter != "all" and raw_state.lower() != state_filter:
                continue
            labels = raw.get("labels", [])
            if not isinstance(labels, list):
                labels = []
            label_names = [str(x) for x in labels]
            if required_label and required_label not in label_names:
                continue
            if excluded_labels and any(lbl in excluded_labels for lbl in label_names):
                continue
            items.append(
                {
                    "number": int(num),
                    "title": raw.get("title", ""),
                    "body": raw.get("body", ""),
                    "state": raw_state,
                    "labels": _issue_labels_as_json(label_names),
                    "url": f"{REPO_URL}/issues/{num}",
                }
            )
        print(json.dumps(items))
        return 0

    if action == "view":
        target = "1"
        if len(args) >= 2 and not args[1].startswith("-"):
            target = args[1]
        raw = issues.get(target)
        if not isinstance(raw, dict):
            print(f"Issue not found: {target}", file=sys.stderr)
            return 1
        labels = raw.get("labels", [])
        if not isinstance(labels, list):
            labels = []
        print(
            json.dumps(
                {
                    "number": int(target),
                    "title": raw.get("title", "Test issue"),
                    "body": raw.get("body", ""),
                    "state": raw.get("state", "OPEN"),
                    "labels": _issue_labels_as_json([str(x) for x in labels]),
                    "url": f"{REPO_URL}/issues/{target}",
                }
            )
        )
        return 0

    if action == "edit":
        if len(args) < 2:
            return 1
        target = args[1]
        raw = issues.get(target)
        if not isinstance(raw, dict):
            print(f"Issue not found: {target}", file=sys.stderr)
            return 1
        assert isinstance(raw, dict)
        labels = raw.setdefault("labels", [])
        if not isinstance(labels, list):
            labels = []
            raw["labels"] = labels

        add_labels = _find_all_flags(args, "--add-label")
        for label in add_labels:
            if label not in labels:
                labels.append(label)
        remove_labels = set(_find_all_flags(args, "--remove-label"))
        if remove_labels:
            raw["labels"] = [lbl for lbl in labels if lbl not in remove_labels]

        title = _find_flag(args, "--title")
        if title is not None:
            raw["title"] = title
        body_file = _find_flag(args, "--body-file")
        if body_file:
            try:
                raw["body"] = Path(body_file).read_text(encoding="utf-8")
            except OSError:
                pass

        _save_state(state)
        return 0

    if action == "close":
        if len(args) < 2:
            return 1
        target = args[1]
        raw = issues.get(target)
        if not isinstance(raw, dict):
            print(f"Issue not found: {target}", file=sys.stderr)
            return 1
        assert isinstance(raw, dict)
        raw["state"] = "CLOSED"
        _save_state(state)
        return 0

    if action == "comment":
        return 0

    return 1


def _handle_label(args: list[str], state: dict[str, object]) -> int:
    if not args:
        return 1
    action = args[0]
    labels = state.setdefault("labels", {})
    assert isinstance(labels, dict)

    if action == "list":
        search = _find_flag(args, "--search")
        names = [name for name in labels if not search or search in name]
        if "-q" in args:
            if names:
                print("\\n".join(names))
            return 0
        print(json.dumps([{"name": name} for name in names]))
        return 0

    if action == "create":
        if len(args) < 2:
            return 1
        name = args[1]
        labels[name] = {
            "color": _find_flag(args, "--color") or "ededed",
            "description": _find_flag(args, "--description") or "",
        }
        _save_state(state)
        return 0

    print(f"unsupported gh label action: {action}", file=sys.stderr)
    return 1


def _handle_repo(args: list[str]) -> int:
    if "-q" in args and ".nameWithOwner" in args:
        print("test/e2e-project")
        return 0
    print(json.dumps({"name": "e2e-project", "owner": {"login": "test"}}))
    return 0


def _handle_projects_body(args, state):
    payload = json.load(sys.stdin)
    query = payload["query"]
    variables = payload["variables"]
    log = os.environ.get("WADE_MOCK_PROJECTS_LOG")
    if log:
        with Path(log).open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(payload) + "\\n")
    board = state.get("projects")
    if not isinstance(board, dict):
        print(json.dumps({"errors": [{"message": "No project fixture"}]}))
        return 0
    def page(nodes):
        start = int(variables.get("after") or 0)
        end = start + 100
        return {
            "nodes": nodes[start:end],
            "pageInfo": {
                "hasNextPage": end < len(nodes),
                "endCursor": str(end) if end < len(nodes) else None,
            },
        }
    node_id = variables.get("id")
    if query.startswith("mutation"):
        number = variables.get("number")
        assert type(number) in (int, float), "fractional mutation must use JSON number"
        fields = {field["id"]: field for field in board["fields"]}
        assert fields[variables["field"]]["dataType"] == "NUMBER"
        writes = board.setdefault("writes", [])
        if board.get("fail_write_at") == len(writes):
            print("HTTP 503: ambiguous simulated transport outcome", file=sys.stderr)
            return 1
        writes.append(variables)
        values = board["values"].setdefault(variables["item"], [])
        values[:] = [value for value in values if value["field"]["id"] != variables["field"]]
        values.append({
            "__typename": "ProjectV2ItemFieldNumberValue",
            "field": {"id": variables["field"]}, "number": number,
        })
        _save_state(state)
        data = {"updateProjectV2ItemFieldValue": {"projectV2Item": {"id": variables["item"]}}}
    elif "projectV2(number:" in query:
        owner_kind = "organization" if "organization(login:" in query else "user"
        data = {owner_kind: {"projectV2": board["project"]}}
    elif "fields(first:" in query:
        data = {"node": {"id": board["project"]["id"], "fields": page(board["fields"])}}
    elif "items(first:" in query:
        board["reads"] = board.get("reads", 0) + 1
        if board.get("drift_before_apply") and board["reads"] == 2:
            board["items"][0]["content"]["title"] = "Concurrent edit"
        _save_state(state)
        data = {"node": {"id": board["project"]["id"], "items": page(board["items"])}}
    elif "fieldValues(first:" in query:
        data = {"node": {"id": node_id, "fieldValues": page(board["values"].get(node_id, []))}}
    else:
        data = {"node": next((item for item in board["items"] if item["id"] == node_id), None)}
    print(json.dumps({"data": data}))
    return 0

def _handle_api(args: list[str], state: dict[str, object]) -> int:
    if not args:
        return 1
    if args[:2] == ["--hostname", "github.com"] and args[-1].startswith(
        "repos/test/e2e-project/issues/"
    ):
        number = args[-1].rsplit("/", 1)[-1]
        item = state.get("issues", {}).get(number)
        if item is None:
            return 1
        payload = dict(item)
        payload.update(number=int(number), html_url=f"{REPO_URL}/issues/{number}",
                       labels=_issue_labels_as_json(item.get("labels", [])))
        print(json.dumps(payload))
        return 0
    # Authenticated, read-only API request.
    if args[0] == "user":
        print(json.dumps({"login": "e2e-user"}))
        return 0
    if args[0] != "graphql":
        return 1

    if _find_flag(args, "--input") == "-":
        return _handle_projects_body(args, state)

    return 1


def main() -> int:
    argv = sys.argv[1:]
    _log_invocation(argv)
    if not argv:
        return 0
    state = _load_state()

    if argv[0] == "--version":
        print("gh version 99.0.0 (mock)")
        return 0
    if argv[0] == "auth":
        print("Logged in to github.com")
        return 0
    if argv[0] == "issue":
        return _handle_issue(argv[1:], state)
    if argv[0] == "label":
        return _handle_label(argv[1:], state)
    if argv[0] == "repo":
        return _handle_repo(argv[1:])
    if argv[0] == "api":
        return _handle_api(argv[1:], state)

    print(f"mock-gh: unknown command: {argv[0]}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
"""
