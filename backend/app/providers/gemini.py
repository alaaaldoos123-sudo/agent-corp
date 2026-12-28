"""Lightweight async Google Gemini REST adapter using httpx."""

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

DEFAULT_GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_GEMINI_MODEL = "gemini-2.0-flash"


def _parse_retry_after(header_value: str | None) -> float | None:
    if not header_value:
        return None
    try:
        parsed = float(header_value.strip())
        return parsed if parsed >= 0 else None
    except ValueError:
        return None


def _extract_gemini_error(response: httpx.Response) -> tuple[str | None, str]:
    try:
        body = response.json()
        if isinstance(body, dict) and isinstance(body.get("error"), dict):
            err = body["error"]
            return (
                str(err.get("status")) if err.get("status") else None,
                str(err.get("message") or f"HTTP {response.status_code}"),
            )
    except Exception:
        pass
    text = response.text.strip()
    return None, text[:300] if text else f"HTTP {response.status_code}"


class GeminiProvider(BaseProvider):
    """Native async REST adapter for Google Generative Language (`generateContent`)."""

    def __init__(
        self,
        *,
        account_id: str | None = None,
        base_url: str | None = None,
        credentials: dict[str, Any] | None = None,
        auth_type: str = "api_key",
        default_model: str = DEFAULT_GEMINI_MODEL,
        timeout: float = 60.0,
        transport: httpx.AsyncBaseTransport | None = None,
        network_config: NetworkConfig | None = None,
    ) -> None:
        self._account_id = account_id
        self._base_url = (base_url or DEFAULT_GEMINI_BASE_URL).rstrip("/")
        self._credentials = credentials or {}
        self._auth_type = auth_type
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
        return "gemini"

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        oauth_token = self._credentials.get("oauth_token") or self._credentials.get("access_token")
        api_key = self._credentials.get("api_key") or self._credentials.get("token")

        if self._auth_type == "oauth" and isinstance(oauth_token, str) and oauth_token.strip():
            headers["Authorization"] = f"Bearer {oauth_token.strip()}"
        elif isinstance(api_key, str) and api_key.strip():
            # Send API key in header rather than query string to prevent URL leakage.
            headers["x-goog-api-key"] = api_key.strip()
        elif isinstance(oauth_token, str) and oauth_token.strip():
            headers["Authorization"] = f"Bearer {oauth_token.strip()}"
        return headers

    def _map_http_error(self, response: httpx.Response) -> ProviderError:
        grpc_status, message = _extract_gemini_error(response)
        status = response.status_code
        if status == 429 or grpc_status == "RESOURCE_EXHAUSTED":
            return ProviderRateLimitError(
                f"Gemini rate limited: {message}",
                provider=self.provider_name,
                retry_after=_parse_retry_after(response.headers.get("retry-after")),
                status_code=status,
            )
        if status in (401, 403) or grpc_status in ("UNAUTHENTICATED", "PERMISSION_DENIED"):
            return ProviderAuthError(
                f"Gemini authentication failed: {message}",
                provider=self.provider_name,
                status_code=status,
            )
        if status >= 500 or status == 408:
            return ProviderTransientError(
                f"Gemini upstream error ({status}): {message}",
                provider=self.provider_name,
                status_code=status,
            )
        return ProviderError(
            f"Gemini request rejected ({status}): {message}",
            provider=self.provider_name,
            status_code=status,
            retryable=False,
        )

    async def generate(self, request: ProviderRequest) -> ProviderResponse:
        model = (request.model or self._default_model).removeprefix("models/")
        system_parts: list[dict[str, str]] = []
        contents: list[dict[str, Any]] = []

        for msg in request.messages:
            if msg.role == "system":
                system_parts.append({"text": msg.content})
            else:
                role = "model" if msg.role == "assistant" else "user"
                contents.append({"role": role, "parts": [{"text": msg.content}]})

        if not contents:
            contents.append({"role": "user", "parts": [{"text": "Hello"}]})

        payload: dict[str, Any] = {"contents": contents}
        if system_parts:
            payload["systemInstruction"] = {"parts": system_parts}

        gen_config: dict[str, Any] = {}
        if request.temperature is not None:
            gen_config["temperature"] = request.temperature
        if request.max_tokens is not None:
            gen_config["maxOutputTokens"] = request.max_tokens
        if gen_config:
            payload["generationConfig"] = gen_config

        url = f"{self._base_url}/models/{model}:generateContent"
        try:
            async with httpx.AsyncClient(**self._client_kwargs(self._timeout)) as client:
                response = await client.post(url, json=payload, headers=self._headers())
        except httpx.TimeoutException as exc:
            raise ProviderTransientError(
                "Timeout calling Gemini API.",
                provider=self.provider_name,
            ) from exc
        except httpx.RequestError as exc:
            raise ProviderTransientError(
                f"Network error calling Gemini API: {exc}",
                provider=self.provider_name,
            ) from exc

        if response.status_code >= 400:
            raise self._map_http_error(response)

        try:
            data = response.json()
            candidates = data.get("candidates") or []
            parts = candidates[0]["content"]["parts"] if candidates else []
            content = "".join(str(part.get("text") or "") for part in parts)
            usage_meta = data.get("usageMetadata") or {}
            usage = TokenUsage(
                prompt_tokens=int(usage_meta.get("promptTokenCount") or 0),
                completion_tokens=int(usage_meta.get("candidatesTokenCount") or 0),
                total_tokens=int(usage_meta.get("totalTokenCount") or 0),
            )
        except Exception as exc:
            raise ProviderError(
                f"Invalid response payload from Gemini API: {exc}",
                provider=self.provider_name,
            ) from exc

        return ProviderResponse(
            content=content,
            model=model,
            provider=self.provider_name,
            account_id=self._account_id,
            usage=usage,
            raw_metadata={
                "finish_reason": candidates[0].get("finishReason") if candidates else None
            },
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
                detail="Timed out connecting to Gemini API.",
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
            _, message = _extract_gemini_error(response)
            return HealthCheckResult(
                ok=False,
                latency_ms=elapsed,
                detail=f"HTTP {response.status_code}: {message}",
            )

        model_count: int | None = None
        try:
            data = response.json()
            if isinstance(data, dict) and isinstance(data.get("models"), list):
                model_count = len(data["models"])
        except Exception:
            pass

        detail = (
            f"Gemini API reachable ({model_count} models listed)."
            if model_count is not None
            else "Gemini API reachable."
        )
        return HealthCheckResult(ok=True, latency_ms=elapsed, detail=detail)

    async def health_check(self) -> bool:
        result = await self.detailed_health_check()
        return result.ok
