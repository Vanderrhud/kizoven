"""Provider-agnostic LLM transport adapters and resilient multi-target routing (`D-007`)."""

from __future__ import annotations

import json
import re
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Callable

import httpx

from app.platform.config import Settings

RETRYABLE_HTTP_STATUSES: frozenset[int] = frozenset({429, 500, 502, 503, 504})


class LLMConfigurationError(RuntimeError):
    """Raised when Block 3 LLM chain or provider credentials are missing or invalid."""


@dataclass(frozen=True)
class LLMTarget:
    """Normalized `provider:model` target in an ordered fallback chain."""

    provider: str
    model: str


@dataclass(frozen=True)
class LLMJsonResponse:
    """Structured JSON response paired with the winning provider and model telemetry."""

    data: dict[str, Any]
    provider: str
    model: str


def extract_json_dict(raw_text: str) -> dict[str, Any]:
    """Parse a JSON object payload, falling back to stripping markdown code fences."""
    cleaned = str(raw_text or "").strip()
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        fence_match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", cleaned, re.DOTALL)
        if not fence_match:
            raise
        data = json.loads(fence_match.group(1).strip())
    if not isinstance(data, dict):
        raise ValueError("LLM response must be a JSON object")
    return data


class LLMProviderClient(ABC):
    """Abstract vendor-neutral LLM client returning structured JSON objects."""

    provider_name: str

    @abstractmethod
    def is_configured(self, cfg: Settings) -> bool:
        """Return True when required credentials/endpoints for this provider are present."""

    @abstractmethod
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
        """Execute a single JSON generation request against `model`."""


class GeminiLLMClient(LLMProviderClient):
    """Google Gemini REST transport (`generativelanguage.googleapis.com`)."""

    provider_name = "gemini"

    def is_configured(self, cfg: Settings) -> bool:
        return bool(str(cfg.gemini_api_key or "").strip())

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
        headers = {
            "x-goog-api-key": cfg.gemini_api_key.strip(),
            "Content-Type": "application/json",
        }
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.2,
                "responseMimeType": "application/json",
            },
        }
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:generateContent"
        )
        with http_client_factory(timeout_sec) as client:
            resp = client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        body = resp.json()
        if not isinstance(body, dict):
            raise ValueError(f"Gemini ({model}) returned non-dict response envelope")
        raw_candidates = body.get("candidates")
        candidates = [] if raw_candidates is None else raw_candidates
        if not isinstance(candidates, list):
            raise ValueError(f"Gemini ({model}) returned non-list candidates")
        if not candidates:
            raise RuntimeError(f"Gemini ({model}) returned no candidates")
        first_candidate = candidates[0]
        if not isinstance(first_candidate, dict):
            raise ValueError(f"Gemini ({model}) returned non-dict candidate entry")
        raw_content = first_candidate.get("content")
        content = {} if raw_content is None else raw_content
        if not isinstance(content, dict):
            raise ValueError(f"Gemini ({model}) returned non-dict candidate content")
        raw_parts = content.get("parts")
        parts = [] if raw_parts is None else raw_parts
        if not isinstance(parts, list):
            raise ValueError(f"Gemini ({model}) returned non-list content parts")
        text = "".join(str(p.get("text", "")) for p in parts if isinstance(p, dict))
        return extract_json_dict(text)


