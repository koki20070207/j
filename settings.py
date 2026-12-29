"""Validated runtime settings loaded from environment variables."""

import os
from dataclasses import dataclass
from typing import Callable, Mapping, TypeVar

T = TypeVar("T")


@dataclass(frozen=True)
class Settings:
    core_api_host: str
    core_api_port: int
    core_api_timeout_sec: float
    core_api_startup_timeout_sec: float
    core_api_poll_interval_sec: float
    core_heartbeat_interval_sec: int
    resource_log_interval_sec: int
    log_max_bytes: int
    log_backup_count: int
    memory_max_conversations: int
    answer_cache_ttl_sec: int
    gemini_model_name: str

    @property
    def core_api_base_url(self) -> str:
        host = f"[{self.core_api_host}]" if ":" in self.core_api_host else self.core_api_host
        return f"http://{host}:{self.core_api_port}"


def _read_number(
    env: Mapping[str, str],
    name: str,
    default: T,
    converter: Callable[[str], T],
    minimum: int | float,
    maximum: int | float,
) -> T:
    raw = env.get(name)
    if raw is None:
        return default
    try:
        value = converter(raw)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{name} must be a valid number") from error
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    values = os.environ if env is None else env
    host = values.get("JARVIS_CORE_API_HOST", "127.0.0.1").strip()
    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("JARVIS_CORE_API_HOST must be a loopback address")
    model = values.get("JARVIS_GEMINI_MODEL", "gemini-2.5-flash").strip()
    if not model:
        raise ValueError("JARVIS_GEMINI_MODEL cannot be empty")

    return Settings(
        core_api_host=host,
        core_api_port=_read_number(values, "JARVIS_CORE_API_PORT", 8765, int, 1, 65535),
        core_api_timeout_sec=_read_number(values, "JARVIS_CORE_API_TIMEOUT_SEC", 1.0, float, 0.1, 60.0),
        core_api_startup_timeout_sec=_read_number(values, "JARVIS_CORE_API_STARTUP_TIMEOUT_SEC", 75.0, float, 5.0, 300.0),
        core_api_poll_interval_sec=_read_number(values, "JARVIS_CORE_API_POLL_INTERVAL_SEC", 0.2, float, 0.05, 5.0),
        core_heartbeat_interval_sec=_read_number(values, "JARVIS_CORE_HEARTBEAT_INTERVAL_SEC", 60, int, 1, 3600),
        resource_log_interval_sec=_read_number(values, "JARVIS_RESOURCE_LOG_INTERVAL_SEC", 300, int, 30, 86400),
        log_max_bytes=_read_number(values, "JARVIS_LOG_MAX_BYTES", 1_000_000, int, 10_000, 100_000_000),
        log_backup_count=_read_number(values, "JARVIS_LOG_BACKUP_COUNT", 3, int, 1, 20),
        memory_max_conversations=_read_number(values, "JARVIS_MEMORY_MAX_CONVERSATIONS", 500, int, 10, 100_000),
        answer_cache_ttl_sec=_read_number(values, "JARVIS_ANSWER_CACHE_TTL_SEC", 3600, int, 0, 31_536_000),
        gemini_model_name=model,
    )
