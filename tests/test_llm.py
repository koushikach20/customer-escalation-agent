"""Exercise provider adapters, routing and smoke safeguards without network calls."""

from contextlib import ExitStack
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from groq import BadRequestError
from pydantic import BaseModel
from pydantic import Field

from core.config import Settings
from core.llm import gemini, groq_client
from core.llm.base import JSONProvider, LLMResponse, observe_provider_usage
from core.llm.errors import (
    LLMAuthenticationFailed,
    LLMInvalidConfiguration,
    LLMInvalidOutput,
    LLMRateLimited,
    LLMTimeout,
    LLMUnavailable,
    LLMUnknownFailure,
    LLMUnsupportedFormat,
)
from core.llm.fake import FakeLLM
from core.llm.groq_schema import strict_response_format
from core.llm.providers import open_providers
from core.llm.router import FallbackLLM
from core.llm.telemetry import RequestTelemetry
from evaluation.budget import LLMCallBudget, LLMCallLimitReached, active_budget
from evaluation.guarded_transport import GuardedTransport, evaluation_adapters
from service import main as service_main
from tools import smoke_llm
from agent.resolution import DraftResolution
from core.contracts import VerifierReport
from domain.refunds.contracts import ParsedIntent


class Answer(BaseModel):
    """Minimal schema for testing JSON validation."""

    count: int


GOOD = '{"count": 3}'
BAD = '{"count": "invalid"}'
FakeUpstreams = tuple[list[str], dict[str, list[str | None]], dict[str, httpx.MockTransport]]


