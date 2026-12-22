"""Unit tests for provider-agnostic LLM adapter contracts and `ResilientLLMRouter` (`D-007`)."""

import json
from typing import Any, Callable

import httpx
import pytest

from app.platform.config import Settings
from app.platform.llm.adapter import (
    GeminiLLMClient,
    LLMConfigurationError,
    LLMProviderClient,
    LLMTarget,
    OpenAICompatLLMClient,
    ResilientLLMRouter,
    extract_json_dict,
    parse_llm_chain,
)


def _client_factory(handler: Callable[[httpx.Request], httpx.Response], timeouts: list[float] | None = None):
    transport = httpx.MockTransport(handler)

    def _build(timeout: float) -> httpx.Client:
        if timeouts is not None:
            timeouts.append(timeout)
        return httpx.Client(transport=transport, timeout=timeout)

    return _build


def test_parse_llm_chain_explicit_dedup_validation_and_default_fallback() -> None:
    cfg = Settings(
        _env_file=None,
        gemini_api_key="gem_key",
        gemini_llm_model="gemini-flash-latest",
        openai_compat_api_key="oa_key",
        openai_compat_base_url="https://api.example.com/v1",
        openai_compat_model="gpt-4o-mini",
    )

    explicit = parse_llm_chain(
        " openai_compat:gpt-4o-mini , GEMINI:gemini-flash-latest , openai_compat:gpt-4o-mini ",
        cfg,
    )
    assert explicit == [
        LLMTarget("openai_compat", "gpt-4o-mini"),
        LLMTarget("gemini", "gemini-flash-latest"),
    ]

    default_chain = parse_llm_chain("", cfg)
    assert default_chain == [
        LLMTarget("openai_compat", "gpt-4o-mini"),
        LLMTarget("gemini", "gemini-flash-latest"),
        LLMTarget("gemini", "gemini-flash-lite-latest"),
    ]

    with pytest.raises(LLMConfigurationError, match="expected 'provider:model'"):
        parse_llm_chain("gemini-flash-latest", cfg)


def test_extract_json_dict_strips_markdown_fences() -> None:
    parsed = extract_json_dict('```json\n{"clips": [{"title": "Hi"}]}\n```')
    assert parsed == {"clips": [{"title": "Hi"}]}


def test_openai_compat_client_requests_json_chat_completions() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(
            {
                "url": str(request.url),
                "auth": request.headers.get("authorization"),
                "body": json.loads(request.content),
            }
        )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": '```json\n{"clips": [{"title": "Compat Clip"}]}\n```'
                        }
                    }
                ]
            },
        )

    cfg = Settings(
        _env_file=None,
        openai_compat_api_key="oa_secret",
        openai_compat_base_url="https://llm.example.org/v1/",
        openai_compat_model="deepseek-chat",
    )
    client = OpenAICompatLLMClient()
    out = client.generate_json(
        system_prompt="SYS",
        user_prompt="USR",
        model="deepseek-chat",
        timeout_sec=20.0,
        cfg=cfg,
        http_client_factory=_client_factory(handler),
    )
    assert out == {"clips": [{"title": "Compat Clip"}]}
    assert seen[0]["url"] == "https://llm.example.org/v1/chat/completions"
    assert seen[0]["auth"] == "Bearer oa_secret"
    assert seen[0]["body"]["response_format"] == {"type": "json_object"}
    assert seen[0]["body"]["model"] == "deepseek-chat"


def test_router_fails_over_immediately_on_timeout_using_attempt_timeout() -> None:
    calls: list[str] = []
    timeouts: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        calls.append(url)
        if "gemini-flash-latest:generateContent" in url:
            raise httpx.ReadTimeout("simulated hang", request=request)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": json.dumps({"clips": [{"title": "Backup Won"}]})}}
                ]
            },
        )

    cfg = Settings(
        _env_file=None,
        gemini_api_key="gem_key",
        openai_compat_api_key="oa_key",
        openai_compat_base_url="https://api.example.com/v1",
        curator_llm_chain="gemini:gemini-flash-latest,openai_compat:gpt-4o-mini",
        curator_attempt_timeout_sec=25.0,
        curator_timeout_sec=120,
        curator_retries_per_target=2,
    )
    router = ResilientLLMRouter(
        http_client_factory=_client_factory(handler, timeouts),
        sleep_fn=lambda _s: None,
    )
    resp = router.generate_json(system_prompt="SYS", user_prompt="USR", cfg=cfg)
    assert resp.provider == "openai_compat"
    assert resp.model == "gpt-4o-mini"
    assert resp.data["clips"][0]["title"] == "Backup Won"
    # Hung primary was NOT retried — jumped straight to secondary
    assert len(calls) == 2
    assert timeouts == [25.0, 25.0]


