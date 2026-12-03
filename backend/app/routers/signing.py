"""审签委派接口：委派、受理、批准、权限核验和项目启用清单。

这些路径必须注册在通用资源路由 /api/{module} 之前，否则
/api/signing/delegations 会被当成 {module}=signing、{entry_id}=delegations。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from app.schemas import ActionResult
from app.services import signing

router = APIRouter(prefix="/api/signing", tags=["审签委派"])


def _fail(error: signing.SigningError) -> ActionResult:
    return ActionResult(ok=False, message=error.message, code=error.code)


def _ok(message: str, **data: Any) -> ActionResult:
    # ActionResult 允许额外键；具名业务对象直接放在回包顶层。
    return ActionResult(ok=True, message=message, **data)


@router.post("/delegations", response_model=ActionResult)
def create_delegation(payload: dict[str, Any]) -> ActionResult:
    try:
        delegation = signing.create_delegation(payload)
    except signing.SigningError as error:
        return _fail(error)
    return _ok("审签委派已登记", delegation=delegation)


@router.get("/delegations", response_model=ActionResult)
def list_delegations(
    project: str | None = Query(default=None),
    delegate: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> ActionResult:
    try:
        rows = signing.list_delegations(
            project=project, delegate=delegate, status=status
        )
    except signing.SigningError as error:
        return _fail(error)
    return _ok("审签委派列表", items=rows, total=len(rows))


@router.post("/delegations/{delegation_id}/revoke", response_model=ActionResult)
def revoke_delegation(delegation_id: int, payload: dict[str, Any] | None = None) -> ActionResult:
    try:
        delegation = signing.revoke_delegation(delegation_id, payload or {})
    except signing.SigningError as error:
        return _fail(error)
    return _ok("审签委派已收回", delegation=delegation)


@router.post("/work-items", response_model=ActionResult)
def accept_work_item(payload: dict[str, Any]) -> ActionResult:
    try:
        item = signing.accept_work_item(payload)
    except signing.SigningError as error:
        return _fail(error)
    return _ok("审签办件已受理", work_item=item)


@router.get("/work-items", response_model=ActionResult)
def list_work_items(
    project: str | None = Query(default=None),
    delegate: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> ActionResult:
    try:
        rows = signing.list_work_items(project=project, delegate=delegate, status=status)
    except signing.SigningError as error:
        return _fail(error)
    return _ok("审签办件列表", items=rows, total=len(rows))


@router.get("/work-items/{work_item_id}", response_model=ActionResult)
def get_work_item(work_item_id: int) -> ActionResult:
    try:
        item = signing.get_work_item(work_item_id)
    except signing.SigningError as error:
        return _fail(error)
    return _ok("审签办件", work_item=item)


@router.post("/work-items/{work_item_id}/approve", response_model=ActionResult)
def approve_work_item(work_item_id: int, payload: dict[str, Any]) -> ActionResult:
    try:
        result = signing.approve_work_item(work_item_id, payload)
    except signing.SigningError as error:
        return _fail(error)
    replayed = bool(result.get("replayed"))
    view = result.get("decision", {})
    message = "已重放原决定，未重新授权" if replayed else "审签已批准"
    return _ok(
        message,
        replayed=replayed,
        decision=view,
        enablement=result.get("enablement"),
        work_item=result.get("work_item"),
    )


# 兼容动作式调用：POST /api/signing/work-items/{id}/actions {"action": "批准"}
@router.post("/work-items/{work_item_id}/actions", response_model=ActionResult)
def work_item_action(work_item_id: int, payload: dict[str, Any]) -> ActionResult:
    action = str(payload.get("action", "")).strip()
    if action not in ("批准", "批准方案"):
        return ActionResult(
            ok=False, message=f"动作「{action}」不属于审签办件可执行范围", code="INVALID_ACTION"
        )
    return approve_work_item(work_item_id, payload)


@router.get("/decisions/{request_key}", response_model=ActionResult)
def get_decision(request_key: str) -> ActionResult:
    try:
        decision = signing.get_decision(request_key)
    except signing.SigningError as error:
        return _fail(error)
    return _ok("已查到原决定", decision=decision)


@router.post("/qualification", response_model=ActionResult)
def check_qualification(payload: dict[str, Any]) -> ActionResult:
    result = signing.qualification(payload)
    return ActionResult(
        ok=bool(result.get("qualified")),
        message=str(result.get("message", "")),
        code=str(result.get("code", "")),
        qualification=result,
    )


@router.get("/projects/{project}/enablement", response_model=ActionResult)
def project_enablement(
    project: str,
    protocol_id: int | None = Query(default=None, alias="protocolId"),
) -> ActionResult:
    try:
        view = signing.enablement_view(project, protocol_id)
    except signing.SigningError as error:
        return _fail(error)
    return _ok("项目启用清单", enablement=view)


@router.get("/projects/{project}/authorizations", response_model=ActionResult)
def project_authorizations(
    project: str,
    protocol_id: int | None = Query(default=None, alias="protocolId"),
) -> ActionResult:
    try:
        rows = signing.authorizations(project, protocol_id)
    except signing.SigningError as error:
        return _fail(error)
    return _ok("项目历史授权", items=rows, total=len(rows))
