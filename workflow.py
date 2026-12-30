"""上限付きの低リスク複数ステップワークフロー実行。"""

from typing import Any, Dict, List

from operation_dispatcher import (
    OperationDispatchError,
    dispatch_operation,
    validate_operation_request,
)

MAX_WORKFLOW_STEPS = 5


def run_workflow(steps: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not isinstance(steps, list) or not steps or len(steps) > MAX_WORKFLOW_STEPS:
        raise OperationDispatchError("ワークフローは1〜5ステップで指定してください。")
    validated_steps = []
    for step in steps:
        if not isinstance(step, dict) or set(step) - {"operation", "request"}:
            raise OperationDispatchError("各ステップにはoperationと任意のrequestだけ指定できます。")
        if "operation" not in step:
            raise OperationDispatchError("各ステップにはoperationが必要です。")
        operation = step["operation"]
        if operation == "workflow":
            raise OperationDispatchError("ワークフローの入れ子実行は許可されていません。")
        request = validate_operation_request(operation, step.get("request"))
        validated_steps.append((operation, request))

    results = []
    for operation, request in validated_steps:
        result = dispatch_operation(operation, request)
        results.append(result)
    return {"status": "succeeded", "steps": len(results), "results": results}
