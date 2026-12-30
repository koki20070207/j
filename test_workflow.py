import pytest

from operation_dispatcher import OperationDispatchError
from workflow import run_workflow


def test_workflow_runs_bounded_steps():
    result = run_workflow([{"operation": "system_info", "request": {}}])
    assert result["status"] == "succeeded"


def test_workflow_rejects_too_many_steps():
    with pytest.raises(OperationDispatchError):
        run_workflow([{"operation": "system_info"}] * 6)


def test_workflow_validates_all_steps_before_executing(monkeypatch):
    executed = []
    monkeypatch.setattr(
        "workflow.dispatch_operation",
        lambda operation, request: executed.append((operation, request)),
    )

    with pytest.raises(OperationDispatchError):
        run_workflow([
            {"operation": "system_info"},
            {"operation": "launch_app", "request": {"app_name": "notepad", "command": "bad"}},
        ])

    assert executed == []


def test_workflow_rejects_nested_workflows_before_executing(monkeypatch):
    executed = []
    monkeypatch.setattr(
        "workflow.dispatch_operation",
        lambda operation, request: executed.append((operation, request)),
    )

    with pytest.raises(OperationDispatchError, match="入れ子"):
        run_workflow([
            {"operation": "system_info"},
            {"operation": "workflow", "request": {"steps": [{"operation": "system_info"}]}},
        ])

    assert executed == []


def test_workflow_rejects_invalid_argument_types_before_executing(monkeypatch):
    executed = []
    monkeypatch.setattr(
        "workflow.dispatch_operation",
        lambda operation, request: executed.append((operation, request)),
    )

    with pytest.raises(OperationDispatchError, match="型が正しくありません"):
        run_workflow([
            {"operation": "system_info"},
            {"operation": "launch_app", "request": {"app_name": None}},
        ])

    assert executed == []
