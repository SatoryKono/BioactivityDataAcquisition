"""Validate source EC tokens against their confirmed numeric levels."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import NamedTuple, cast


class SubclassReview(NamedTuple):
    accession: str
    component_id: str
    taxon: str
    label: str
    references: tuple[str, ...]
    form: str | None = None
    reaction_levels: tuple[tuple[int, ...], ...] = ()
    subgroup: str | None = None

    @property
    def codes(self) -> tuple[str, ...]:
        """Render verified EC levels, including a missing reaction number."""
        return tuple(
            ".".join(map(str, levels)) + (".-" if len(levels) == 3 else "")
            for levels in self.reaction_levels
        )


def raw_tokens(value: object) -> set[str]:
    """Read raw EC tokens from strings and nested source lists."""
    if isinstance(value, list):
        return set().union(*(raw_tokens(item) for item in value))
    if not isinstance(value, str):
        return set()
    if value.lstrip().startswith("["):
        return raw_tokens(json.loads(value))
    return _split_raw_tokens(value)


def _split_raw_tokens(value: str) -> set[str]:
    return {token.strip() for token in re.split(r"[|;,]", value) if token.strip()}


def supports_level(
    item: Mapping[str, object], raw: set[str], *, preliminary_allowed: bool
) -> int:
    """Return the confirmed group only when the source token supports it."""
    token = item["raw"]
    if not isinstance(token, str) or token not in raw:
        raise ValueError("parsed EC absent from the original source")
    levels = item["confirmed_levels"]
    depth = item["depth"]
    parts = token.split(".")
    if not _valid_depth(depth, levels, parts):
        raise ValueError("invalid EC depth")
    confirmed_depth = cast(int, depth)
    if not _valid_prefix(
        parts, confirmed_depth, preliminary_allowed=preliminary_allowed
    ):
        raise ValueError("EC depth must match the original numeric prefix")
    return _confirmed_group(parts, confirmed_depth, levels)


def _confirmed_group(parts: list[str], depth: int, levels: object) -> int:
    if levels != [".".join(parts[:index]) for index in range(1, depth + 1)]:
        raise ValueError("confirmed EC levels differ from the original token")
    return int(parts[0])


def _valid_depth(depth: object, levels: object, parts: list[str]) -> bool:
    return (
        type(depth) is int
        and 1 <= depth <= len(parts) <= 4
        and isinstance(levels, list)
    )


def _is_preliminary_suffix(depth: int, suffix: list[str]) -> bool:
    return (
        depth == 3
        and len(suffix) == 1
        and re.fullmatch(r"[nN][1-9]\d*", suffix[0], flags=re.ASCII) is not None
    )


def _is_ascii_digit(value: str) -> bool:
    return value.isascii() and value.isdigit()


def _valid_prefix(parts: list[str], depth: int, *, preliminary_allowed: bool) -> bool:
    if not all(_is_ascii_digit(part) for part in parts[:depth]):
        return False
    return _valid_suffix(parts[depth:], depth, preliminary_allowed=preliminary_allowed)


def _valid_suffix(suffix: list[str], depth: int, *, preliminary_allowed: bool) -> bool:
    if preliminary_allowed and _is_preliminary_suffix(depth, suffix):
        return True
    return all(part == "-" for part in suffix)
