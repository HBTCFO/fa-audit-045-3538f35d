from __future__ import annotations

import sys
from pathlib import Path

import uvicorn

from foodagent_local_backend import BackendConfig, create_app
from foodagent_local_backend.config import ConfigurationError


def main() -> int:
    root = Path(__file__).resolve().parent
    try:
        config = BackendConfig.from_environment(root).validate(
            require_pwa=True
        )
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    app = create_app(config)
    print(f"FoodAgent запущен: http://{config.host}:{config.port}")
    print("Окно Купера не открывается и не изменяется автоматически.")
    uvicorn.run(
        app,
        host=config.host,
        port=config.port,
        access_log=False,
        log_level="warning",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
