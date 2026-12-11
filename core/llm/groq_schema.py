"""Build Groq strict schemas without altering local validation contracts."""

import re
from copy import deepcopy
from typing import Any

from pydantic import BaseModel

from core.llm.errors import LLMUnsupportedFormat

_KEYWORDS = {
    "$defs", "$ref", "additionalProperties", "anyOf", "default", "description", "enum",
    "exclusiveMaximum", "exclusiveMinimum", "items", "maxItems", "maxLength", "maximum",
    "minItems", "minLength", "minimum", "multipleOf", "pattern", "properties", "required",
    "title", "type",
}


class GroqSchemaUnsupported(LLMUnsupportedFormat):
    """A schema uses a feature outside the supported strict conversion."""


def _close_objects(node: dict[str, Any], path: str) -> None:
    if node.keys() - _KEYWORDS:
        raise GroqSchemaUnsupported(f"Groq strict schema has unsupported keywords at {path}")
    if "$ref" in node and not node["$ref"].startswith("#/$defs/"):
        raise GroqSchemaUnsupported(f"Groq strict schema needs a local definition at {path}")
    node.pop("default", None)
    if node.get("type") == "object":
        properties = node.get("properties")
        extra = node.get("additionalProperties")
        if not isinstance(properties, dict) or (extra is not None and extra is not False):
            raise GroqSchemaUnsupported(f"Groq strict schema cannot close an open dictionary at {path}")
        node["additionalProperties"] = False
        node["required"] = list(properties)
        for name, child in properties.items():
            _close_objects(child, f"{path}.{name}")
    for name, child in node.get("$defs", {}).items():
        _close_objects(child, f"{path}.$defs.{name}")
    if node.get("type") == "array":
        items = node.get("items")
        if not isinstance(items, dict) or not items:
            raise GroqSchemaUnsupported(f"Groq strict schema needs typed array items at {path}")
        _close_objects(items, f"{path}[]")
    if not any(key in node for key in ("type", "anyOf", "$ref", "enum")):
        raise GroqSchemaUnsupported(f"Groq strict schema needs an explicit type at {path}")
    for child in node.get("anyOf", ()):
        _close_objects(child, f"{path}.anyOf")


def strict_response_format(schema: type[BaseModel], original: dict[str, Any]) -> dict[str, Any]:
    """Require explicit fields, retain constraints, and reject unsupported shapes."""
    provider_schema = deepcopy(original)
    if provider_schema.get("type") != "object":
        raise GroqSchemaUnsupported("Groq strict schema needs an object at its root")
    _close_objects(provider_schema, "$")
    name = re.sub(r"[^a-zA-Z0-9_-]", "_", schema.__name__)[:64]
    return {"type": "json_schema", "json_schema": {"name": name, "strict": True, "schema": provider_schema}}
