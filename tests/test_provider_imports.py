"""Enforce the provider and HTTP import boundaries for evaluation code."""

import ast
import os
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROVIDER_MODULES = ("google.genai", "groq", "openai", "anthropic")
HTTP_MODULES = ("httpx", "requests", "urllib3", "aiohttp")
PROVIDER_ALLOWLIST = {"tests/test_llm.py"}
HTTP_ALLOWLIST = {
    "evaluation/guarded_transport.py",
    # These modules call the local mock API, not an LLM provider.
    "domain/refunds/tools/",
    "tests/test_tools.py",
    "tests/test_mock_backend_api.py",
}


def _imports(source: Path) -> Iterator[tuple[int, str]]:
    for node in ast.walk(ast.parse(source.read_bytes(), filename=str(source))):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            yield node.lineno, node.module
            for alias in node.names:
                yield node.lineno, f"{node.module}.{alias.name}"


def _matches(module: str, prefixes: tuple[str, ...]) -> bool:
    return any(module == prefix or module.startswith(f"{prefix}.") for prefix in prefixes)


def test_provider_and_agent_http_import_boundaries() -> None:
    """Keep provider SDKs in core and HTTP imports out of agent code."""
    violations = set()
    for directory, directories, files in os.walk(ROOT):
        directories[:] = [
            name for name in directories
            if not name.startswith(".") and name not in {"__pycache__", "node_modules", "results"}
        ]
        for filename in files:
            if not filename.endswith(".py"):
                continue
            source = Path(directory) / filename
            relative = source.relative_to(ROOT)
            path = relative.as_posix()
            agent_code = (
                bool({"evaluation", "agent", "agents"} & set(relative.parts[:-1]))
                or source.stem == "agent" or source.stem.endswith("_agent")
            )
            provider_allowed = path.startswith("core/llm/") or path in PROVIDER_ALLOWLIST
            http_allowed = path in HTTP_ALLOWLIST or path.startswith("domain/refunds/tools/")
            for line, module in _imports(source):
                if not provider_allowed and _matches(module, PROVIDER_MODULES):
                    violations.add(f"{path}:{line}: provider SDK import {module}")
                if agent_code and not http_allowed and _matches(module, HTTP_MODULES):
                    violations.add(f"{path}:{line}: agent HTTP import {module}")
    assert not violations, "\n".join(sorted(violations))
