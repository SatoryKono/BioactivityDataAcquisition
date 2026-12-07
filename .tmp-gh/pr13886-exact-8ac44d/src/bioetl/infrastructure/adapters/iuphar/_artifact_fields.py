"""Validate fields shared by pinned IUPHAR artifacts and receipts."""

from __future__ import annotations

import re
from collections.abc import Mapping


def require_sha256(value: object) -> str:
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise ValueError("expected a lowercase SHA-256 digest")
    return value


def text(document: Mapping[str, object], key: str) -> str:
    value = document.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"missing IUPHAR manifest field: {key}")
    return value


def header(
    document: Mapping[str, object], artifact: str, *, versions: tuple[int, ...] = (1,)
) -> None:
    version = document.get("schema_version")
    if (
        document.get("artifact") != artifact
        or type(version) is not int
        or version not in versions
    ):
        raise ValueError("unsupported IUPHAR artifact schema")
