"""
Jarvis Core — 常駐プロセスのエントリーポイント。

【これは何か】
Streamlit UI（app.py）とは別の、独立したプロセスとして動く「本体」。
Windowsログイン時に自動起動し、UI（ブラウザ）を閉じても動き続ける前提で作る。

【なぜ別プロセスにしているか】
自律タスクの実行やPC操作（Computer Use）は、ユーザーがチャット画面を
開いている間だけ動けばよいものではない。「指示を出したら、あとは裏で
進めておいてくれる」ためには、UIの有無に関係なく動き続けるプロセスが要る。

【なぜWindowsサービス（SCM経由）ではないか】
正式なWindowsサービスはSession 0上で動作し、デスクトップ操作
（マウス・キーボード制御、画面操作）ができない。そのため、
タスクスケジューラの「ログオン時」トリガーで起動する、ユーザーの
セッション内に常駐する通常のプロセスとして実装する
（登録は register_startup.py を参照）。

【現時点でできること】
・起動・二重起動防止・グレースフルシャットダウン・ハートビートログ（Step 1）。
・SQLiteデータ層の初期化（Step 2）。
・UIから状態確認・データ取得ができるローカルAPI（Step 3、core_api.py）。
・許可リスト済みの低リスク操作に限定したスケジューラ実行（Step 4）。
  任意コマンド実行や高リスク操作は引き続き拒否する。
"""

import os
import signal
import sys
import threading
import time
import urllib.error
import urllib.request

from config import (
    CORE_API_BASE_URL,
    CORE_API_HOST,
    CORE_API_PORT,
    CORE_API_POLL_INTERVAL_SEC,
    CORE_API_STARTUP_TIMEOUT_SEC,
    CORE_HEARTBEAT_INTERVAL_SEC,
    CORE_LOG_FILE,
    CORE_PID_FILE,
    RESOURCE_LOG_INTERVAL_SEC,
)
from db import init_db
from env_validation import validate_environment
from logging_setup import get_logger
from operation_dispatcher import OperationDispatchError, dispatch_operation
from operation_store import create_operation, finish_operation
from resource_monitor import ProcessResourceMonitor
from scheduler import list_due_tasks

# 起動方法（タスクスケジューラ／手動ダブルクリック等）によらず、常に
# このファイルがあるディレクトリを基準に相対パス（memos.json等）を解決する。
# working directoryに依存すると、タスクスケジューラ経由の起動時に
# ファイルが見つからない不具合が起きやすいため。
os.chdir(os.path.dirname(os.path.abspath(__file__)))

logger = get_logger(__name__, log_file=CORE_LOG_FILE)

_shutdown_event = threading.Event()


# ------------------------------------------------------------------
# 二重起動防止
# ------------------------------------------------------------------
def _pid_is_running(pid: int) -> bool:
    """指定PIDのプロセスが現在も生きているかを確認する（Windows/Unix両対応）。
     
    Args:
        pid: チェック対象のプロセスID。
     
    Returns:
        プロセスが実行中の場合True。確認に失敗した場合も安全側（True）を返す。
    """
    if os.name == "nt":
        # Windowsにはos.kill(pid, 0)の生存確認相当がないため、tasklistで確認する
        import subprocess
        try:
            result = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}"],
                capture_output=True, text=True, timeout=5,
            )
            is_running = str(pid) in result.stdout
            logger.debug("Windows tasklist確認完了: PID %d は%s", pid, "実行中" if is_running else "停止中")
            return is_running
        except subprocess.TimeoutExpired:
            logger.warning("Windows tasklist確認がタイムアウトしました（PID: %d）。安全側に倒して起動を止めます。", pid)
            return True
        except FileNotFoundError:
            logger.warning("tasklist コマンドが見つかりません。プロセス存在チェックをスキップします。")
            return False
        except Exception as e:
            logger.warning("プロセス確認中にエラーが発生しました（PID: %d）: %s。安全側に倒して起動を止めます。", pid, e)
            return True
    else:
        try:
            os.kill(pid, 0)
            logger.debug("Unix シグナルチェック完了: PID %d は実行中", pid)
            return True
        except ProcessLookupError:
            logger.debug("PID %d は停止中です", pid)
            return False
        except OSError as e:
            logger.warning("プロセス確認中にエラーが発生しました（PID: %d）: %s。安全側に倒して起動を止めます。", pid, e)
            return True


