"""Validated HTTP adapters for the mock enterprise backend."""

from typing import Any
from urllib.parse import quote

import httpx
from pydantic import ValidationError

from core.config import Settings
from core.contracts import ToolErrorCode
from core.tools.executor import ToolFailure
from core.tools.authorization import active_write
from domain.refunds.contracts import TOOL_IO, TOOL_SPECS

_STATUS_CODES = {
    400: ToolErrorCode.INVALID_INPUT,
    404: ToolErrorCode.NOT_FOUND,
    409: ToolErrorCode.CONFLICT,
    422: ToolErrorCode.INVALID_INPUT,
    503: ToolErrorCode.UNAVAILABLE,
    504: ToolErrorCode.TIMEOUT,
}


class BackendTools:
    """Dispatch tool inputs to the mock API and validate the response shape."""

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._settings = settings
        self._transport = transport

    async def call(
        self,
        name: str,
        method: str,
        path: str,
        path_field: str | None = None,
        /,
        *,
        approved: bool = False,
        **arguments: Any,
    ) -> dict[str, Any]:
        """Validate inputs, send the request, and return JSON-compatible output."""
        method = method.upper()
        if method not in {"GET", "POST"}:
            raise ToolFailure(ToolErrorCode.INVALID_INPUT, "Unsupported HTTP method")
        authorization = active_write.get()
        if method == "POST" and (
            approved is not True or authorization is None
            or not authorization.matches(name, arguments, human=TOOL_SPECS[name].requires_approval)
        ):
            raise ToolFailure(ToolErrorCode.INVALID_INPUT, "Write requires approval")

        input_model, output_model = TOOL_IO[name]
        try:
            payload = input_model.model_validate(arguments).model_dump(mode="json")
        except ValidationError as exc:
            raise ToolFailure(ToolErrorCode.INVALID_INPUT, "Invalid tool arguments") from exc

        if path_field is not None:
            path = path.format(id=quote(payload.pop(path_field), safe=""))
        headers = {}
        if key := self._settings.mock_backend_api_key:
            headers["X-API-Key"] = key.get_secret_value()
        if method == "POST":
            headers["Idempotency-Key"] = payload.pop("idempotency_key")

        try:
            async with httpx.AsyncClient(
                base_url=self._settings.mock_backend_url,
                timeout=self._settings.mock_backend_client_timeout,
                transport=self._transport,
                headers=headers,
                trust_env=False,
            ) as client:
                if method == "GET":
                    response = await client.get(path, params=payload)
                else:
                    response = await client.post(path, json=payload)
        except httpx.TimeoutException as exc:
            raise ToolFailure(ToolErrorCode.TIMEOUT, "Mock backend timed out") from exc
        except (httpx.NetworkError, httpx.ProxyError) as exc:
            raise ToolFailure(ToolErrorCode.UNAVAILABLE, "Mock backend unavailable") from exc
        except httpx.HTTPError as exc:
            raise ToolFailure(ToolErrorCode.INTERNAL, "Mock backend request failed") from exc

        if not response.is_success:
            code = _STATUS_CODES.get(response.status_code, ToolErrorCode.INTERNAL)
            raise ToolFailure(code, f"Mock backend returned HTTP {response.status_code}")
        try:
            return output_model.model_validate_json(response.content).model_dump(mode="json")
        except ValidationError as exc:
            raise ToolFailure(ToolErrorCode.INTERNAL, "Invalid mock backend response") from exc