def fake_sdk(
    monkeypatch: pytest.MonkeyPatch, provider: str, outputs: list[str]
) -> tuple[type[JSONProvider], Mock, Mock]:
    """Replace the chosen SDK client with scripted responses."""
    if provider == "gemini":
        request = Mock(side_effect=[
            SimpleNamespace(text=output, usage_metadata=None) for output in outputs
        ])
        constructor = Mock(return_value=SimpleNamespace(
            models=SimpleNamespace(generate_content=request)
        ))
        monkeypatch.setattr(gemini.genai, "Client", constructor)
        return gemini.GeminiLLM, request, constructor

    request = Mock(side_effect=[
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=output))], usage=None)
        for output in outputs
    ])
    constructor = Mock(return_value=SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=request))
    ))
    monkeypatch.setattr(groq_client, "Groq", constructor)
    return groq_client.GroqLLM, request, constructor


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Provide test credentials and an isolated cache directory."""
    return Settings(
        gemini_api_key="test-key", gemini_model="test-gemini",
        groq_api_key="test-key", groq_model="test-groq",
        llm_cache_dir=tmp_path, llm_cache=False,
    )


@pytest.mark.parametrize("provider", ["gemini", "groq"])
def test_repair_sends_validation_error(
    monkeypatch: pytest.MonkeyPatch, settings: Settings, provider: str
) -> None:
    """Check that each adapter sends validation details when repairing output."""
    adapter, request, constructor = fake_sdk(monkeypatch, provider, [BAD, GOOD])
    result = adapter(settings).generate_json("system", "user", Answer)
    assert (result.parsed.count, result.raw_text, result.provider) == (3, GOOD, provider)
    assert request.call_count == 2
    arguments = request.call_args.kwargs
    assert arguments["model"] == f"test-{provider}"
    assert constructor.call_args.kwargs["api_key"] == "test-key"
    if provider == "gemini":
        prompt = arguments["config"].system_instruction
        assert arguments["config"].response_mime_type == "application/json"
        assert constructor.call_args.kwargs["http_options"].retry_options.attempts == 1
    else:
        prompt = arguments["messages"][0]["content"]
        assert arguments["response_format"] == {"type": "json_object"}
        assert constructor.call_args.kwargs["max_retries"] == 0
    assert "failed validation" in prompt
    assert "int_parsing" in prompt


@pytest.mark.parametrize("provider", ["gemini", "groq"])
def test_invalid_output_stops_after_one_repair(
    monkeypatch: pytest.MonkeyPatch, settings: Settings, provider: str
) -> None:
    """Check that a second invalid response raises without another repair."""
    adapter, request, _ = fake_sdk(monkeypatch, provider, ["not JSON", BAD])
    with pytest.raises(LLMInvalidOutput) as failure:
        adapter(settings).generate_json("system", "user", Answer)
    assert failure.value.response.raw_text == BAD
    assert request.call_count == 2


def test_cache_hit_across_instances(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> None:
    """Verify that clients share disk entries and temperature affects the key."""
    adapter, request, _ = fake_sdk(monkeypatch, "gemini", [GOOD, GOOD])
    settings = settings.model_copy(update={"llm_cache": True})
    result = adapter(settings).generate_json("system", "user", Answer)
    assert adapter(settings).generate_json("system", "user", Answer) == result
    assert request.call_count == 1
    adapter(settings).generate_json("system", "user", Answer, temperature=0.5)
    assert request.call_count == 2


def test_groq_repairs_rejected_json(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> None:
    """Check that a Groq JSON rejection triggers one repair."""
    adapter, request, _ = fake_sdk(monkeypatch, "groq", [GOOD])
    valid_response = next(request.side_effect)
    rejection = BadRequestError(
        "Invalid JSON",
        response=httpx.Response(400, request=httpx.Request("POST", "https://example.invalid")),
        body={"code": "json_validate_failed", "failed_generation": "invalid"},
    )
    request.side_effect = [rejection, valid_response]
    assert adapter(settings).generate_json("system", "user", Answer).parsed.count == 3
    assert request.call_count == 2


def test_fallback_after_primary_retries() -> None:
    """Verify the retry delays and one fallback invocation on primary failure."""
    waits: list[float] = []
    primary = FakeLLM([LLMTimeout(), LLMUnavailable(), LLMUnavailable()])
    fallback = FakeLLM([GOOD], provider="groq")
    router = FallbackLLM(primary, fallback, wait=waits.append)
    assert router.generate_json("system", "user", Answer).provider == "groq"
    assert len(primary.calls) == 3
    assert len(fallback.calls) == 1
    assert waits == [0.25, 0.5]


def test_both_providers_fail() -> None:
    """Verify that the router raises when neither provider answers."""
    primary = FakeLLM([LLMUnavailable()] * 3)
    fallback = FakeLLM([LLMTimeout()])
    with pytest.raises(LLMTimeout):
        FallbackLLM(primary, fallback, wait=Mock()).generate_json("system", "user", Answer)
    assert len(primary.calls) == 3
    assert len(fallback.calls) == 1


def test_force_primary_down() -> None:
    """Verify that fault injection skips the primary."""
    primary = FakeLLM([])
    fallback = FakeLLM([GOOD], provider="groq")
    router = FallbackLLM(primary, fallback, force_primary_down=True)
    assert router.generate_json("system", "user", Answer).provider == "groq"
    assert not primary.calls


def test_primary_invalid_output_is_not_retried() -> None:
    """Verify that invalid output propagates without a router retry or fallback."""
    primary = FakeLLM([BAD])
    fallback = FakeLLM([])
    with pytest.raises(LLMInvalidOutput):
        FallbackLLM(primary, fallback, wait=Mock()).generate_json("system", "user", Answer)
    assert len(primary.calls) == 1
    assert not fallback.calls


def test_smoke_requires_live_opt_in(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify that the smoke command exits before loading settings without opt-in."""
    settings_loader = Mock(side_effect=AssertionError("settings must not load"))
    monkeypatch.setattr(Settings, "from_env", settings_loader)
    with pytest.raises(SystemExit, match="2"):
        smoke_llm.main([])
    settings_loader.assert_not_called()


