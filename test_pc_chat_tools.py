import json
import logging
from types import SimpleNamespace

import pytest

import llm_client
import tools


def test_pc_chat_tools_use_authenticated_core_api(monkeypatch):
    calls = []

    def fake_request(method, endpoint, **kwargs):
        calls.append((method, endpoint, kwargs))
        return {"entries": [{"name": "report.pdf", "is_dir": False}]}

    monkeypatch.setattr(tools, "request_core_api", fake_request)

    result = json.loads(tools.list_pc_files(r"C:\Users\Kouki\Documents"))

    assert result["entries"][0]["name"] == "report.pdf"
    assert calls == [
        ("GET", "/pc/files", {"params": {"root": r"C:\Users\Kouki\Documents"}})
    ]


def test_pc_chat_tool_rejects_unapproved_app_without_api_call(monkeypatch):
    monkeypatch.setattr(
        tools,
        "request_core_api",
        lambda *_args, **_kwargs: pytest.fail("unapproved apps must not reach Core"),
    )

    result = tools.launch_pc_app("powershell")

    assert "メモ帳" in result
    assert "電卓" in result


def test_pc_chat_tool_launches_only_allowlisted_app(monkeypatch):
    calls = []
    monkeypatch.setattr(
        tools,
        "request_core_api",
        lambda *args, **kwargs: calls.append((args, kwargs)) or {"status": "started"},
    )

    result = json.loads(tools.launch_pc_app("Notepad"))

    assert result["status"] == "started"
    assert calls == [(("POST", "/pc/apps/notepad"), {})]


def test_pc_tool_arguments_and_results_are_not_written_to_logs(monkeypatch, caplog):
    sensitive_path = r"C:\Users\Kouki\Private Folder"
    sensitive_filename = "secret-document-name.pdf"

    def list_private_files(root=None):
        return json.dumps({"files": [sensitive_filename]})

    list_private_files.__name__ = "list_pc_files"
    monkeypatch.setattr(llm_client, "AVAILABLE_TOOLS", [list_private_files])
    monkeypatch.setattr(
        llm_client.types,
        "Part",
        SimpleNamespace(
            from_function_response=lambda **kwargs: kwargs,
        ),
    )
    call = SimpleNamespace(
        name="list_pc_files",
        args={"root": sensitive_path},
    )

    with caplog.at_level(logging.INFO):
        llm_client._execute_tool_calls([call], user_query="指定フォルダーを見せて")

    assert "PC連携ツールを実行しました" in caplog.text
    assert sensitive_path not in caplog.text
    assert sensitive_filename not in caplog.text
