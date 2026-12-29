"""Local bearer-token provisioning for the Core API."""

import os
import secrets
import threading

from config import CORE_API_TOKEN_FILE

_token_lock = threading.Lock()


def get_core_api_token() -> str:
    """Read or atomically create the per-installation local API token."""
    token_path = CORE_API_TOKEN_FILE
    with _token_lock:
        try:
            with open(token_path, "r", encoding="ascii") as token_file:
                token = token_file.read().strip()
            if token:
                return token
            raise RuntimeError(f"Core API token file is empty: {token_path}")
        except FileNotFoundError:
            token = secrets.token_urlsafe(32)
            try:
                descriptor = os.open(
                    token_path,
                    os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                    0o600,
                )
            except FileExistsError:
                with open(token_path, "r", encoding="ascii") as token_file:
                    token = token_file.read().strip()
                if not token:
                    raise RuntimeError(f"Core API token file is empty: {token_path}")
                return token
            with os.fdopen(descriptor, "w", encoding="ascii") as token_file:
                token_file.write(token)
            return token