def test_smoke_bounds_calls_even_on_invalid_output(
    monkeypatch: pytest.MonkeyPatch, settings: Settings, capsys: pytest.CaptureFixture[str],
    fake_upstreams: FakeUpstreams,
) -> None:
    """Verify that a targeted smoke repair cannot exceed the HTTP cap."""
    monkeypatch.setattr(Settings, "from_env", lambda: settings)
    calls, outputs, upstreams = fake_upstreams
    outputs["groq"] = [BAD]
    monkeypatch.setattr(smoke_llm, "evaluation_adapters", partial(evaluation_adapters, **upstreams))
    assert smoke_llm.main([
        "--live", "--provider", "groq", "--cases", "S1", "S7", "--max-llm-calls", "1", "--no-cache",
    ]) == 1
    assert calls == ["groq"]
    output = capsys.readouterr().out
    assert "provider=groq model=test-groq" in output
    assert "blocked=True" in output and "HTTP dispatches: 1/1" in output
    assert "S7" not in output and "gemini" not in output


@pytest.fixture
def fake_upstreams() -> FakeUpstreams:
    """Record actual HTTP dispatches and return provider-shaped responses."""
    calls = []
    outputs: dict[str, list[str | None]] = {"gemini": [GOOD] * 4, "groq": [GOOD] * 4}

    def gemini_response(request: httpx.Request) -> httpx.Response:
        calls.append("gemini")
        output = outputs["gemini"].pop(0)
        if output is None:
            return httpx.Response(503, json={
                "error": {"code": 503, "message": "Unavailable", "status": "UNAVAILABLE"}
            })
        return httpx.Response(200, json={
            "candidates": [{"content": {"parts": [{"text": output}], "role": "model"}}]
        })

    def groq_response(request: httpx.Request) -> httpx.Response:
        calls.append("groq")
        output = outputs["groq"].pop(0)
        return httpx.Response(200, json={
            "choices": [{"message": {"content": output, "role": "assistant"}}]
        })

    return calls, outputs, {
        "gemini_upstream": httpx.MockTransport(gemini_response),
        "groq_upstream": httpx.MockTransport(groq_response),
    }


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize("limit", [0, 1])
def test_adapter_transports_share_budget(
    settings: Settings, fake_upstreams: FakeUpstreams, index: int, limit: int,
) -> None:
    """Block either adapter when the shared budget has no remaining slots."""
    calls, _, upstreams = fake_upstreams
    budget = LLMCallBudget(limit)
    token = active_budget.set(budget)
    try:
        with evaluation_adapters(settings, **upstreams) as adapters:
            if limit:
                assert adapters[index].generate_json("sys", "user", Answer).parsed.count == 3
            blocked = adapters[1 - index] if limit else adapters[index]
            with pytest.raises(LLMCallLimitReached):
                blocked.generate_json("sys", "user", Answer)
            assert calls == ([adapters[index].provider] if limit else [])
    finally:
        active_budget.reset(token)
    assert (budget.calls, budget.blocked) == (limit, True)


def test_transport_raises_budget_exception_before_forwarding() -> None:
    """Reject an exhausted request before it reaches the upstream transport."""
    upstream = Mock(spec=httpx.BaseTransport)
    transport = GuardedTransport(LLMCallBudget(0), upstream)
    with pytest.raises(LLMCallLimitReached):
        transport.handle_request(httpx.Request("POST", "https://example.invalid"))
    upstream.handle_request.assert_not_called()


@pytest.mark.parametrize("index", [0, 1])
def test_repair_reserves_its_own_slot(
    settings: Settings, fake_upstreams: FakeUpstreams, index: int,
) -> None:
    """Count the initial request and schema repair as separate calls."""
    calls, outputs, upstreams = fake_upstreams
    budget = LLMCallBudget(2)
    token = active_budget.set(budget)
    try:
        with evaluation_adapters(settings, **upstreams) as adapters:
            adapter = adapters[index]
            outputs[adapter.provider] = [BAD, GOOD]
            assert adapter.generate_json("sys", "user", Answer).parsed.count == 3
            assert calls == [adapter.provider] * 2
    finally:
        active_budget.reset(token)
    assert (budget.calls, budget.blocked) == (2, False)


