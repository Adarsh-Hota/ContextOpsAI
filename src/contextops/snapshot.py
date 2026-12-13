"""Load a real repository into a complete immutable context snapshot."""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Literal

from pydantic import Field

from contextops.contracts import (
    ConfigurationFile,
    Contract,
    Document,
    EvaluationCase,
    Identifier,
    Risk,
    Section,
    Snapshot,
    fingerprint,
)
from contextops.files import load_contract, load_yaml, read_text

MARKER = re.compile(r"^<!--\s*contextops:section=([a-z][a-z0-9-]{0,79})\s*-->\s*$")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


class SourceMetadata(Contract):
    schema_version: Literal[1] = 1
    id: Identifier
    risk: Risk
    title: str = Field(min_length=1)


def contained_files(root: Path, directory: str) -> list[Path]:
    location = root / directory
    if not location.exists():
        return []
    candidates = sorted(location.rglob("*")) if location.is_dir() else [location]
    for path in [location, *candidates]:
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            raise ValueError(f"symlink or escaped input is not supported: {path}")
    return [p for p in candidates if p.is_file() and "__pycache__" not in p.parts]


def parse_document(path: Path, root: Path) -> Document:
    raw = read_text(path, limit=1024 * 1024)
    return parse_document_text(raw, path.relative_to(root).as_posix())


def parse_document_text(raw: str, path: str) -> Document:
    lines = raw.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        raise ValueError(f"source requires YAML front matter: {path}")
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:
        raise ValueError(f"unclosed front matter: {path}")
    metadata = SourceMetadata.model_validate_json(json.dumps(load_yaml("".join(lines[1:end]))))
    sections: list[Section] = []
    current_id = "preamble"
    body: list[str] = []
    seen: set[str] = set()
    fence_char: str | None = None
    fence_size = 0
    for line in lines[end + 1 :]:
        fence = FENCE.match(line)
        if fence:
            marker = fence.group(1)
            if fence_char is None:
                fence_char, fence_size = marker[0], len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_size:
                if not line[fence.end() :].strip():
                    fence_char = None
            body.append(line)
            continue
        match = MARKER.fullmatch(line.rstrip("\n")) if fence_char is None else None
        if match:
            if current_id in seen and not "".join(body).strip():
                raise ValueError(f"empty section in {path}")
            if body:
                sections.append(Section(id=current_id, text="".join(body)))
            current_id = match.group(1)
            if current_id in seen or current_id == "preamble":
                raise ValueError(f"duplicate/reserved section ID in {path}: {current_id}")
            seen.add(current_id)
            body = []
        else:
            if fence_char is None and "contextops:section=" in line:
                raise ValueError(f"malformed section marker in {path}")
            body.append(line)
    if body:
        sections.append(Section(id=current_id, text="".join(body)))
    elif seen:
        raise ValueError(f"empty final section in {path}")
    if not seen:
        raise ValueError(f"source requires explicit section IDs: {path}")
    if any(not s.text.strip() for s in sections if s.id != "preamble"):
        raise ValueError(f"empty section in {path}")
    return Document(
        id=metadata.id,
        path=path,
        title=metadata.title,
        risk=metadata.risk,
        text=raw,
        sections=tuple(sections),
    )


def build_snapshot(root: Path, revision: str) -> Snapshot:
    root = root.resolve(strict=True)
    knowledge = contained_files(root, "knowledge")
    unsupported = [p for p in knowledge if p.suffix.lower() != ".md"]
    if unsupported:
        raise ValueError(f"only Markdown sources are supported: {unsupported[0]}")
    documents = tuple(sorted((parse_document(p, root) for p in knowledge), key=lambda d: d.id))
    case_files = contained_files(root, "evals/cases")
    if any(p.suffix.lower() not in {".json", ".yaml", ".yml"} for p in case_files):
        raise ValueError("evaluation files must be JSON or YAML")
    cases = tuple(
        sorted((load_contract(p, EvaluationCase) for p in case_files), key=lambda c: c.id)
    )
    case_manifest = tuple(
        ConfigurationFile(
            path=p.relative_to(root).as_posix(), content_hash=fingerprint(read_text(p))
        )
        for p in case_files
    )
    # Inventory all repository inputs, including unknown executable/configuration paths.
    # Local credentials, caches, planning documents, and generated artifacts are not inputs.
    excluded = {
        ".git",
        ".venv",
        ".cache",
        ".contextops",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        "__pycache__",
        "docs",
        ".agents",
        ".codex",
        ".aws",
        "node_modules",
        ".terraform",
        "dist",
        "build",
    }
    config_paths: list[Path] = []

    def fail_walk(error: OSError) -> None:
        raise error

    for directory, folders, filenames in os.walk(root, followlinks=False, onerror=fail_walk):
        cache_folders = {
            "__pycache__",
            "node_modules",
            ".terraform",
            ".pytest_cache",
            ".ruff_cache",
            ".mypy_cache",
        }
        ignored = excluded if Path(directory) == root else cache_folders
        folders[:] = sorted(f for f in folders if f not in ignored)
        for folder in folders:
            path = Path(directory) / folder
            if path.is_symlink() or not path.resolve().is_relative_to(root):
                raise ValueError(f"symlink or escaped input is not supported: {path}")
        for name in sorted(filenames):
            path = Path(directory) / name
            relative = path.relative_to(root).as_posix()
            if (
                relative in {"README.md", "AGENTS.md", "LICENSE", "LICENSE.md"}
                or name.startswith(".env")
                or path.suffix in {".pyc", ".pem", ".key"}
            ):
                continue
            if relative.startswith(("knowledge/", "evals/cases/")):
                continue
            if path.is_symlink() or not path.resolve().is_relative_to(root):
                raise ValueError(f"symlink or escaped input is not supported: {path}")
            if path.stat().st_size > 16 * 1024 * 1024:
                raise ValueError(f"repository input exceeds 16 MiB: {path}")
            config_paths.append(path)
    config = tuple(
        ConfigurationFile(
            path=p.relative_to(root).as_posix(),
            content_hash=hashlib.sha256(p.read_bytes()).hexdigest(),
        )
        for p in sorted(config_paths)
    )
    payload = {
        "schema_version": 2,
        "parser_version": "markdown-sections-v2",
        "revision": revision,
        "documents": [d.model_dump(mode="json") for d in documents],
        "cases": [c.model_dump(mode="json") for c in cases],
        "configuration": [c.model_dump(mode="json") for c in config],
        "case_files": [c.model_dump(mode="json") for c in case_manifest],
    }
    content = {k: v for k, v in payload.items() if k != "revision"}
    payload["content_id"] = fingerprint(content)
    return Snapshot.model_validate_json(
        json.dumps({**payload, "snapshot_id": fingerprint(payload)})
    )
