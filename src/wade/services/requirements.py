"""Resolve the requirements named by a brief, without following links recursively."""

from __future__ import annotations

import difflib
import hashlib
import re
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

from markdown_it import MarkdownIt

from wade.git.checkout import checkout_locations, origin_repository
from wade.git.delivery import committed_file
from wade.git.delivery_work import ancestor
from wade.git.repo import GitError
from wade.models.activity import Exclusions
from wade.models.recipe import Preview, ReferenceBase, Requirement, Requirements
from wade.models.run import PlanRun, ProposedTask
from wade.services import personal
from wade.utils import safe_state
from wade.utils.markdown import MarkdownStructureError

_LABEL = r"(?:prd|(?:product )?requirements?(?: doc(?:ument)?)?|spec(?:ification)?)"
_PREFIX = re.compile(rf"^{_LABEL}\s*:\s*", re.I)
_NAME = re.compile(rf"^{_LABEL}\s*:?$", re.I)
_INLINE_BYTES = 8 * 1024


def sources(brief: str) -> tuple[str, ...]:
    """Recognize explicit labels and Markdown links. Ignore examples and incidental links."""
    if not re.search(_LABEL, brief, re.I):
        return ()
    found: dict[str, None] = {}
    section = heading = 0
    for token in MarkdownIt("commonmark").parse(brief):
        if token.type == "heading_open":
            heading = int(token.tag[1:])
            if heading <= section:
                section = 0
        elif token.type == "heading_close":
            heading = 0
        if token.type != "inline":
            continue
        line = link = label = ""
        for child in token.children or []:
            if child.type == "link_open":
                link = str(child.attrGet("href") or "")
                label = ""
            elif child.type == "link_close":
                if link and (
                    section or _PREFIX.match(line.strip()) or _NAME.fullmatch(label.strip())
                ):
                    found[link] = None
                link = ""
                line = ""
            elif child.type in ("softbreak", "hardbreak"):
                line = ""
            elif child.type in ("text", "code_inline"):
                if link:
                    label += child.content
                    continue
                if child.type == "code_inline" and not line.strip() and not section:
                    continue
                line += child.content
                value = line.strip()
                if heading and _NAME.fullmatch(value):
                    section = heading
                if _PREFIX.match(value) or section:
                    path = _PREFIX.sub("", value).strip().strip("<>")
                    if (child.type == "code_inline" and path == child.content) or re.fullmatch(
                        r"(?:https?://\S+|[^\s\[\]]+\.(?:mdx?|txt|rst)(?:#\S+)?)", path, re.I
                    ):
                        found[path] = None
    return tuple(found)


def _location(root: Path, source: str, target: ReferenceBase) -> tuple[str, str] | None:
    path = unquote(source.split("#", 1)[0].split("?", 1)[0])
    revision = target.revision
    if path.startswith("https://github.com/"):
        repo = origin_repository(root)
        if not repo or not path.lower().startswith(f"https://{repo}/blob/"):
            return None
        relative = path[len(f"https://{repo}/blob/") :]
        if relative.startswith(target.base + "/"):
            path = relative[len(target.base) + 1 :]
        else:
            pin, _, path = relative.partition("/")
            if not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", pin) or not ancestor(
                root, pin, revision
            ):
                return None
            revision = pin
    if ":" in path or path.startswith("/") or "\\" in path or not path.isprintable():
        return None
    return PurePosixPath(path).as_posix(), revision


def read(
    root: Path, target: ReferenceBase, brief: str, *, extra: Exclusions | None = None
) -> Requirements:
    """Use only regular text blobs from the chosen base. Never read a writer's edits.

    `extra` holds filters that are not committed yet, for a page that already honors them.
    """
    return _read(root, target, sources(brief), extra)


def refresh(root: Path, target: ReferenceBase, documents: Requirements) -> Requirements:
    return _read(root, target, tuple(doc.source for doc in documents))


def _section(content: str, anchor: str) -> str:
    """Select one heading and its subsections, preserving the document's source text."""
    tokens = MarkdownIt("commonmark").parse(content)
    start = end = None
    level = 0
    for i, token in enumerate(tokens):
        if token.type != "heading_open" or token.map is None:
            continue
        depth = int(token.tag[1:])
        if start is not None and end is None and depth <= level:
            end = token.map[0]
        title = "".join(child.content for child in tokens[i + 1].children or [])
        if re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-") == anchor:
            if start is not None:
                raise MarkdownStructureError("Ambiguous heading")
            start, level = token.map[0], depth
    if start is None:
        raise MarkdownStructureError("Missing heading")
    return "".join(content.splitlines(keepends=True)[start:end])