@pytest.mark.parametrize("limit", [3, 4])
def test_router_retries_and_fallback_share_budget(
    settings: Settings, fake_upstreams: FakeUpstreams, limit: int,
) -> None:
    """Count each primary attempt and require a remaining slot for fallback."""
    calls, outputs, upstreams = fake_upstreams
    outputs["gemini"] = [None] * 3
    budget = LLMCallBudget(limit)
    token = active_budget.set(budget)
    try:
        with evaluation_adapters(settings, **upstreams) as (primary, fallback):
            router = FallbackLLM(primary, fallback, wait=Mock())
            if limit == 3:
                with pytest.raises(LLMCallLimitReached):
                    router.generate_json("sys", "user", Answer)
            else:
                assert router.generate_json("sys", "user", Answer).provider == "groq"
    finally:
        active_budget.reset(token)
    assert calls == ["gemini"] * 3 + (["groq"] if limit == 4 else [])
    assert (budget.calls, budget.blocked) == (limit, limit == 3)


@pytest.mark.parametrize("primary,fallback", [
    ("gemini", "groq"), ("groq", "gemini"), ("gemini", "none"), ("groq", "none"),
])
def test_configured_order_in_service_and_guard(
    settings: Settings, primary: str, fallback: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Service and evaluation share construction and leave disabled SDKs unopened."""
    settings = settings.model_copy(update={
        "llm_primary_provider": primary, "llm_fallback_provider": fallback,
    })
    enabled = settings.enabled_providers()
    constructors = {}
    requests = {}
    for name in ("gemini", "groq"):
        _, requests[name], constructors[name] = fake_sdk(monkeypatch, name, [GOOD, GOOD])
        if name not in enabled:
            settings = settings.model_copy(update={f"{name}_api_key": None, f"{name}_model": ""})
    monkeypatch.setattr(service_main, "import_module", Mock())
    monkeypatch.setattr(service_main, "PolicyWorker", Mock(return_value=Mock(initialization_error=None)))
    monkeypatch.setattr(service_main, "build_toolbox", Mock())

    with ExitStack() as resources:
        service = service_main._default_deps(settings, resources).llm
        assert isinstance(service, FallbackLLM)
        assert service.generate_json("sys", "user", Answer).provider == primary
        assert (service.fallback is None) == (fallback == "none")
    token = active_budget.set(LLMCallBudget(0))
    try:
        with evaluation_adapters(settings) as adapters:
            assert tuple(adapter.provider for adapter in adapters) == enabled
            assert FallbackLLM(*adapters, stop_on_rate_limit=True).generate_json("sys", "user", Answer).provider == primary
    finally:
        active_budget.reset(token)
    for name in constructors:
        assert constructors[name].call_count == (2 if name in enabled else 0)
        assert requests[name].call_count == (2 if name == primary else 0)


@pytest.mark.parametrize("error_type", [LLMAuthenticationFailed, LLMInvalidConfiguration])
def test_permanent_error_skips_primary_retry(error_type: type[LLMUnavailable]) -> None:
    """A permanent failure advances directly to the configured fallback."""
    primary = FakeLLM([error_type("rejected")])
    fallback = FakeLLM([GOOD], provider="fallback")
    wait = Mock()
    assert FallbackLLM(primary, fallback, wait=wait).generate_json("sys", "user", Answer).provider == "fallback"
    assert len(primary.calls) == 1
    wait.assert_not_called()


@pytest.mark.parametrize("stop_on_rate_limit", [False, True])
def test_http_rate_limit_metadata_and_routing(
    settings: Settings, fake_upstreams: FakeUpstreams, stop_on_rate_limit: bool,
) -> None:
    """Respect rate-limit guidance and record dispatches without persisting secrets."""
    calls, _, upstreams = fake_upstreams
    settings = settings.model_copy(update={"llm_primary_provider": "groq", "llm_fallback_provider": "gemini"})
    observed: list[tuple[LLMResponse | None, str | None, RequestTelemetry]] = []

    def rate_limit(_request: httpx.Request) -> httpx.Response:
        calls.append("groq")
        return httpx.Response(429, headers={
            "Retry-After": "20",
            "x-ratelimit-remaining-tokens": "0",
            "x-ratelimit-reset-tokens": "1m30s",
            "x-ratelimit-limit-requests": "30",
            "x-ratelimit-reset-requests": "malicious-secret",
            "Authorization": "malicious-secret",
        }, json={"error": {"message": "malicious-secret"}})

    def observe(
        _provider: str, _model: str, _purpose: str, response: LLMResponse | None, error: str | None,
        attempt: RequestTelemetry,
    ) -> None:
        observed.append((response, error, attempt))

    budget = LLMCallBudget(3)
    token = active_budget.set(budget)
    try:
        with evaluation_adapters(
            settings, groq_upstream=httpx.MockTransport(rate_limit), gemini_upstream=upstreams["gemini_upstream"],
        ) as adapters, observe_provider_usage(observe):
            router = FallbackLLM(*adapters, stop_on_rate_limit=stop_on_rate_limit, wait=Mock())
            if stop_on_rate_limit:
                with pytest.raises(LLMRateLimited, match="groq") as failure:
                    router.generate_json("sys", "user", Answer)
                assert failure.value.cooldown == 90
                with pytest.raises(LLMRateLimited, match="groq"):
                    router.generate_json("sys", "next", Answer)
            else:
                for _ in range(2):
                    assert router.generate_json("sys", "user", Answer).provider == "gemini"
    finally:
        active_budget.reset(token)
    assert calls == (["groq"] if stop_on_rate_limit else ["groq", "gemini", "gemini"])
    assert budget.calls == len(calls)
    response, error, attempt = observed[0]
    assert response is None and error == "LLMRateLimited"
    assert attempt.dispatched and not attempt.blocked
    assert attempt.http_status == 429 and attempt.latency_ms is not None
    assert attempt.rate_limit_cause == "quota_exhausted"
    assert attempt.rate_limits == {
        "retry-after": "20", "x-ratelimit-remaining-tokens": "0", "x-ratelimit-reset-tokens": "1m30s",
        "x-ratelimit-limit-requests": "30",
    }
    assert "malicious-secret" not in repr(attempt)


def test_cache_isolation_and_zero_budget_hits(settings: Settings, fake_upstreams: FakeUpstreams) -> None:
    """Reuse a matching provenance entry while isolating both model and provider."""
    calls, _, upstreams = fake_upstreams
    settings = settings.model_copy(update={"llm_cache": True})
    transports = {name.split("_")[0]: transport for name, transport in upstreams.items()}
    with open_providers(settings, transports=transports) as adapters:
        original = FallbackLLM(*adapters).generate_json("sys", "user", Answer)
    reversed_order = settings.model_copy(update={"llm_primary_provider": "groq", "llm_fallback_provider": "gemini"})
    with open_providers(reversed_order, transports=transports) as adapters:
        switched = FallbackLLM(*adapters).generate_json("sys", "user", Answer)
    new_model = settings.model_copy(update={"gemini_model": "other-model"})
    with open_providers(new_model, transports=transports) as adapters:
        changed = FallbackLLM(*adapters).generate_json("sys", "user", Answer)
    budget = LLMCallBudget(0)
    token = active_budget.set(budget)
    observer = Mock()
    try:
        with evaluation_adapters(settings, **upstreams) as adapters, observe_provider_usage(observer):
            cached = FallbackLLM(*adapters).generate_json("sys", "user", Answer)
    finally:
        active_budget.reset(token)
    assert cached == original
    assert len({cached.cache_key, switched.cache_key, changed.cache_key}) == 3
    assert calls == ["gemini", "groq", "gemini"]
    assert observer.call_args.args[2] == "cache"
    assert not observer.call_args.args[-1].dispatched
    assert budget.calls == 0 and not budget.blocked


def test_schema_failures_never_enter_cache(settings: Settings, fake_upstreams: FakeUpstreams) -> None:
    """Keep failed attempts observable while caching only validated output."""
    calls, outputs, upstreams = fake_upstreams
    settings = settings.model_copy(update={"llm_cache": True, "llm_fallback_provider": "none"})
    outputs["gemini"] = [BAD, BAD, GOOD]
    observer = Mock()
    with open_providers(settings, transports={"gemini": upstreams["gemini_upstream"]}) as (adapter,):
        with observe_provider_usage(observer), pytest.raises(LLMInvalidOutput):
            adapter.generate_json("sys", "user", Answer)
        assert not list(settings.llm_cache_dir.glob("*.json"))
        assert [call.args[4] for call in observer.call_args_list] == ["LLMInvalidOutput"] * 2
        assert all(call.args[-1].http_status == 200 for call in observer.call_args_list)
        assert adapter.generate_json("sys", "user", Answer).parsed.count == 3
    assert calls == ["gemini"] * 3


def test_gemini_quota_details(settings: Settings) -> None:
    """Record structured retry guidance while discarding opaque quota details."""
    def respond(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": {"code": 429, "details": [
            {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{"quotaId": "private-value"}]},
            {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "45.5s"},
        ]}})

    settings = settings.model_copy(update={"llm_fallback_provider": "none"})
    observer = Mock()
    with open_providers(settings, transports={"gemini": httpx.MockTransport(respond)}) as (adapter,):
        with observe_provider_usage(observer), pytest.raises(LLMRateLimited) as failure:
            adapter.generate_json("sys", "user", Answer)
    assert failure.value.cooldown == 45.5 and failure.value.cause == "quota_exhausted"
    assert "private-value" not in repr(observer.call_args)


class NestedAnswer(BaseModel):
    """Exercise definitions, arrays and nullable constrained values."""

    answers: list[Answer]
    amount: float | None = Field(default=None, ge=0)


def test_groq_strict_schema_conversion() -> None:
    """Close each model object without mutating the original contract schema."""
    original = ParsedIntent.model_json_schema()
    native = strict_response_format(ParsedIntent, original)["json_schema"]
    schema = native["schema"]
    assert native["strict"] is True and native["name"] == "ParsedIntent"
    assert schema["additionalProperties"] is False
    assert set(schema["properties"]) == set(schema["required"])
    assert schema["properties"]["amount_claimed"]["anyOf"] == [{"minimum": 0, "type": "number"}, {"type": "null"}]
    assert schema["properties"]["confidence"]["maximum"] == 1
    assert schema["$defs"]["ReasonCode"]["enum"] == original["$defs"]["ReasonCode"]["enum"]
    assert "default" not in schema["properties"]["amount_claimed"]
    assert original == ParsedIntent.model_json_schema()
    nested = strict_response_format(NestedAnswer, NestedAnswer.model_json_schema())["json_schema"]["schema"]
    assert nested["properties"]["answers"]["items"] == {"$ref": "#/$defs/Answer"}
    assert nested["$defs"]["Answer"]["required"] == ["count"]
    assert nested["$defs"]["Answer"]["additionalProperties"] is False


@pytest.mark.parametrize("schema,reason", [
    (DraftResolution, "open dictionary"),
    (VerifierReport, "unsupported keywords"),
])
def test_unsupported_production_schemas_are_rejected(schema: type[BaseModel], reason: str) -> None:
    """Keep dynamic action args and unsupported date-time formats out of strict mode."""
    with pytest.raises(LLMUnsupportedFormat, match=reason):
        strict_response_format(schema, schema.model_json_schema())


@pytest.mark.parametrize("mode", ["json_schema", "auto"])
def test_groq_native_request_validation_and_cache(
    monkeypatch: pytest.MonkeyPatch, settings: Settings, mode: str,
) -> None:
    """Keep local validation and separate strict results from older JSON Object Mode results."""
    original = '{"request_type":"info","confidence":0.8}'
    strict = '{"request_type":"info","confidence":0.9,"injection_suspected":true}'
    adapter, request, _ = fake_sdk(monkeypatch, "groq", [original, BAD, strict])
    cached = settings.model_copy(update={"llm_cache": True})
    assert adapter(cached).generate_json("semantic instructions", "request", ParsedIntent).parsed.confidence == 0.8
    assert request.call_args.kwargs["response_format"] == {"type": "json_object"}
    native = cached.model_copy(update={"groq_response_format": mode})
    observer = Mock()
    with observe_provider_usage(observer):
        result = adapter(native).generate_json("semantic instructions", "request", ParsedIntent)
    assert result.parsed.injection_suspected and not result.cache_hit
    first, repair = request.call_args_list[-2:]
    assert first.kwargs["response_format"]["json_schema"]["strict"] is True
    assert first.kwargs["response_format"] == repair.kwargs["response_format"]
    assert [call.args[-1].response_format for call in observer.call_args_list] == ["json_schema"] * 2
    assert "semantic instructions" in repair.kwargs["messages"][0]["content"]
    assert repair.kwargs["messages"][1]["content"] == "request"
    other_mode = "auto" if mode == "json_schema" else "json_schema"
    reused = native.model_copy(update={"groq_response_format": other_mode})
    with observe_provider_usage(observer):
        hit = adapter(reused).generate_json("semantic instructions", "request", ParsedIntent)
    assert hit.cache_hit and hit.cache_key == result.cache_key
    assert observer.call_args.args[-1].response_format == "json_schema"
    assert request.call_count == 3


def test_explicit_strict_rejects_incompatible_schema_before_dispatch(
    monkeypatch: pytest.MonkeyPatch, settings: Settings,
) -> None:
    """Surface known strict-schema incompatibility in explicit mode."""
    adapter, request, _ = fake_sdk(monkeypatch, "groq", [])
    strict = settings.model_copy(update={"groq_response_format": "json_schema"})
    with pytest.raises(LLMUnsupportedFormat, match="open dictionary"):
        adapter(strict).generate_json("system", "user", DraftResolution)
    request.assert_not_called()


def test_auto_does_not_mask_converter_errors(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> None:
    """Avoid silently using JSON Object Mode when the converter breaks."""
    adapter, request, _ = fake_sdk(monkeypatch, "groq", [])
    monkeypatch.setattr(groq_client, "strict_response_format", Mock(side_effect=RuntimeError("converter broke")))
    auto = settings.model_copy(update={"groq_response_format": "auto"})
    with pytest.raises(RuntimeError, match="converter broke"):
        adapter(auto).generate_json("system", "user", ParsedIntent)
    request.assert_not_called()


@pytest.mark.parametrize("code,category,error_type", [
    ("json_validate_failed", "invalid_generation", LLMInvalidOutput),
    ("invalid_json_schema", "invalid_configuration", LLMInvalidConfiguration),
    ("private-code", "unknown", LLMUnknownFailure),
])
def test_groq_error_metadata_is_allowlisted(
    settings: Settings, code: str, category: str, error_type: type[Exception],
) -> None:
    """Budget each retryable schema repair and omit opaque provider content."""
    def respond(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, headers={"x-request-id": "req_0123456789"}, json={
            "error": {
                "code": code, "type": "invalid_request_error", "message": "private-message",
                "failed_generation": "private-generation",
            },
        })

    settings = settings.model_copy(update={"llm_primary_provider": "groq", "llm_fallback_provider": "none"})
    budget = LLMCallBudget(2)
    token = active_budget.set(budget)
    observer = Mock()
    try:
        with evaluation_adapters(settings, groq_upstream=httpx.MockTransport(respond)) as (adapter,):
            with observe_provider_usage(observer), pytest.raises(error_type):
                FallbackLLM(adapter, wait=Mock()).generate_json("system", "user", Answer)
    finally:
        active_budget.reset(token)
    assert budget.calls == (2 if category == "invalid_generation" else 1)
    attempt = observer.call_args.args[-1]
    assert attempt.provider_error_code == (None if category == "unknown" else code)
    assert attempt.provider_error_type == "invalid_request_error"
    assert attempt.provider_error_category == category
    assert attempt.failed_generation_present is True and attempt.http_status == 400
    assert attempt.provider_request_id == "req_0123456789"
    assert "private-" not in repr(observer.call_args_list)
