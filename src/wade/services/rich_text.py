"""Markdown as a small tree of known pieces. Nothing in it can become markup or script."""

from __future__ import annotations

import re
from typing import get_args

from markdown_it import MarkdownIt
from markdown_it.tree import SyntaxTreeNode

from wade.models.reading import Document, Rich

_MARKDOWN = MarkdownIt("commonmark").enable(["table", "strikethrough"])
_KNOWN = get_args(Rich.model_fields["tag"].annotation)
_NAMES = {"code_inline": "code", "fence": "pre", "code_block": "pre", "hardbreak": "br"}
_TAG = re.compile(r"<!--.*?(-->|$)|</?[a-zA-Z][^<>]*>", re.DOTALL)
_ADDRESS = re.compile(r"https://[^\s<>\"'`]+[^\s<>\"'`.,;:!?)\]}*]")
_BOX = re.compile(r"^\[([ xX])\] ")


def _text(value: str, *, linked: bool) -> list[str | Rich]:
    """GitHub links a bare address, so people write them that way."""
    if linked:
        return [value] if value else []
    found: list[str | Rich] = []
    at = 0
    for match in _ADDRESS.finditer(value):
        found += [value[at : match.start()], Rich(tag="a", href=match[0], children=(match[0],))]
        at = match.end()
    return [part for part in (*found, value[at:]) if part]


def _inside(node: SyntaxTreeNode, *, linked: bool = False) -> tuple[str | Rich, ...]:
    return tuple(part for child in node.children for part in _read(child, linked=linked))


def _read(node: SyntaxTreeNode, *, linked: bool) -> list[str | Rich]:
    kind = node.type
    if kind == "text":
        return _text(node.content, linked=linked)
    if kind == "softbreak":
        return ["\n"]  # A tracker shows it as a new line, and a plan as a space.
    if kind in ("html_block", "html_inline"):
        # Trackers accept a few tags, such as <details>. Keep what they say.
        return _text(_TAG.sub("", node.content).strip("\n"), linked=linked)
    if kind == "image":
        label = "Image · " + (node.content or "without a description")
        return [Rich(tag="a", href=str(node.attrs.get("src", "")), children=(label,))]
    if kind in ("code_inline", "fence", "code_block"):
        return [Rich(tag="code" if kind == "code_inline" else "pre", children=(node.content,))]
    if kind == "link":
        return [
            Rich(
                tag="a",
                href=str(node.attrs.get("href", "")),
                children=_inside(node, linked=True),
            )
        ]
    children = _inside(node, linked=linked)
    tag = _NAMES.get(kind, node.tag)
    if kind == "list_item" and children:
        children = _boxed(children)
    if node.hidden or tag not in _KNOWN:
        return list(children)  # A tight list has no paragraphs. Others only group.
    start = node.attrs.get("start") if kind == "ordered_list" else None
    return [Rich(tag=tag, start=int(start) if start is not None else None, children=children)]


def _boxed(children: tuple[str | Rich, ...]) -> tuple[str | Rich, ...]:
    first, *rest = children
    if isinstance(first, Rich):
        if first.tag != "p" or not first.children:
            return children
        return (first.model_copy(update={"children": _boxed(first.children)}), *rest)
    return (_BOX.sub(lambda m: "☐ " if m[1] == " " else "☑ ", first), *rest)


def read(text: str) -> Document:
    return Document(blocks=_inside(SyntaxTreeNode(_MARKDOWN.parse(text))))
