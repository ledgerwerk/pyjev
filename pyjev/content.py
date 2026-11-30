"""Provider-neutral structured content types."""

from __future__ import annotations

from typing import TypeAlias

JSONScalar: TypeAlias = str | int | float | bool | None
JSONValue: TypeAlias = JSONScalar | list["JSONValue"] | dict[str, "JSONValue"]
Entry: TypeAlias = str | list[JSONValue] | dict[str, JSONValue] | None

JSONContent: TypeAlias = Entry
