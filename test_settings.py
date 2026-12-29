"""Environment-backed settings validation tests."""

import pytest

from settings import load_settings


def test_settings_apply_valid_environment_overrides():
    settings = load_settings({
        "JARVIS_CORE_API_PORT": "9000",
        "JARVIS_LOG_BACKUP_COUNT": "5",
        "JARVIS_GEMINI_MODEL": "gemini-test",
    })

    assert settings.core_api_port == 9000
    assert settings.log_backup_count == 5
    assert settings.gemini_model_name == "gemini-test"


def test_core_api_base_url_brackets_ipv6_loopback():
    settings = load_settings({"JARVIS_CORE_API_HOST": "::1", "JARVIS_CORE_API_PORT": "9000"})

    assert settings.core_api_base_url == "http://[::1]:9000"


@pytest.mark.parametrize(
    "values",
    [
        {"JARVIS_CORE_API_PORT": "not-a-port"},
        {"JARVIS_CORE_API_PORT": "70000"},
        {"JARVIS_CORE_API_HOST": "0.0.0.0"},
        {"JARVIS_GEMINI_MODEL": "  "},
    ],
)
def test_settings_reject_invalid_values(values):
    with pytest.raises(ValueError):
        load_settings(values)
