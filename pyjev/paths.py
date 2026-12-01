"""Shared path syntax for structured output and state projection."""

from __future__ import annotations

import re

PathToken = str | int


class PathSyntaxError(ValueError):
    """A dotted key and array-index path is malformed."""


def parse_path(path: str, *, label: str = "path") -> list[PathToken]:
    """Parse dotted keys and nonnegative array indexes, such as ``items[2].id``."""
    if not isinstance(path, str) or not path:
        raise PathSyntaxError(f"{label} must be a nonempty string")
    tokens: list[PathToken] = []
    for segment in path.split("."):
        if not segment:
            raise PathSyntaxError(f"invalid {label} {path!r}")
        index = 0
        key_match = re.match(r"[^\[\]]+", segment)
        if key_match is not None:
            tokens.append(key_match.group())
            index = key_match.end()
        while index < len(segment):
            if segment[index] != "[":
                raise PathSyntaxError(f"invalid {label} {path!r}")
            end = segment.find("]", index + 1)
            if end < 0:
                raise PathSyntaxError(f"invalid {label} {path!r}")
            raw_index = segment[index + 1 : end]
            if not raw_index.isdigit():
                raise PathSyntaxError(f"{label} indexes must be nonnegative integers: {path!r}")
            tokens.append(int(raw_index))
            index = end + 1
    if not tokens:
        raise PathSyntaxError(f"{label} must select at least one key or index")
    return tokens