def _read(
    root: Path, target: ReferenceBase, refs: tuple[str, ...], extra: Exclusions | None = None
) -> Requirements:
    if not refs:
        return ()
    root, common = checkout_locations(root)
    rules = personal.delivery_rules(common, target.config.exclude)
    if extra:
        rules = personal.combine(rules, extra)
    documents = []
    for source in refs:
        try:
            location = _location(root, source, target)
        except GitError:
            documents.append(Requirement(source=source, gap="Cannot verify the linked revision"))
            continue
        if location is None:
            documents.append(Requirement(source=source, gap="Needs a repository path or a reader"))
            continue
        path, revision = location
        if not personal.included(path, rules) or any(
            fnmatchcase(target.base, pattern) for pattern in rules.branches
        ):
            documents.append(Requirement(source=source, gap="Excluded"))
            continue
        suffix = PurePosixPath(path).suffix.lower()
        if suffix not in {".md", ".mdx", ".txt", ".rst"}:
            documents.append(Requirement(source=source, gap="Unsupported document type"))
            continue
        try:
            anchor = unquote(source.partition("#")[2]) if suffix in {".md", ".mdx"} else ""
            data = committed_file(root, revision, path)
            if data and b"\x00" not in data and (content := data.decode("utf-8")).strip():
                if anchor:
                    content = _section(content, anchor)
                    data = content.encode()
                version = hashlib.sha256(data).hexdigest()
                # Address the selected bytes rather than the live checkout. Saved plans
                # can be resumed and compared even after a source has been edited.
                filename = f"{version}{suffix}"
                saved = common / ".wade" / "requirements" / filename
                if (
                    not saved.exists() or saved.read_bytes() != data
                ) and not safe_state.atomic_write_state_file(
                    common, ("requirements",), filename, data, max_bytes=len(data)
                ):
                    raise OSError("Cannot save linked document")
                documents.append(
                    Requirement(
                        source=source,
                        version=version,
                        path=saved,
                        content=content if len(data) <= _INLINE_BYTES else "",
                    )
                )
                continue
            gap = (
                "Binary document"
                if data and b"\x00" in data
                else "Missing or empty on the selected base"
            )
        except UnicodeError:
            gap = "Needs UTF-8 text"
        except MarkdownStructureError:
            gap = "Cannot locate one Markdown heading for this link"
        except OSError:
            gap = "Cannot save a readable copy of this document"
        except GitError:
            gap = "Cannot read a regular file on the selected base"
        documents.append(Requirement(source=source, gap=gap))
    return tuple(documents)


def version(digest: str, documents: Requirements) -> str:
    if not documents:
        return digest
    value = hashlib.sha256(digest.encode())
    for document in documents:
        value.update(document.model_dump_json(exclude={"content", "path"}).encode())
    return value.hexdigest()


def texts(brief: Requirements, tasks: tuple[ProposedTask, ...]) -> dict[str, str]:
    """Share a single version across all tasks in a review or local plan record."""
    documents = {
        d.version: d.content
        for group in (brief, *(item.requirements for item in tasks))
        for d in group
        if d.version
    }
    return documents


def planning_brief(plan: PlanRun) -> str:
    if plan.approach:
        return f"{plan.brief}\n\nDeveloper's chosen approach\n{plan.approach}"
    return plan.brief


def plan_material(plan: PlanRun) -> str:
    remaining = texts(plan.requirements, plan.tasks)
    parts = [planning_brief(plan)]
    for label, group in (
        ("Brief", plan.requirements),
        *((t.filename, t.requirements) for t in plan.tasks),
    ):
        for document in group:
            parts.append(f"{label} · {summary(document)}")
            if document.version and (content := remaining.pop(document.version, None)):
                parts.append(content)
    return "\n\n".join(parts)


def plan_scope(plan: PlanRun) -> str:
    """A proposal may itself define the brief for a new task on another base."""
    digest = plan.scope_digest
    if plan.approach:
        digest = hashlib.sha256((digest + plan.approach).encode()).hexdigest()
    for item in plan.tasks:
        digest = version(digest, item.requirements)
    return digest


def agreement(request: Preview) -> str:
    """Plan review binds the brief. Code and checks also depend on the accepted plan."""
    if not request.plan:
        return request.scope_digest
    return hashlib.sha256((request.scope_digest + request.plan.content).encode()).hexdigest()


def summary(document: Requirement) -> str:
    path = f" · {document.path}" if document.path else ""
    return f"{document.source} · {document.gap or (document.version or '')[:12]}{path}"


def material(brief: str, documents: Requirements) -> str:
    return "\n\n".join([brief, *(f"{summary(d)}\n{d.content}".strip() for d in documents)])


def _snapshot(document: Requirement) -> str:
    """Large documents keep their original bytes in the saved copy."""
    if document.content or not document.path:
        return document.content
    try:
        data = document.path.read_bytes()
        if hashlib.sha256(data).hexdigest() == document.version:
            return data.decode()
    except (OSError, UnicodeError):
        pass
    return ""


def changes(before: Requirements, after: Requirements) -> str:
    """Show the actual change, including gaps, without redisplaying a newly excluded file."""
    old = {d.source: d for d in before}
    new = {d.source: d for d in after}
    lines = []
    for name in dict.fromkeys((*old, *new)):
        left, right = old.get(name), new.get(name)
        if left == right:
            continue
        if not left or not right or left.gap or right.gap:
            lines.append(f"{name} · {right.gap or 'now available' if right else 'removed'}")
            continue
        old_text, new_text = _snapshot(left), _snapshot(right)
        before_lines, after_lines = old_text.splitlines(), new_text.splitlines()
        if not old_text or not new_text or before_lines == after_lines:
            lines.append(f"{summary(left)} → {summary(right)}")
            continue
        lines.extend(
            difflib.unified_diff(
                before_lines,
                after_lines,
                fromfile=summary(left),
                tofile=summary(right),
                n=1,
                lineterm="",
            )
        )
    return "\n".join(lines)
