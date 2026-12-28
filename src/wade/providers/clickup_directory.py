"""Explicit, read-only ClickUp setup discovery. Never expose raw account responses."""

from __future__ import annotations

import os
import re
from typing import Any

import httpx
from pydantic import SecretStr

from wade.models.preferences import Directory, DirectoryItem, DirectoryQuery
from wade.providers.clickup import MissingClickUpTokenError, _segment
from wade.utils.http import APIError, HTTPClient


def _rows(data: dict[str, Any], key: str) -> list[dict[str, Any]]:
    rows = data[key]
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError
    return rows


def _item(row: dict[str, Any], folder: str | None = None) -> DirectoryItem:
    if type(row["id"]) not in (str, int):
        raise ValueError
    return DirectoryItem(id=str(row["id"]), name=row["name"], folder=folder)


def _read(client: HTTPClient, query: DirectoryQuery) -> Directory:
    if query.list_id:
        data = client.get(f"/api/v2/list/{_segment(query.list_id)}")
        if str(data["id"]) != query.list_id:
            raise ValueError
        return Directory(
            kind="statuses",
            items=tuple(
                DirectoryItem(id=row["status"], name=row["status"], type=row.get("type"))
                for row in _rows(data, "statuses")
            ),
        )
    if query.space:
        path = f"/api/v2/space/{_segment(query.space)}"
        lists = [_item(row) for row in _rows(client.get(path + "/list"), "lists")]
        for folder in _rows(client.get(path + "/folder"), "folders"):
            data = folder
            if "lists" not in data:
                data = client.get(f"/api/v2/folder/{_segment(str(folder['id']))}/list")
            lists.extend(_item(row, folder["name"]) for row in _rows(data, "lists"))
        return Directory(kind="lists", items=tuple(lists))
    if query.workspace:
        spaces = client.get(f"/api/v2/team/{_segment(query.workspace)}/space")
        return Directory(kind="spaces", items=tuple(_item(row) for row in _rows(spaces, "spaces")))
    teams = client.get("/api/v2/team")
    return Directory(kind="workspaces", items=tuple(_item(row) for row in _rows(teams, "teams")))


def discover(
    query: DirectoryQuery,
    *,
    token_env: str = "CLICKUP_API_TOKEN",
    token: SecretStr | None = None,
    timeout: float = 10,
) -> Directory:
    """The caller selects one parent at a time. Never scan every list on startup."""
    if sum(bool(item) for item in (query.workspace, query.space, query.list_id)) > 1:
        raise ValueError("Select just one workspace, space or list to browse.")
    if not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", token_env):
        raise ValueError("Supply a token variable name, never its value.")
    key = token.get_secret_value() if token is not None else os.environ.get(token_env)
    if not key:
        message = (
            "Set CLICKUP_API_TOKEN"
            if token_env == "CLICKUP_API_TOKEN"
            else "Set the approved ClickUp token variable"
        )
        raise MissingClickUpTokenError(message + " before browsing ClickUp.")
    if not key.isascii() or not key.isprintable() or key.strip() != key:
        raise ValueError("Check the ClickUp token and try again.")
    try:
        with HTTPClient(
            base_url="https://api.clickup.com", headers={"Authorization": key}, timeout=timeout
        ) as client:
            result = _read(client, query)
            if token is not None and any(
                key in value
                for item in result.items
                for value in (item.id, item.name, item.type, item.folder)
                if value
            ):
                raise ValueError
            return result
    except APIError as exc:
        hint = {
            401: "Check your token.",
            403: "Check your workspace permissions.",
            404: "Check the selected item.",
            429: "Rate limited. Retry later.",
        }.get(exc.status_code, "Retry later.")
        raise ValueError(f"Cannot read ClickUp ({exc.status_code}). {hint}") from None
    except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
        raise ValueError(
            "Cannot read ClickUp. Check your access and selection, then retry."
        ) from None
