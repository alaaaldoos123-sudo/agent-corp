"""Async OpenAI-compatible HTTP adapter supporting local and remote gateways."""

from __future__ import annotations

import time
from typing import Any

import httpx

from app.core.network import NetworkConfig, get_httpx_client_kwargs
from app.providers.base import (
    BaseProvider,
    HealthCheckResult,
    ProviderRequest,
    ProviderResponse,
    TokenUsage,
)
from app.providers.exceptions import (
    ProviderAuthError,
    ProviderError,
    ProviderRateLimitError,
    ProviderTransientError,
)

DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
DEFAULT_OPENAI_MODEL = "gpt-4o-mini"


def _parse_retry_after(header_value: str | None) -> float | None:
    """Parse numeric Retry-After header seconds if present."""
    if not header_value:
        return None
    try:
        parsed = float(header_value.strip())
        return parsed if parsed >= 0 else None
    except ValueError:
        return None


def _extract_error_message(response: httpx.Response) -> str:
    """Extract concise provider error detail without dumping raw headers."""
    try:
        body = response.json()
        if isinstance(body, dict):
            error = body.get("error")
            if isinstance(error, dict) and error.get("message"):
                return str(error["message"])
            if body.get("message"):
                return str(body["message"])
    except Exception:
        pass
    text = response.text.strip()
    return text[:300] if text else f"HTTP {response.status_code}"


class OpenAICompatibleProvider(BaseProvider):
    """Adapter for OpenAI, Codex proxies, OpenRouter, Ollama, LiteLLM, and local gateways."""

    def __init__(
        self,
        *,
        provider: str = "openai_compatible",
        account_id: str | None = None,
        base_url: str | None = None,
        credentials: dict[str, Any] | None = None,
        default_model: str = DEFAULT_OPENAI_MODEL,
        timeout: float = 60.0,
        transport: httpx.AsyncBaseTransport | None = None,
        network_config: NetworkConfig | None = None,
    ) -> None:
        self._provider = provider
        self._account_id = account_id
        self._base_url = (base_url or DEFAULT_OPENAI_BASE_URL).rstrip("/")
        self._credentials = credentials or {}
        self._default_model = str(self._credentials.get("default_model") or default_model)
        self._timeout = float(self._credentials.get("timeout_seconds") or timeout)
        self._transport = transport
        self._network_config = network_config or NetworkConfig(mode="direct")

    def _client_kwargs(self, timeout: float) -> dict[str, Any]:
        kwargs = get_httpx_client_kwargs(self._network_config)
        kwargs["timeout"] = timeout
        if self._transport is not None:
            kwargs.pop("proxy", None)
            kwargs["transport"] = self._transport
        return kwargs

    @property
    def provider_name(self) -> str:
        return self._provider

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        secret = (
            self._credentials.get("api_key")
            or self._credentials.get("oauth_token")
            or self._credentials.get("token")
            or self._credentials.get("access_token")
        )
        if isinstance(secret, str) and secret.strip():
            headers["Authorization"] = f"Bearer {secret.strip()}"
        return headers

    def _map_http_error(self, response: httpx.Response) -> ProviderError:
        detail = _extract_error_message(response)
        status = response.status_code
        if status == 429:
            return ProviderRateLimitError(
                f"Rate limited by {self._provider}: {detail}",
                provider=self._provider,
                retry_after=_parse_retry_after(response.headers.get("retry-after")),
                status_code=status,
            )
        if status in (401, 403):
            return ProviderAuthError(
                f"Authentication failed for {self._provider}: {detail}",
                provider=self._provider,
                status_code=status,
            )
        if status >= 500 or status == 408:
            return ProviderTransientError(
                f"Upstream error from {self._provider} ({status}): {detail}",
                provider=self._provider,
                status_code=status,
            )
        return ProviderError(
            f"Request rejected by {self._provider} ({status}): {detail}",
            provider=self._provider,
            status_code=status,
            retryable=False,
        )

    async def generate(self, request: ProviderRequest) -> ProviderResponse:
        model = request.model or self._default_model
        payload: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": msg.role, "content": msg.content} for msg in request.messages
            ],
        }
        if request.temperature is not None:
            payload["temperature"] = request.temperature
        if request.max_tokens is not None:
            payload["max_tokens"] = request.max_tokens
        if request.effort:
            payload["reasoning_effort"] = request.effort

        url = f"{self._base_url}/chat/completions"
        try:
            async with httpx.AsyncClient(**self._client_kwargs(self._timeout)) as client:
                response = await client.post(url, json=payload, headers=self._headers())
                if (
                    "reasoning_effort" in payload
                    and response.status_code in (400, 422)
                    and "reasoning_effort" in response.text.lower()
                ):
                    payload_retry = {k: v for k, v in payload.items() if k != "reasoning_effort"}
                    response = await client.post(url, json=payload_retry, headers=self._headers())
        except httpx.TimeoutException as exc:
            raise ProviderTransientError(
                f"Timeout calling {self._provider} gateway ({self._base_url}).",
                provider=self._provider,
            ) from exc
        except httpx.RequestError as exc:
            raise ProviderTransientError(
                f"Network error calling {self._provider}: {exc}",
                provider=self._provider,
            ) from exc

        if response.status_code >= 400:
            raise self._map_http_error(response)

        try:
            data = response.json()
            choice = data["choices"][0]
            content = str(choice["message"]["content"] or "")
            raw_usage = data.get("usage") or {}
            usage = TokenUsage(
                prompt_tokens=int(raw_usage.get("prompt_tokens") or 0),
                completion_tokens=int(raw_usage.get("completion_tokens") or 0),
                total_tokens=int(raw_usage.get("total_tokens") or 0),
            )
        except Exception as exc:
            raise ProviderError(
                f"Invalid response payload from {self._provider}: {exc}",
                provider=self._provider,
            ) from exc

        return ProviderResponse(
            content=content,
            model=str(data.get("model") or model),
            provider=self._provider,
            account_id=self._account_id,
            usage=usage,
            raw_metadata={"finish_reason": choice.get("finish_reason")},
        )

    async def detailed_health_check(self) -> HealthCheckResult:
        start = time.perf_counter()
        url = f"{self._base_url}/models"
        check_timeout = min(self._timeout, 10.0)
        try:
            async with httpx.AsyncClient(**self._client_kwargs(check_timeout)) as client:
                response = await client.get(url, headers=self._headers())
        except httpx.TimeoutException:
            elapsed = round((time.perf_counter() - start) * 1000, 2)
            return HealthCheckResult(
                ok=False,
                latency_ms=elapsed,
                detail=f"Timed out connecting to {self._base_url}/models.",
            )
        except httpx.RequestError as exc:
            elapsed = round((time.perf_counter() - start) * 1000, 2)
            return HealthCheckResult(
                ok=False,
                latency_ms=elapsed,
                detail=f"Connection failed: {exc}",
            )

        elapsed = round((time.perf_counter() - start) * 1000, 2)
        if response.status_code >= 400:
            detail = _extract_error_message(response)
            return HealthCheckResult(
                ok=False,
                latency_ms=elapsed,
                detail=f"HTTP {response.status_code}: {detail}",
            )

        model_count: int | None = None
        try:
            data = response.json()
            if isinstance(data, dict) and isinstance(data.get("data"), list):
                model_count = len(data["data"])
        except Exception:
            pass

        detail = (
            f"Reachable ({model_count} models listed)."
            if model_count is not None
            else "Gateway reachable."
        )
        return HealthCheckResult(ok=True, latency_ms=elapsed, detail=detail)

    async def health_check(self) -> bool:
        result = await self.detailed_health_check()
        return result.ok