def test_router_retries_transient_503_then_crosses_provider_and_honors_404_vs_400() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        calls.append(url)
        if url.endswith("/chat/completions"):
            return httpx.Response(503, json={"error": "overloaded"}, request=request)
        if "gemini-missing:generateContent" in url:
            return httpx.Response(404, json={"error": "not found"}, request=request)
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {"content": {"parts": [{"text": json.dumps({"clips": [{"title": "Gem Lite"}]})}]}}
                ]
            },
        )

    cfg = Settings(
        _env_file=None,
        gemini_api_key="gem_key",
        openai_compat_api_key="oa_key",
        openai_compat_base_url="https://api.example.com/v1",
        curator_llm_chain="openai_compat:gpt-4o-mini,gemini:gemini-missing,gemini:gemini-flash-lite-latest",
        curator_retries_per_target=1,
    )
    router = ResilientLLMRouter(
        http_client_factory=_client_factory(handler),
        sleep_fn=lambda _s: None,
    )
    resp = router.generate_json(system_prompt="SYS", user_prompt="USR", cfg=cfg)
    assert resp.provider == "gemini"
    assert resp.model == "gemini-flash-lite-latest"
    # 503 retried once (2 calls on openai_compat), 404 did NOT retry (1 call), 200 on lite (1 call)
    assert len(calls) == 4

    # 400 Bad Request fails fast without failover
    calls_400: list[str] = []

    def handler_400(request: httpx.Request) -> httpx.Response:
        calls_400.append(str(request.url))
        return httpx.Response(400, json={"error": "bad prompt"}, request=request)

    router_400 = ResilientLLMRouter(
        http_client_factory=_client_factory(handler_400),
        sleep_fn=lambda _s: None,
    )
    with pytest.raises(httpx.HTTPStatusError):
        router_400.generate_json(system_prompt="SYS", user_prompt="USR", cfg=cfg)
    assert len(calls_400) == 1


def test_router_promotes_preferred_target_and_allows_custom_provider_registration() -> None:
    seen_providers: list[str] = []

    class CustomBedrockStub(LLMProviderClient):
        provider_name = "custom_stub"

        def is_configured(self, cfg: Settings) -> bool:
            return True

        def generate_json(
            self,
            *,
            system_prompt: str,
            user_prompt: str,
            model: str,
            timeout_sec: float,
            cfg: Settings,
            http_client_factory: Callable[[float], httpx.Client],
        ) -> dict[str, Any]:
            seen_providers.append(f"{self.provider_name}:{model}")
            return {"clips": [{"title": "Custom Worked"}]}

    def failing_gemini_handler(request: httpx.Request) -> httpx.Response:
        seen_providers.append("gemini")
        return httpx.Response(503, request=request)

    cfg = Settings(
        _env_file=None,
        gemini_api_key="gem_key",
        curator_llm_chain="gemini:gemini-flash-latest,custom_stub:claude-sonnet",
    )
    router = ResilientLLMRouter(
        http_client_factory=_client_factory(failing_gemini_handler),
        sleep_fn=lambda _s: None,
    )
    router.register_provider(CustomBedrockStub())

    # Preferred healthy target skips Gemini primary cleanly
    resp = router.generate_json(
        system_prompt="SYS",
        user_prompt="USR",
        cfg=cfg,
        preferred_target=LLMTarget("custom_stub", "claude-sonnet"),
    )
    assert resp.provider == "custom_stub"
    assert resp.model == "claude-sonnet"
    assert seen_providers == ["custom_stub:claude-sonnet"]


def test_router_raises_actionable_error_without_credentials() -> None:
    cfg = Settings(
        _env_file=None,
        gemini_api_key="",
        openai_compat_api_key="",
        openai_compat_base_url="",
    )
    router = ResilientLLMRouter()
    with pytest.raises(LLMConfigurationError, match="GEMINI_API_KEY"):
        router.generate_json(system_prompt="SYS", user_prompt="USR", cfg=cfg)


