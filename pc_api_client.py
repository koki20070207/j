"""Authenticated client for the loopback-only Jarvis Core API."""

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from api_auth import get_core_api_token
from config import CORE_API_BASE_URL, CORE_API_TIMEOUT_SEC

CORE_API_OPERATION_TIMEOUT_SEC = max(CORE_API_TIMEOUT_SEC, 30.0)


class CoreApiClientError(RuntimeError):
    """A Core API request could not be completed successfully."""


def request_core_api(
    method: str,
    endpoint: str,
    *,
    params: dict[str, str] | None = None,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not endpoint.startswith("/") or "://" in endpoint:
        raise ValueError("Core API endpoint must be a relative path.")
    url = f"{CORE_API_BASE_URL}{endpoint}"
    if params:
        url = f"{url}?{urllib.parse.urlencode(params)}"
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    try:
        token = get_core_api_token()
    except (OSError, RuntimeError) as error:
        raise CoreApiClientError("Core APIのローカルトークンを読み取れません。") from error
    headers = {"X-Jarvis-Token": token}
    if body is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=body, headers=headers, method=method)

    try:
        with urllib.request.urlopen(request, timeout=CORE_API_OPERATION_TIMEOUT_SEC) as response:
            response_body = response.read(1_000_001)
    except urllib.error.HTTPError as error:
        try:
            detail_data = json.loads(error.read(4096).decode("utf-8"))
            detail = detail_data.get("detail", "Core API request failed")
        except (UnicodeDecodeError, json.JSONDecodeError):
            detail = "Core API returned an unreadable error response"
        raise CoreApiClientError(f"Core API ({error.code}): {detail}") from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise CoreApiClientError(
            "Jarvis Coreに接続できません。Coreが起動中か確認してください。"
        ) from error

    if len(response_body) > 1_000_000:
        raise CoreApiClientError("Core APIの応答が上限サイズを超えました。")
    try:
        result = json.loads(response_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise CoreApiClientError("Core APIから不正な応答が返されました。") from error
    if not isinstance(result, dict):
        raise CoreApiClientError("Core APIから想定外の応答形式が返されました。")
    return result
