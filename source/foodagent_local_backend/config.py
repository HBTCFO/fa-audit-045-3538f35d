from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from kuper_browser_catalog.cdp import validate_cdp_endpoint


EXPECTED_STORE_ID = "6659"
EXPECTED_RETAILER_SLUG = "magnit_express"
EXPECTED_RETAILER_NAME = "Магнит Экспресс"
LOOPBACK_HOST = "127.0.0.1"


class ConfigurationError(RuntimeError):
    """Safe startup configuration error."""


@dataclass(frozen=True)
class BackendConfig:
    data_dir: Path
    pwa_dist: Path
    cdp_endpoint: str
    diagnostics_enabled: bool = False
    allow_codex_cli: bool = False
    host: str = LOOPBACK_HOST
    port: int = 8765
    store_id: str = EXPECTED_STORE_ID
    retailer_slug: str = EXPECTED_RETAILER_SLUG
    retailer_name: str = EXPECTED_RETAILER_NAME

    def validate(self, *, require_pwa: bool = False) -> "BackendConfig":
        if not isinstance(self.allow_codex_cli, bool):
            raise ConfigurationError(
                "Настройка локального инструмента сравнения некорректна."
            )
        if self.host != LOOPBACK_HOST:
            raise ConfigurationError(
                "FoodAgent можно запускать только на локальном адресе 127.0.0.1."
            )
        if isinstance(self.port, bool) or not 1024 <= self.port <= 65535:
            raise ConfigurationError("Локальный порт должен быть от 1024 до 65535.")
        if self.store_id != EXPECTED_STORE_ID:
            raise ConfigurationError("Поддерживается только подготовленный магазин.")
        if self.retailer_slug != EXPECTED_RETAILER_SLUG:
            raise ConfigurationError("Поддерживается только Магнит Экспресс.")
        try:
            validate_cdp_endpoint(self.cdp_endpoint)
        except Exception as exc:
            raise ConfigurationError(
                "Укажите локальный адрес подготовленного окна Купера."
            ) from exc
        if require_pwa and not (self.pwa_dist / "index.html").is_file():
            raise ConfigurationError(
                "PWA ещё не собрана. Выполните `npm run build` в "
                "foodagent-assisted-pwa-0.7.2 и запустите backend снова."
            )
        return self

    @classmethod
    def from_environment(cls, root: Path) -> "BackendConfig":
        default_pwa = root.parent / "foodagent-assisted-pwa-0.7.2" / "dist"
        diagnostics_value = os.environ.get(
            "FOODAGENT_DIAGNOSTICS",
            "0",
        )
        if diagnostics_value not in {"0", "1"}:
            raise ConfigurationError(
                "Диагностика может быть включена только значением 1."
            )
        allow_codex_cli_value = os.environ.get(
            "FOODAGENT_ALLOW_CODEX_CLI",
            "0",
        )
        if allow_codex_cli_value not in {"0", "1"}:
            raise ConfigurationError(
                "Локальный инструмент сравнения можно включить только "
                "значением 1."
            )
        config = cls(
            data_dir=Path(
                os.environ.get("FOODAGENT_DATA_DIR", str(root / "data"))
            ).expanduser(),
            pwa_dist=Path(
                os.environ.get("FOODAGENT_PWA_DIST", str(default_pwa))
            ).expanduser(),
            cdp_endpoint=os.environ.get(
                "FOODAGENT_CDP_ENDPOINT", "http://127.0.0.1:9223"
            ),
            diagnostics_enabled=diagnostics_value == "1",
            allow_codex_cli=allow_codex_cli_value == "1",
            host=os.environ.get("FOODAGENT_HOST", LOOPBACK_HOST),
            port=int(os.environ.get("FOODAGENT_PORT", "8765")),
        )
        return config.validate()
