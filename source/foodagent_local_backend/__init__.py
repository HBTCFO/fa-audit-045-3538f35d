"""Loopback-only FoodAgent backend."""

from .app import create_app
from .config import BackendConfig

__all__ = ["BackendConfig", "create_app"]
