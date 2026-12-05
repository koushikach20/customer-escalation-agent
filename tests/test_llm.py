"""Exercise provider adapters, routing and smoke safeguards without network calls."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from groq import BadRequestError
from pydantic import BaseModel

from core.config import Settings
from core.llm import gemini, groq_client
from core.llm.base import JSONProvider
from core.llm.errors import LLMInvalidOutput, LLMRateLimited, LLMTimeout, LLMUnavailable
from core.llm.fake import FakeLLM
from core.llm.router import FallbackLLM
from evaluation.budget import LLMCallBudget, LLMCallLimitReached, active_budget
from evaluation.guarded_transport import GuardedTransport, evaluation_adapters
from tools import smoke_llm


class Answer(BaseModel):
    """Minimal schema for testing JSON validation."""

    count: int


GOOD = '{"count": 3}'
BAD = '{"count": "invalid"}'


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
    primary = FakeLLM([LLMTimeout(), LLMRateLimited(), LLMUnavailable()])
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
    with pytest.raises(LLMUnavailable, match="Primary and fallback"):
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
    monkeypatch: pytest.MonkeyPatch, settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify six calls and per-case validation reporting when a provider fails."""
    monkeypatch.setattr(Settings, "from_env", lambda: settings)
    _, gemini_request, _ = fake_sdk(monkeypatch, "gemini", [BAD] * 3)
    _, groq_request, _ = fake_sdk(monkeypatch, "groq", ['{"request_type":"refund","confidence":1}'] * 3)
    assert smoke_llm.main(["--live"]) == 1
    assert gemini_request.call_count == groq_request.call_count == 3
    output = capsys.readouterr().out
    for case_id in smoke_llm.CASE_IDS:
        assert f"{case_id} provider=gemini" in output
        assert f"{case_id} provider=groq" in output
    assert output.count("validation=failed") == output.count("validation=passed") == 3


FakeUpstreams = tuple[list[str], dict[str, list[str | None]], dict[str, httpx.MockTransport]]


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
            # Groq translates transport exceptions into its SDK's connection error.
            error = LLMUnavailable if blocked.provider == "groq" else LLMCallLimitReached
            with pytest.raises(error):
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
                with pytest.raises(LLMUnavailable):
                    router.generate_json("sys", "user", Answer)
            else:
                assert router.generate_json("sys", "user", Answer).provider == "groq"
    finally:
        active_budget.reset(token)
    assert calls == ["gemini"] * 3 + (["groq"] if limit == 4 else [])
    assert (budget.calls, budget.blocked) == (limit, limit == 3)