def _acquire_single_instance_lock() -> None:
    """既に起動中のjarvis_coreがいれば、ログを残してこのプロセスは終了する。

    PIDファイルが残っていても、そのPIDのプロセスが実際には存在しない
    （前回異常終了した等）場合は、古いPIDファイルとみなして上書きする。
    """
    if os.path.exists(CORE_PID_FILE):
        try:
            with open(CORE_PID_FILE, "r", encoding="utf-8") as f:
                old_pid = int(f.read().strip())
        except (ValueError, OSError):
            old_pid = None

        if old_pid is not None and _pid_is_running(old_pid):
            logger.error("Jarvis Coreは既にPID %d で起動中です。二重起動を中止します。", old_pid)
            sys.exit(1)
        else:
            logger.warning("古いPIDファイルを検出しました（PID %s は実行されていません）。上書きします。", old_pid)
            try:
                os.remove(CORE_PID_FILE)
            except OSError as error:
                logger.error("古いPIDファイルを削除できませんでした: %s", error)
                sys.exit(1)

    # stale PIDを除去した直後に別プロセスが作成する競合を防ぐため、
    # 作成と存在確認を1つのOS操作として実行する。
    try:
        file_descriptor = os.open(
            CORE_PID_FILE,
            os.O_CREAT | os.O_EXCL | os.O_WRONLY,
            0o600,
        )
    except FileExistsError:
        logger.error("PIDファイルが同時に作成されました。二重起動を中止します。")
        sys.exit(1)

    with os.fdopen(file_descriptor, "w", encoding="utf-8") as f:
        f.write(str(os.getpid()))


def _release_single_instance_lock() -> None:
    try:
        if os.path.exists(CORE_PID_FILE):
            os.remove(CORE_PID_FILE)
    except OSError as e:
        logger.warning("PIDファイルの削除に失敗しました: %s", e)


# ------------------------------------------------------------------
# シャットダウン処理
# ------------------------------------------------------------------
def _handle_shutdown_signal(signum, frame) -> None:
    logger.info("シャットダウン要求を受信しました（signal=%s）。次のループで安全に終了します。", signum)
    _shutdown_event.set()


def _register_signal_handlers() -> None:
    signal.signal(signal.SIGINT, _handle_shutdown_signal)
    signal.signal(signal.SIGTERM, _handle_shutdown_signal)
    # Windowsでコンソールを閉じた時に飛んでくるシグナル（存在する場合のみ登録）
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, _handle_shutdown_signal)


# ------------------------------------------------------------------
# ローカルAPI（UIとの連携。Step 3）
# ------------------------------------------------------------------
def _start_api_server(api_servers: list, api_error: list[BaseException]) -> None:
    """Run Uvicorn in a managed thread so Core can request graceful shutdown."""
    try:
        import uvicorn
        from core_api import app as api_app

        logger.info("Core APIを起動します: %s", CORE_API_BASE_URL)
        server = uvicorn.Server(
            uvicorn.Config(
                api_app,
                host=CORE_API_HOST,
                port=CORE_API_PORT,
                log_level="warning",
            )
        )
        api_servers.append(server)
        server.run()
    except BaseException as error:
        api_error.append(error)
        logger.exception("Core APIの起動に失敗しました。")


