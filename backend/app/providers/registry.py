"""Provider adapter registry mapping `(provider, auth_type)` to concrete implementations."""

from __future__ import annotations

from typing import Any

from app.core.network import NetworkConfig, NetworkManager
from app.db.models import Account, AuthType, ProviderType
from app.providers.base import BaseProvider
from app.providers.cli_bridge import CLIBridgeProvider
from app.providers.gemini import GeminiProvider
from app.providers.mock import MockProvider
from app.providers.openai_compatible import OpenAICompatibleProvider

_DEFAULT_BASE_URLS: dict[ProviderType, str] = {
    ProviderType.OPENAI_COMPATIBLE: "https://api.openai.com/v1",
    ProviderType.CODEX: "https://api.openai.com/v1",
    ProviderType.COPILOT: "https://models.inference.ai.azure.com",
    ProviderType.ANTHROPIC: "https://api.anthropic.com/v1",
}


class ProviderRegistry:
    """Factory resolving the right `BaseProvider` adapter for an `Account`."""

    def __init__(
        self,
        *,
        timeout: float = 60.0,
        network_manager: NetworkManager | None = None,
    ) -> None:
        self._timeout = timeout
        self._network_manager = network_manager

    def _current_network_config(self) -> NetworkConfig:
        if self._network_manager is not None:
            return self._network_manager.get_config()
        return NetworkConfig(mode="direct")

    def create(
        self,
        account: Account,
        credentials: dict[str, Any] | None = None,
    ) -> BaseProvider:
        """Instantiate a configured `BaseProvider` for the given account record."""
        creds = credentials or {}
        net_cfg = self._current_network_config()

        if account.provider == ProviderType.MOCK or "mock_mode" in creds:
            return MockProvider(
                account_id=account.id,
                label=account.label,
                credentials=creds,
            )

        if account.auth_type == AuthType.CLI_BRIDGE or account.provider == ProviderType.ANTIGRAVITY:
            return CLIBridgeProvider(
                provider=account.provider.value,
                account_id=account.id,
                credentials=creds,
                timeout=self._timeout,
                network_config=net_cfg,
            )

        if account.provider == ProviderType.GEMINI:
            return GeminiProvider(
                account_id=account.id,
                base_url=account.base_url,
                credentials=creds,
                auth_type=account.auth_type.value,
                timeout=self._timeout,
                network_config=net_cfg,
            )

        return OpenAICompatibleProvider(
            provider=account.provider.value,
            account_id=account.id,
            base_url=account.base_url or _DEFAULT_BASE_URLS.get(account.provider),
            credentials=creds,
            timeout=self._timeout,
            network_config=net_cfg,
        )
