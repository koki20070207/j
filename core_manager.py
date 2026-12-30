"""Start and inspect the local Jarvis Core process."""

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from config import CORE_API_BASE_URL, CORE_API_TIMEOUT_SEC, CORE_LOG_FILE

CORE_SCRIPT_PATH = Path(__file__).with_name("jarvis_core.py")
CORE_LAUNCHER_LOG = Path(f"{CORE_LOG_FILE}.launcher.log")


def check_core_status() -> dict | None:
    """Return Core health when its local API is responding."""
    try:
        with urllib.request.urlopen(
            f"{CORE_API_BASE_URL}/health",
            timeout=CORE_API_TIMEOUT_SEC,
        ) as response:
            health = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(health, dict) or health.get("status") != "ok":
        return None
    return health


def start_core_process() -> subprocess.Popen | None:
    """Start Core in the background if its health endpoint is not already live."""
    if check_core_status() is not None:
        return None
    if not CORE_SCRIPT_PATH.is_file():
        raise FileNotFoundError(f"Jarvis Coreが見つかりません: {CORE_SCRIPT_PATH}")

    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with CORE_LAUNCHER_LOG.open("a", encoding="utf-8") as launcher_log:
        process = subprocess.Popen(
            [sys.executable, str(CORE_SCRIPT_PATH)],
            cwd=str(CORE_SCRIPT_PATH.parent),
            stdin=subprocess.DEVNULL,
            stdout=launcher_log,
            stderr=subprocess.STDOUT,
            creationflags=creation_flags,
        )
    time.sleep(0.25)
    return_code = process.poll()
    if return_code is not None:
        raise RuntimeError(
            f"Coreが起動直後に終了しました（終了コード {return_code}）。"
            f"詳細ログ: {CORE_LAUNCHER_LOG}"
        )
    return process
