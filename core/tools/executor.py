"""Execute tools with bounded attempts and typed failure results."""

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from inspect import isawaitable, iscoroutinefunction
from random import uniform
from time import perf_counter
from typing import Any

from core.audit import AuditUnavailable
from core.contracts import ToolError, ToolErrorCode, ToolKind, ToolResult, ToolSpec, new_id
from core.tools.authorization import WriteAuthorization, active_write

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


@dataclass(frozen=True)
class ToolAttempt:
    """One settled attempt as observed by the executor."""

    call_id: str
    tool: str
    number: int
    args: dict[str, Any]
    data: dict[str, Any] | None
    error: ToolError | None
    latency_seconds: float
    retry_delay_seconds: float


class ToolExecutor:
    """Run tool calls and require approval for writes at the execution boundary."""

    def __init__(self, *, on_outcome: Callable[[ToolAttempt], None] | None = None) -> None:
        self._on_outcome = on_outcome

    async def run(
        self,
        spec: ToolSpec,
        tool: ToolCallable,
        arguments: Mapping[str, Any],
        *,
        approved: bool = False,
        authorization: WriteAuthorization | None = None,
        on_attempt: Callable[[int], None] | None = None,
        on_failure: Callable[[int, ToolErrorCode], None] | None = None,
    ) -> ToolResult:
        """Run a call with a per-attempt deadline and report total elapsed time."""
        started = perf_counter()
        call_id = new_id("call")
        try:
            call_arguments = dict(arguments)
            if spec.kind is ToolKind.WRITE:
                if approved is not True:
                    raise ToolFailure(ToolErrorCode.INVALID_INPUT, "Write requires approval")
                key = call_arguments.get("idempotency_key")
                if not isinstance(key, str) or not key.strip():
                    raise ToolFailure(ToolErrorCode.INVALID_INPUT, "Missing idempotency key")
                if authorization is None or not authorization.matches(
                    spec.name, call_arguments, human=spec.requires_approval,
                ):
                    raise ToolFailure(ToolErrorCode.INVALID_INPUT, "Write requires approval scoped to its arguments")
                call_arguments["approved"] = approved
            token = active_write.set(authorization if spec.kind is ToolKind.WRITE else None)
            try:
                data = await self._run_attempts(spec, call_id, tool, call_arguments, on_attempt, on_failure)
            finally:
                active_write.reset(token)
            return ToolResult(
                call_id=call_id, tool=spec.name, ok=True, data=data, latency_ms=(perf_counter() - started) * 1000,
            )
        except AuditUnavailable:
            raise
        except ToolFailure as exc:
            error = exc.error
        except asyncio.CancelledError:
            error = ToolError(code=ToolErrorCode.INTERNAL, message="Tool execution cancelled")
        except Exception:
            error = ToolError(code=ToolErrorCode.INTERNAL, message="Tool execution failed")
        return ToolResult(
            call_id=call_id, tool=spec.name, ok=False, error=error, latency_ms=(perf_counter() - started) * 1000,
        )

    async def _run_attempts(
        self, spec: ToolSpec, call_id: str, tool: ToolCallable, arguments: dict[str, Any],
        on_attempt: Callable[[int], None] | None,
        on_failure: Callable[[int, ToolErrorCode], None] | None,
    ) -> dict[str, Any]:
        previous_end = None
        for attempt in range(spec.max_retries + 1):
            started = perf_counter()
            if on_attempt is not None:
                on_attempt(attempt + 1)
            try:
                data = await asyncio.wait_for(_invoke(tool, arguments), timeout=spec.timeout_s)
                if not isinstance(data, dict):
                    raise ToolFailure(ToolErrorCode.INTERNAL, "Tool returned invalid data")
                self._observe(spec, call_id, attempt, arguments, data, None, started, previous_end)
                return data
            except AuditUnavailable:
                raise
            except asyncio.TimeoutError:
                failure = ToolFailure(ToolErrorCode.TIMEOUT, "Tool attempt timed out")
            except ToolFailure as exc:
                failure = exc
            except Exception:
                failure = ToolFailure(ToolErrorCode.INTERNAL, "Tool execution failed")

            self._observe(spec, call_id, attempt, arguments, None, failure.error, started, previous_end)
            if on_failure is not None:
                on_failure(attempt + 1, failure.error.code)
            previous_end = perf_counter()
            if not failure.error.retryable or attempt == spec.max_retries:
                raise failure
            delay = 0.1 * 2 ** attempt
            await asyncio.sleep(delay + uniform(0, delay / 2))
        raise AssertionError("ToolSpec requires at least one attempt")


    def _observe(
        self, spec: ToolSpec, call_id: str, attempt: int, arguments: dict[str, Any],
        data: dict[str, Any] | None, error: ToolError | None, started: float,
        previous_end: float | None,
    ) -> None:
        if self._on_outcome is not None:
            args = {key: value for key, value in arguments.items() if key != "approved"}
            self._on_outcome(ToolAttempt(
                call_id, spec.name, attempt + 1, args, data, error, perf_counter() - started,
                started - previous_end if previous_end is not None else 0,
            ))
