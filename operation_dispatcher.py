"""許可された低リスク操作だけを実行する共通ディスパッチャ。"""

from typing import Any, Dict

from pc_tools import (
    PCOperationError,
    get_system_info,
    launch_app,
    list_directory,
    open_url,
    read_url,
    search_files,
    show_notification,
    move_file,
)


class OperationDispatchError(ValueError):
    """操作名または操作引数が許可範囲外の場合に発生する。"""


_OPERATION_KEYS = {
    "system_info": (set(), set()),
    "list_files": (set(), {"root"}),
    "search_files": ({"pattern"}, {"pattern", "root"}),
    "launch_app": ({"app_name"}, {"app_name"}),
    "open_url": ({"url"}, {"url"}),
    "read_url": ({"url"}, {"url"}),
    "notification": ({"title", "message"}, {"title", "message"}),
    "move_file": ({"source", "destination"}, {"source", "destination"}),
    "workflow": ({"steps"}, {"steps"}),
}

_OPERATION_TYPES = {
    "system_info": {},
    "list_files": {"root": (str, type(None))},
    "search_files": {"pattern": str, "root": (str, type(None))},
    "launch_app": {"app_name": str},
    "open_url": {"url": str},
    "read_url": {"url": str},
    "notification": {"title": str, "message": str},
    "move_file": {"source": str, "destination": str},
    "workflow": {"steps": list},
}

SUPPORTED_OPERATIONS = frozenset(_OPERATION_KEYS)


def dispatch_operation(operation: str, request: Dict[str, Any] | None = None) -> Dict[str, Any]:
    """操作名と引数を許可リストに照合して実行する。"""
    payload = validate_operation_request(operation, request)
    try:
        if operation == "system_info":
            return get_system_info()
        if operation == "list_files":
            return {"entries": list_directory(payload.get("root"))}
        if operation == "search_files":
            return {"files": search_files(payload["pattern"], payload.get("root"))}
        if operation == "launch_app":
            return launch_app(payload["app_name"])
        if operation == "open_url":
            return open_url(payload["url"])
        if operation == "read_url":
            return read_url(payload["url"])
        if operation == "notification":
            return show_notification(payload["title"], payload["message"])
        if operation == "move_file":
            return move_file(payload["source"], payload["destination"])
        if operation == "workflow":
            from workflow import run_workflow

            return run_workflow(payload["steps"])
    except (KeyError, TypeError, PCOperationError) as error:
        raise OperationDispatchError(str(error)) from error


def validate_operation_request(
    operation: str,
    request: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """Validate an operation's complete argument shape without executing it."""
    if not isinstance(operation, str) or operation not in SUPPORTED_OPERATIONS:
        raise OperationDispatchError(f"許可されていない操作です: {operation}")
    if request is None:
        payload = {}
    elif isinstance(request, dict):
        payload = request
    else:
        raise OperationDispatchError("操作引数はオブジェクトで指定してください。")

    required_keys, allowed_keys = _OPERATION_KEYS[operation]
    missing_keys = required_keys - payload.keys()
    extra_keys = payload.keys() - allowed_keys
    if missing_keys:
        raise OperationDispatchError("操作に必要な引数が不足しています。")
    if extra_keys:
        raise OperationDispatchError("操作引数に許可されていない項目があります。")
    for key, expected_type in _OPERATION_TYPES[operation].items():
        if key in payload and not isinstance(payload[key], expected_type):
            raise OperationDispatchError(f"操作引数「{key}」の型が正しくありません。")
    return payload
