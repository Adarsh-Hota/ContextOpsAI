"""Bounded safe input and atomic local artifact writes."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel
from yaml.nodes import MappingNode

MAX_INPUT_BYTES = 16 * 1024 * 1024


class UniqueKeyLoader(yaml.SafeLoader):
    def construct_mapping(self, node: MappingNode, deep: bool = False) -> dict[Any, Any]:
        self.flatten_mapping(node)
        result: dict[Any, Any] = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str):
                raise ValueError("YAML mapping keys must be strings")
            if key in result:
                raise ValueError(f"duplicate YAML key: {key!r}")
            result[key] = self.construct_object(value_node, deep=deep)
        return result


def read_text(path: Path, limit: int = MAX_INPUT_BYTES) -> str:
    if path.stat().st_size > limit:
        raise ValueError(f"input exceeds {limit} bytes: {path}")
    return path.read_bytes().decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")


def load_yaml(text: str) -> Any:
    if any(
        isinstance(token, (yaml.tokens.AliasToken, yaml.tokens.AnchorToken))
        for token in yaml.scan(text)
    ):
        raise ValueError("YAML aliases/anchors are not supported")
    return yaml.load(text, Loader=UniqueKeyLoader)


def unique_json_mapping(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def load_contract[Model: BaseModel](path: Path, model: type[Model]) -> Model:
    text = read_text(path)
    if path.suffix.lower() in {".yaml", ".yml"}:
        text = json.dumps(load_yaml(text), allow_nan=False)
    else:
        text = json.dumps(json.loads(text, object_pairs_hook=unique_json_mapping), allow_nan=False)
    payload = json.loads(text)
    if (
        model.model_fields.get("schema_version") is not None
        and model.model_fields["schema_version"].default == 2
        and isinstance(payload, dict)
        and "schema_version" not in payload
    ):
        raise ValueError("unsupported artifact: explicit schema_version 2 is required")
    # JSON mode permits arrays for immutable tuples without coercing scalar types.
    return model.model_validate_json(text)


def write_artifact(path: Path, value: BaseModel, *, overwrite: bool = False) -> None:
    """Publish a complete file; existing different artifacts require explicit overwrite."""
    payload = value.model_dump_json(indent=2) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.read_text(encoding="utf-8") == payload:
            return
        if not overwrite:
            raise ValueError(f"refusing to overwrite different artifact: {path}")
    fd, temporary = tempfile.mkstemp(prefix=".contextops-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        if overwrite:
            os.replace(temporary, path)
        else:
            # Hard-link publication is atomic and cannot replace a concurrent writer.
            try:
                os.link(temporary, path)
            except FileExistsError:
                if path.read_text(encoding="utf-8") != payload:
                    raise ValueError(f"concurrent artifact conflict: {path}") from None
    finally:
        Path(temporary).unlink(missing_ok=True)