class OpenAICompatLLMClient(LLMProviderClient):
    """OpenAI-compatible Chat Completions transport (OpenAI, OpenRouter, DeepSeek, Groq, vLLM, Ollama)."""

    provider_name = "openai_compat"

    def is_configured(self, cfg: Settings) -> bool:
        return bool(
            str(cfg.openai_compat_api_key or "").strip()
            and str(cfg.openai_compat_base_url or "").strip()
        )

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
        base = cfg.openai_compat_base_url.strip().rstrip("/")
        url = f"{base}/chat/completions"
        headers = {
            "Authorization": f"Bearer {cfg.openai_compat_api_key.strip()}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": model,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        with http_client_factory(timeout_sec) as client:
            resp = client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        body = resp.json()
        if not isinstance(body, dict):
            raise ValueError(
                f"OpenAI-compatible ({model}) returned non-dict response envelope"
            )
        raw_choices = body.get("choices")
        choices = [] if raw_choices is None else raw_choices
        if not isinstance(choices, list):
            raise ValueError(f"OpenAI-compatible ({model}) returned non-list choices")
        if not choices:
            raise RuntimeError(f"OpenAI-compatible ({model}) returned no choices")
        first_choice = choices[0]
        if not isinstance(first_choice, dict):
            raise ValueError(
                f"OpenAI-compatible ({model}) returned non-dict choice entry"
            )
        raw_message = first_choice.get("message")
        message = {} if raw_message is None else raw_message
        if not isinstance(message, dict):
            raise ValueError(
                f"OpenAI-compatible ({model}) returned non-dict choice message"
            )
        content = message.get("content")
        if isinstance(content, list):
            text = "".join(
                str(part.get("text", ""))
                for part in content
                if isinstance(part, dict)
            )
        else:
            text = str(content or "")
        return extract_json_dict(text)


def parse_llm_chain(raw_chain: str, cfg: Settings) -> list[LLMTarget]:
    """Parse `CURATOR_LLM_CHAIN` (`provider:model,...`) or build a backwards-compatible default chain."""
    cleaned = str(raw_chain or "").strip()
    targets: list[LLMTarget] = []
    seen: set[LLMTarget] = set()

    if cleaned:
        for raw_token in cleaned.split(","):
            token = raw_token.strip()
            if not token:
                continue
            if ":" not in token:
                raise LLMConfigurationError(
                    f"Invalid CURATOR_LLM_CHAIN entry '{token}': expected 'provider:model' format."
                )
            prov_raw, model_raw = token.split(":", 1)
            provider = prov_raw.strip().lower()
            model = model_raw.strip()
            if not provider or not model:
                raise LLMConfigurationError(
                    f"Invalid CURATOR_LLM_CHAIN entry '{token}': both provider and model must be non-empty."
                )
            target = LLMTarget(provider=provider, model=model)
            if target not in seen:
                seen.add(target)
                targets.append(target)
        if not targets:
            raise LLMConfigurationError("CURATOR_LLM_CHAIN contains no valid targets.")
        return targets

    compat_key = str(cfg.openai_compat_api_key or "").strip()
    compat_url = str(cfg.openai_compat_base_url or "").strip()
    compat_model = str(cfg.openai_compat_model or "").strip()
    if compat_key and compat_url and compat_model:
        t = LLMTarget(provider="openai_compat", model=compat_model)
        targets.append(t)
        seen.add(t)

    gemini_key = str(cfg.gemini_api_key or "").strip()
    if gemini_key or not targets:
        primary_gemini = str(cfg.gemini_llm_model or "").strip() or "gemini-flash-latest"
        for m in (primary_gemini, "gemini-flash-lite-latest"):
            t = LLMTarget(provider="gemini", model=m)
            if t not in seen:
                seen.add(t)
                targets.append(t)
    return targets


class ResilientLLMRouter:
    """Provider-neutral LLM router with fail-fast timeouts, transient retries, failover, & sticky reuse."""

    def __init__(
        self,
        *,
        providers: dict[str, LLMProviderClient] | None = None,
        http_client_factory: Callable[[float], httpx.Client] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._providers: dict[str, LLMProviderClient] = dict(
            providers
            if providers is not None
            else {
                "gemini": GeminiLLMClient(),
                "openai_compat": OpenAICompatLLMClient(),
            }
        )
        self.http_client_factory = http_client_factory or (
            lambda timeout: httpx.Client(timeout=timeout, follow_redirects=True)
        )
        self.sleep_fn = sleep_fn

    def register_provider(self, client: LLMProviderClient) -> None:
        """Register or replace an LLM provider client keyed by its normalized `provider_name`."""
        name = str(client.provider_name or "").strip().lower()
        if not name:
            raise ValueError("LLMProviderClient.provider_name must not be empty")
        self._providers[name] = client

    def generate_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        cfg: Settings,
        preferred_target: LLMTarget | None = None,
    ) -> LLMJsonResponse:
        targets = parse_llm_chain(cfg.curator_llm_chain, cfg)
        for target in targets:
            if target.provider not in self._providers:
                raise LLMConfigurationError(
                    f"Unknown LLM provider '{target.provider}' in CURATOR_LLM_CHAIN. "
                    f"Registered providers: {', '.join(sorted(self._providers))}"
                )

        configured_targets = [
            target
            for target in targets
            if self._providers[target.provider].is_configured(cfg)
        ]
        if not configured_targets:
            raise LLMConfigurationError(
                "No LLM provider credentials configured for Block 3 curator. "
                "Set GEMINI_API_KEY or OPENAI_COMPAT_API_KEY + OPENAI_COMPAT_BASE_URL in .env."
            )

        ordered_targets = list(configured_targets)
        if preferred_target is not None and preferred_target in ordered_targets:
            idx = ordered_targets.index(preferred_target)
            if idx > 0:
                ordered_targets = [ordered_targets[idx], *ordered_targets[:idx], *ordered_targets[idx + 1 :]]

        attempt_timeout = min(
            float(cfg.curator_timeout_sec),
            max(5.0, float(cfg.curator_attempt_timeout_sec)),
        )
        retries_per_target = max(0, int(cfg.curator_retries_per_target))
        last_exc: Exception | None = None

        for t_idx, target in enumerate(ordered_targets):
            client = self._providers[target.provider]
            has_next_target = t_idx < len(ordered_targets) - 1

            for retry_idx in range(retries_per_target + 1):
                try:
                    data = client.generate_json(
                        system_prompt=system_prompt,
                        user_prompt=user_prompt,
                        model=target.model,
                        timeout_sec=attempt_timeout,
                        cfg=cfg,
                        http_client_factory=self.http_client_factory,
                    )
                    if not isinstance(data, dict):
                        raise ValueError(
                            f"LLM provider '{target.provider}' ({target.model}) returned non-dict response"
                        )
                    return LLMJsonResponse(
                        data=data,
                        provider=target.provider,
                        model=target.model,
                    )
                except httpx.TimeoutException as exc:
                    # Hung endpoint: fail over immediately rather than repeating another full timeout
                    last_exc = exc
                    if has_next_target:
                        break
                    raise
                except httpx.HTTPStatusError as exc:
                    last_exc = exc
                    code = exc.response.status_code
                    if code in RETRYABLE_HTTP_STATUSES:
                        if retry_idx < retries_per_target:
                            self.sleep_fn(1.5 * (retry_idx + 1))
                            continue
                        if has_next_target:
                            self.sleep_fn(1.5)
                            break
                        raise
                    if code == 404:
                        if has_next_target:
                            break
                        raise
                    if code in (401, 403):
                        if any(
                            later.provider != target.provider
                            for later in ordered_targets[t_idx + 1 :]
                        ):
                            break
                        raise
                    raise
                except httpx.TransportError as exc:
                    last_exc = exc
                    if retry_idx < retries_per_target:
                        self.sleep_fn(1.5 * (retry_idx + 1))
                        continue
                    if has_next_target:
                        self.sleep_fn(1.5)
                        break
                    raise
                except (ValueError, RuntimeError) as exc:
                    last_exc = exc
                    if has_next_target:
                        break
                    raise

        if last_exc is not None:
            raise last_exc
        raise RuntimeError("All configured LLM curator targets failed without response")
