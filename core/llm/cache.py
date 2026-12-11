"""On-disk cache for validated LLM responses."""

import hashlib
import json
from dataclasses import asdict
from pathlib import Path
from tempfile import NamedTemporaryFile

from core.llm.base import LLMResponse, LLMResult, ModelT


class DiskCache:
    """Store successful responses as atomic JSON files."""

    def __init__(self, directory: Path) -> None:
        self._directory = directory

    @staticmethod
    def key(
        provider: str, model: str, system: str, user: str, schema: str, temperature: float = 0,
        *, native_format: str | None = None,
    ) -> str:
        """Hash every input that can change the response."""
        identity = [provider, model, system, user, schema, temperature]
        if native_format is not None:
            identity.append(native_format)
        data = json.dumps(identity)
        return hashlib.sha256(data.encode("utf-8")).hexdigest()

    def get(self, key: str, schema: type[ModelT]) -> LLMResult[ModelT] | None:
        """Read and revalidate an entry, treating unreadable entries as misses."""
        try:
            payload = json.loads((self._directory / f"{key}.json").read_text(encoding="utf-8"))
            return LLMResult.validate(LLMResponse(**payload), schema)
        except (OSError, ValueError, TypeError):
            return None

    def put(self, key: str, response: LLMResponse) -> None:
        """Replace an entry atomically and allow generation if caching fails."""
        temporary: Path | None = None
        try:
            self._directory.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(
                dir=self._directory, mode="w", encoding="utf-8", delete=False
            ) as handle:
                temporary = Path(handle.name)
                json.dump(asdict(response), handle)
            temporary.replace(self._directory / f"{key}.json")
        except OSError:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
