"""Run the existing Streamlit UI in a standalone Windows desktop window."""

import ctypes
import logging
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
APP_SCRIPT = APP_DIR / "app.py"
DESKTOP_LOG = APP_DIR / "jarvis_desktop.log"
STREAMLIT_START_TIMEOUT_SEC = 75
logger = logging.getLogger("jarvis.desktop")


def _find_free_port() -> int:
    with socket.socket() as server_socket:
        server_socket.bind(("127.0.0.1", 0))
        return server_socket.getsockname()[1]


def _start_streamlit(port: int) -> subprocess.Popen:
    command = [
        sys.executable,
        "-m",
        "streamlit",
        "run",
        str(APP_SCRIPT),
        "--server.address=127.0.0.1",
        f"--server.port={port}",
        "--server.headless=true",
        "--browser.gatherUsageStats=false",
    ]
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with DESKTOP_LOG.open("a", encoding="utf-8") as desktop_log:
        return subprocess.Popen(
            command,
            cwd=str(APP_DIR),
            stdin=subprocess.DEVNULL,
            stdout=desktop_log,
            stderr=subprocess.STDOUT,
            creationflags=creation_flags,
        )


def _wait_for_streamlit(process: subprocess.Popen, port: int) -> None:
    url = f"http://127.0.0.1:{port}/"
    deadline = time.monotonic() + STREAMLIT_START_TIMEOUT_SEC
    while time.monotonic() < deadline:
        return_code = process.poll()
        if return_code is not None:
            raise RuntimeError(
                f"Streamlitが起動直後に終了しました（終了コード {return_code}）。"
            )
        try:
            with urllib.request.urlopen(url, timeout=1) as response:
                if response.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError, OSError):
            time.sleep(0.25)
    raise TimeoutError(
        f"{STREAMLIT_START_TIMEOUT_SEC}秒以内にJarvis UIが起動しませんでした。"
    )


def _stop_streamlit(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def run_desktop() -> None:
    import webview

    port = _find_free_port()
    streamlit_process = _start_streamlit(port)
    try:
        _wait_for_streamlit(streamlit_process, port)
        webview.create_window(
            "Jarvis",
            f"http://127.0.0.1:{port}/",
            width=1280,
            height=900,
            min_size=(900, 650),
        )
        webview.start(gui="edgechromium")
    finally:
        _stop_streamlit(streamlit_process)


def _show_startup_error(error: Exception) -> None:
    details = f"Jarvisを起動できませんでした。\n\n{error}\n\nログ: {DESKTOP_LOG}"
    logger.exception("Jarvis desktop startup failed")
    if os.name == "nt":
        ctypes.windll.user32.MessageBoxW(None, details, "Jarvis", 0x10)
    else:
        print(details, file=sys.stderr)


def main() -> None:
    logging.basicConfig(
        filename=DESKTOP_LOG,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        encoding="utf-8",
    )
    try:
        run_desktop()
    except Exception as error:
        _show_startup_error(error)


if __name__ == "__main__":
    main()
