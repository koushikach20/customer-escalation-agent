"""Execute tools with bounded attempts and typed failure results."""

import asyncio
from collections.abc import Callable, Mapping
from inspect import isawaitable, iscoroutinefunction
from random import uniform
from time import perf_counter
from typing import Any

from core.contracts import ToolError, ToolErrorCode, ToolKind, ToolResult, ToolSpec

ToolCallable = Callable[..., Any]


class ToolFailure(Exception):
    """Carry a typed failure from a tool adapter to the executor."""

    def __init__(self, code: ToolErrorCode, message: str) -> None:
        super().__init__(message)
        self.error = ToolError(code=code, message=message)


async def _invoke(tool: ToolCallable, arguments: dict[str, Any]) -> Any:
    if iscoroutinefunction(tool):
        return await tool(**arguments)
    value = await asyncio.to_thread(tool, **arguments)
    return await value if isawaitable(value) else value


class ToolExecutor:
    """Run tool calls and require approval for writes at the execution boundary."""

    async def run(
        self,
        spec: ToolSpec,
        tool: ToolCallable,
        arguments: Mapping[str, Any],
        *,
        approved: bool = False,
        on_attempt: Callable[[int], None] | None = None,
    ) -> ToolResult:
        """Run a call with a per-attempt deadline and report total elapsed time."""
        started = perf_counter()
        try:
            call_arguments = dict(arguments)
            if spec.kind is ToolKind.WRITE:
                if approved is not True:
                    raise ToolFailure(ToolErrorCode.INVALID_INPUT, "Write requires approval")
                key = call_arguments.get("idempotency_key")
                if not isinstance(key, str) or not key.strip():
                    raise ToolFailure(ToolErrorCode.INVALID_INPUT, "Missing idempotency key")
                call_arguments["approved"] = approved
            data = await self._run_attempts(spec, tool, call_arguments, on_attempt)
            return ToolResult(
                tool=spec.name, ok=True, data=data, latency_ms=(perf_counter() - started) * 1000,
            )
        except ToolFailure as exc:
            error = exc.error
        except asyncio.CancelledError:
            error = ToolError(code=ToolErrorCode.INTERNAL, message="Tool execution cancelled")
        except Exception:
            error = ToolError(code=ToolErrorCode.INTERNAL, message="Tool execution failed")
        return ToolResult(
            tool=spec.name, ok=False, error=error, latency_ms=(perf_counter() - started) * 1000,
        )

    async def _run_attempts(
        self, spec: ToolSpec, tool: ToolCallable, arguments: dict[str, Any],
        on_attempt: Callable[[int], None] | None,
    ) -> dict[str, Any]:
        for attempt in range(spec.max_retries + 1):
            if on_attempt is not None:
                on_attempt(attempt + 1)
            try:
                data = await asyncio.wait_for(_invoke(tool, arguments), timeout=spec.timeout_s)
                if not isinstance(data, dict):
                    raise ToolFailure(ToolErrorCode.INTERNAL, "Tool returned invalid data")
                return data
            except asyncio.TimeoutError:
                failure = ToolFailure(ToolErrorCode.TIMEOUT, "Tool attempt timed out")
            except ToolFailure as exc:
                failure = exc
            except Exception:
                failure = ToolFailure(ToolErrorCode.INTERNAL, "Tool execution failed")

            if not failure.error.retryable or attempt == spec.max_retries:
                raise failure
            delay = 0.1 * 2 ** attempt
            await asyncio.sleep(delay + uniform(0, delay / 2))
        raise AssertionError("ToolSpec requires at least one attempt")