def _wait_for_api_server(api_thread: threading.Thread, api_error: list[BaseException]) -> None:
    """APIのhealthエンドポイントが応答するまで待ち、起動失敗を呼び出し元へ返す。"""
    health_url = f"{CORE_API_BASE_URL}/health"
    # Importing the API module can initialize ChromaDB and other dependencies.
    # A fixed 10-second deadline caused Task Scheduler starts to terminate the
    # otherwise healthy Core before uvicorn had finished binding its socket.
    deadline = time.monotonic() + CORE_API_STARTUP_TIMEOUT_SEC
    while time.monotonic() < deadline:
        if api_error:
            raise RuntimeError("Core APIの起動に失敗しました。") from api_error[0]
        if not api_thread.is_alive():
            raise RuntimeError("Core APIスレッドが起動直後に終了しました。")
        try:
            with urllib.request.urlopen(health_url, timeout=1) as response:
                if response.status == 200:
                    logger.info("Core APIの起動を確認しました。")
                    return
        except (urllib.error.URLError, TimeoutError, OSError):
            time.sleep(CORE_API_POLL_INTERVAL_SEC)

    raise TimeoutError(
        f"Core APIが{CORE_API_STARTUP_TIMEOUT_SEC:g}秒以内に起動しませんでした。"
    )


def _ensure_api_thread_running(
    api_thread: threading.Thread,
    api_error: list[BaseException],
) -> None:
    if api_error:
        raise RuntimeError("Core APIスレッドが異常終了しました。") from api_error[0]
    if not api_thread.is_alive():
        raise RuntimeError("Core APIスレッドが予期せず終了しました。")


# ------------------------------------------------------------------
# メインループ
# ------------------------------------------------------------------
def run_forever() -> None:
    _shutdown_event.clear()
    logger.info("=" * 60)
    logger.info("Jarvis Core を起動します（PID: %d）", os.getpid())
    logger.info("=" * 60)

    validate_environment()  # 必須環境変数をチェック
    _acquire_single_instance_lock()
    api_error: list[BaseException] = []
    api_server = []
    api_thread = None
    try:
        _register_signal_handlers()
        init_db()  # answer_cache / memos / chat_sessions用のSQLiteテーブルを用意（UI側と共有）
        api_thread = threading.Thread(
            target=_start_api_server,
            args=(api_server, api_error),
            daemon=True,
        )
        api_thread.start()
        _wait_for_api_server(api_thread, api_error)

        tick = 0
        resource_monitor = ProcessResourceMonitor(RESOURCE_LOG_INTERVAL_SEC)
        while not _shutdown_event.is_set():
            _ensure_api_thread_running(api_thread, api_error)
            tick += 1
            resource_monitor.log_if_due(logger)
            due_tasks = list_due_tasks()
            logger.info("生存確認（heartbeat #%d）。期限到来タスク: %d件", tick, len(due_tasks))
            for task in due_tasks:
                operation_id = create_operation(task["operation"], task["request"], "running")
                task_started_at = time.monotonic()
                try:
                    result = dispatch_operation(task["operation"], task["request"])
                except OperationDispatchError as error:
                    finish_operation(operation_id, "failed", error=str(error))
                    logger.warning(
                        "自律タスクを拒否しました（task_id=%s, operation=%s）: %s",
                        task["task_id"],
                        task["operation"],
                        error,
                    )
                except Exception as error:
                    finish_operation(operation_id, "failed", error=str(error))
                    logger.exception(
                        "自律タスク実行中に予期しないエラーが発生しました（task_id=%s, operation=%s）",
                        task["task_id"],
                        task["operation"],
                    )
                else:
                    finish_operation(operation_id, "succeeded", result)
                    logger.info(
                        "自律タスクを実行しました（task_id=%s, operation=%s, operation_id=%s）。",
                        task["task_id"],
                        task["operation"],
                        operation_id,
                    )
                finally:
                    logger.info(
                        "自律タスク処理時間: task_id=%s duration_ms=%.1f",
                        task["task_id"],
                        (time.monotonic() - task_started_at) * 1000,
                    )

            # イベント待機により、通常は指定間隔で起床し、シャットダウン要求時は即時に抜ける。
            _shutdown_event.wait(timeout=CORE_HEARTBEAT_INTERVAL_SEC)
    finally:
        logger.info("Jarvis Core を終了します。")
        if "api_server" in locals() and api_server:
            api_server[0].should_exit = True
            if api_thread is not None:
                api_thread.join(timeout=10)
            if api_thread is not None and api_thread.is_alive():
                logger.error("Core APIが10秒以内に正常終了しませんでした。")
        _release_single_instance_lock()


if __name__ == "__main__":
    run_forever()
