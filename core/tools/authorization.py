"""Scope write authorization to a tool and its exact arguments."""

import json
from collections.abc import Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from hashlib import sha256
from typing import Any


def fingerprint(arguments: Mapping[str, Any]) -> str:
    """Hash JSON-compatible arguments in a stable order."""
    encoded = json.dumps(dict(arguments), sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(encoded.encode()).hexdigest()


def write_key(request_id: str, tool: str, arguments: Mapping[str, Any]) -> str:
    """Identify an authorized write across retries and restarts."""
    return f"{request_id}:{tool}:{fingerprint(arguments)}"


@dataclass(frozen=True)
class WriteAuthorization:
    """An application-issued grant for one exact write."""

    tool: str
    digest: str
    human: bool

    @classmethod
    def bind(cls, tool: str, arguments: Mapping[str, Any], *, human: bool) -> "WriteAuthorization":
        """Bind the application authorization to validated arguments."""
        return cls(tool, fingerprint(arguments), human)

    def matches(self, tool: str, arguments: Mapping[str, Any], *, human: bool) -> bool:
        """Check the scope and approval class of a dispatch."""
        return self.tool == tool and self.human == human and self.digest == fingerprint(arguments)


active_write: ContextVar[WriteAuthorization | None] = ContextVar("active_write", default=None)