def test_extract_json_dict_parses_raw_json_before_markdown_fence_regex() -> None:
    embedded_fence_payload = json.dumps(
        {
            "clips": [{"title": "Outer"}],
            "notes": 'Example:\n```json\n{"nested": true}\n```',
        }
    )
    parsed = extract_json_dict(embedded_fence_payload)
    assert parsed["clips"] == [{"title": "Outer"}]
    assert "nested" not in parsed

    # Valid non-dict JSON containing a fenced dict string must raise ValueError,
    # not fall through to the markdown-fence regex.
    with pytest.raises(ValueError, match="JSON object"):
        extract_json_dict(json.dumps('```json\n{"nested": true}\n```'))

    with pytest.raises(ValueError, match="JSON object"):
        extract_json_dict("[1, 2, 3]")

    fenced_with_prose = (
        'Here is the JSON result:\n```json\n{"clips": [{"title": "Fenced"}]}\n```\nDone.'
    )
    assert extract_json_dict(fenced_with_prose) == {"clips": [{"title": "Fenced"}]}


@pytest.mark.parametrize(
    "envelope",
    [
        [],
        "not-an-object",
        None,
        {"candidates": "not-a-list"},
        {"candidates": ["not-a-dict"]},
        {"candidates": [{"content": "not-a-dict"}]},
        {"candidates": [{"content": {"parts": "not-a-list"}}]},
    ],
)
def test_gemini_client_rejects_malformed_envelope_with_value_error(
    envelope: Any,
) -> None:
    cfg = Settings(_env_file=None, gemini_api_key="gem_key")
    client = GeminiLLMClient()

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=envelope)

    with pytest.raises(ValueError):
        client.generate_json(
            system_prompt="SYS",
            user_prompt="USR",
            model="gemini-flash-latest",
            timeout_sec=10.0,
            cfg=cfg,
            http_client_factory=_client_factory(handler),
        )


@pytest.mark.parametrize(
    "envelope",
    [
        [],
        123,
        None,
        {"choices": "not-a-list"},
        {"choices": ["not-a-dict"]},
        {"choices": [{"message": "not-a-dict"}]},
    ],
)
def test_openai_compat_client_rejects_malformed_envelope_with_value_error(
    envelope: Any,
) -> None:
    cfg = Settings(
        _env_file=None,
        openai_compat_api_key="oa_key",
        openai_compat_base_url="https://api.example.com/v1",
        openai_compat_model="gpt-4o-mini",
    )
    client = OpenAICompatLLMClient()

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=envelope)

    with pytest.raises(ValueError):
        client.generate_json(
            system_prompt="SYS",
            user_prompt="USR",
            model="gpt-4o-mini",
            timeout_sec=10.0,
            cfg=cfg,
            http_client_factory=_client_factory(handler),
        )


def test_router_fails_over_on_non_dict_llm_response_envelopes() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        calls.append(url)
        if "gemini-flash-latest:generateContent" in url:
            return httpx.Response(200, json=["unexpected", "list"])
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps({"clips": [{"title": "Recovered"}]})
                        }
                    }
                ]
            },
        )

    cfg = Settings(
        _env_file=None,
        gemini_api_key="gem_key",
        openai_compat_api_key="oa_key",
        openai_compat_base_url="https://api.example.com/v1",
        curator_llm_chain="gemini:gemini-flash-latest,openai_compat:gpt-4o-mini",
    )
    router = ResilientLLMRouter(
        http_client_factory=_client_factory(handler),
        sleep_fn=lambda _s: None,
    )
    resp = router.generate_json(system_prompt="SYS", user_prompt="USR", cfg=cfg)
    assert resp.provider == "openai_compat"
    assert resp.model == "gpt-4o-mini"
    assert resp.data == {"clips": [{"title": "Recovered"}]}
    assert len(calls) == 2

    class NonDictClient(LLMProviderClient):
        provider_name = "bad_stub"

        def is_configured(self, cfg: Settings) -> bool:
            return True

        def generate_json(
            self,
            *,
            system_prompt: str,
            user_prompt: str,
            model: str,
            timeout_sec: float,
            cfg: Settings,
            http_client_factory: Callable[[float], httpx.Client],
        ) -> dict[str, Any]:
            return ["not", "a", "dict"]  # type: ignore[return-value]

    custom_router = ResilientLLMRouter(
        http_client_factory=_client_factory(handler),
        sleep_fn=lambda _s: None,
    )
    custom_router.register_provider(NonDictClient())
    cfg_custom = Settings(
        _env_file=None,
        openai_compat_api_key="oa_key",
        openai_compat_base_url="https://api.example.com/v1",
        curator_llm_chain="bad_stub:broken,openai_compat:gpt-4o-mini",
    )
    resp_custom = custom_router.generate_json(
        system_prompt="SYS", user_prompt="USR", cfg=cfg_custom
    )
    assert resp_custom.provider == "openai_compat"
    assert resp_custom.data == {"clips": [{"title": "Recovered"}]}
