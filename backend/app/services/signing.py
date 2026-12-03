"""审签委派领域服务。

实验项目自身没有临时委派方案审批的权限，这里为项目负责人增加有起止
日期的审签代理：代理人只能批准委派范围内的方案，审批结果同步写入项目
启用清单。

几条硬性规则：

* 授权按**受理时点**核验。受理时委派有效，之后收回也不追溯否定已经
  受理的办件；收回生效之后新受理的办件一律拒绝。
* 办件受理时冻结渠道、委派编号和授权起止日期。审批只认这份受理凭证，
  普通打开的页面、口头委托都不能推断审签资格。
* 审批请求带请求编号（幂等键）。回包中断后用同一编号重试，只返回原来
  的决定及当时冻结的授权依据，不会重新解析或引用新委派。
* 方案编号可能在不同项目间相同，权限按“项目 + 方案记录id + 委派范围”
  核验，同编号的另一项目方案不会进入本项目的启用清单。
"""
from __future__ import annotations

from datetime import date, datetime, timezone
import hashlib
import hmac
import uuid
from typing import Any

from app.store import store

DELEGATION_MODULE = "signing_delegations"
WORK_ITEM_MODULE = "signing_work_items"
DECISION_MODULE = "signing_decisions"
ENABLEMENT_MODULE = "project_enablement"

SIGNING_MODULES = (
    DELEGATION_MODULE,
    WORK_ITEM_MODULE,
    DECISION_MODULE,
    ENABLEMENT_MODULE,
)

# 只有委派审签渠道可以被受理；普通打开的页面和口头委托不构成受理。
DELEGATED_CHANNEL = "委派审签"

for _module in SIGNING_MODULES:
    store.ensure_module(_module)


class SigningError(Exception):
    """业务校验失败；路由层把它转成 {ok: false, message, code}。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _now() -> datetime:
    # 保留微秒：受理与收回的先后顺序要靠这个精度区分。
    return datetime.now(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.isoformat()


def _parse_moment(value: Any) -> datetime:
    """接受日期或 ISO 时点；无时区按 UTC 处理。"""
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, date):
        moment = datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    else:
        text = str(value or "").strip()
        if not text:
            raise SigningError("INVALID_TIME", "时间不能为空")
        try:
            moment = datetime.fromisoformat(text)
        except ValueError:
            try:
                day = date.fromisoformat(text)
            except ValueError as exc:
                raise SigningError("INVALID_TIME", f"时间格式不正确：{text}") from exc
            moment = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment


def _next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0)) for row in rows), default=0) + 1


def _lookup(module: str, entry_id: int) -> dict[str, Any] | None:
    return store.find(module, entry_id)


def _resolve_project(value: Any) -> dict[str, Any]:
    projects = store.rows("project")
    text = str(value if value is not None else "").strip()
    if text.isdigit():
        row = next(
            (item for item in projects if int(item.get("id", 0)) == int(text)), None
        )
    else:
        row = next(
            (item for item in projects if str(item.get("项目名称", "")) == text), None
        )
    if row is None:
        raise SigningError("PROJECT_NOT_FOUND", f"实验项目「{value}」不存在")
    return row


def _resolve_protocol(
    value: Any = None,
    number: str | None = None,
    version: str | None = None,
    project_id: int | None = None,
) -> dict[str, Any]:
    protocols = store.rows("protocol")
    text = str(value if value is not None else "").strip()
    if text.isdigit():
        protocol_id = int(text)
        row = next(
            (item for item in protocols if int(item.get("id", 0)) == protocol_id),
            None,
        )
        if row is None:
            raise SigningError("PROTOCOL_NOT_FOUND", f"实验方案 {protocol_id} 不存在")
        if project_id is not None and "所属项目" in row:
            if int(row.get("所属项目", 0)) != int(project_id):
                raise SigningError(
                    "PROJECT_MISMATCH",
                    f"实验方案 {protocol_id} 不属于项目 {project_id}",
                )
        return row
    if text:
        number = text
    rows = [
        row for row in protocols if str(row.get("方案编号", "")) == str(number or "")
    ]
    if project_id is not None:
        scoped = [row for row in rows if int(row.get("所属项目", 0)) == int(project_id)]
        if scoped:
            rows = scoped
    if version:
        rows = [row for row in rows if str(row.get("方案版本", "")) == str(version)]
    if not rows:
        raise SigningError("PROTOCOL_NOT_FOUND", f"方案编号「{number}」不存在")
    if len(rows) > 1:
        # 甲、乙两个项目可能共用同一个方案编号，光凭编号无法确定委派对象。
        raise SigningError(
            "PROTOCOL_AMBIGUOUS",
            f"方案编号「{number}」对应多份实验方案，请指定方案id或项目后再操作",
        )
    return rows[0]


def _delegation_by_id(delegation_id: int) -> dict[str, Any]:
    row = _lookup(DELEGATION_MODULE, delegation_id)
    if row is None:
        raise SigningError("DELEGATION_NOT_FOUND", f"审签委派 {delegation_id} 不存在")
    return row


def _date_window_matches(delegation: dict[str, Any], moment: datetime) -> bool:
    start = _parse_moment(delegation.get("起始日期"))
    end = _parse_moment(delegation.get("结束日期"))
    return start.date() <= moment.date() <= end.date()


def _delegation_active_on(delegation: dict[str, Any], moment: datetime) -> bool:
    """判断委派在某一时点是否有效（收回生效时点不早于该时点）。"""
    if not _date_window_matches(delegation, moment):
        return False
    revoked_at = delegation.get("收回生效时点")
    if revoked_at and moment >= _parse_moment(revoked_at):
        return False
    if delegation.get("状态") == "已收回" and not revoked_at:
        return False
    return True


def _fingerprint(work_item: dict[str, Any], signer: str) -> str:
    raw = f"{work_item['id']}|{work_item['项目']}|{work_item['方案id']}|{signer}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _decision_by_key(key: str) -> dict[str, Any] | None:
    return next(
        (row for row in store.rows(DECISION_MODULE) if str(row.get("请求编号", "")) == key),
        None,
    )


def _public_delegation(row: dict[str, Any]) -> dict[str, Any]:
    return dict(row)


def _public_work_item(row: dict[str, Any]) -> dict[str, Any]:
    """办件对外展示受理凭证、渠道和授权期限，收回后仍可查到。"""
    item = dict(row)
    item["授权期限"] = f"{row.get('授权起始')} 至 {row.get('授权结束')}"
    delegation = _lookup(DELEGATION_MODULE, int(row.get("委派id", 0)))
    item["委派现状"] = (delegation or {}).get("状态", "未知")
    item["委派收回生效时点"] = (delegation or {}).get("收回生效时点")
    return item


def _decision_view(decision: dict[str, Any], replayed: bool = False) -> dict[str, Any]:
    view = dict(decision)
    view["决定id"] = decision.get("id")
    view["授权期限"] = f"{decision.get('授权起始')} 至 {decision.get('授权结束')}"
    if replayed:
        view["重放"] = True
        view["说明"] = "同一请求编号命中已提交的原决定；本次未重新核验或引用任何新委派"
    return view


def _enablement_events(project_id: int, protocol_id: int | None = None) -> list[dict[str, Any]]:
    rows = [
        row for row in store.rows(ENABLEMENT_MODULE)
        if int(row.get("项目", 0)) == int(project_id)
    ]
    if protocol_id is not None:
        rows = [row for row in rows if int(row.get("方案id", 0)) == int(protocol_id)]
    return sorted(rows, key=lambda row: int(row.get("id", 0)))


# --------------------------------------------------------------------------
# 委派
# --------------------------------------------------------------------------
def create_delegation(values: dict[str, Any]) -> dict[str, Any]:
    """新增有起止日期的审签代理，必须挂在项目负责人名下。"""
    project = _resolve_project(values.get("项目"))
    project_id = int(project["id"])
    owner = str(project.get("负责人", "") or "").strip()
    declared_owner = str(values.get("负责人", "") or "").strip()
    if declared_owner and declared_owner != owner:
        raise SigningError(
            "OWNER_MISMATCH",
            f"委派必须挂在项目负责人「{owner}」名下，不能由「{declared_owner}」代挂",
        )
    if not owner:
        raise SigningError("OWNER_MISSING", "项目尚未登记负责人，无法挂接审签委派")

    delegate = str(values.get("代理人", "") or "").strip()
    if not delegate:
        raise SigningError("DELEGATE_MISSING", "缺少代理人")
    if delegate == owner:
        raise SigningError("DELEGATE_IS_OWNER", "代理人不能是项目负责人本人")

    try:
        start = _parse_moment(values.get("起始日期")).date()
        end = _parse_moment(values.get("结束日期")).date()
    except SigningError:
        raise SigningError("INVALID_WINDOW", "审签代理必须有明确的起止日期")
    if start > end:
        raise SigningError("INVALID_WINDOW", "审签委派的起始日期不能晚于结束日期")
    version = str(values.get("方案版本", "") or "").strip() or None

    protocol_ids = values.get("方案ids") or values.get("方案id")
    if isinstance(protocol_ids, (list, tuple)):
        if not protocol_ids:
            raise SigningError("SCOPE_MISSING", "委派范围不能为空")
        protocols = [
            _resolve_protocol(pid, version=version, project_id=project_id)
            for pid in protocol_ids
        ]
    elif protocol_ids not in (None, ""):
        protocols = [
            _resolve_protocol(protocol_ids, version=version, project_id=project_id)
        ]
    else:
        number = str(values.get("方案编号", "") or "").strip()
        if not number:
            raise SigningError("SCOPE_MISSING", "缺少委派范围内的方案")
        protocols = [
            _resolve_protocol(number, number, version, project_id=project_id)
        ]

    if version:
        mismatched = [
            p for p in protocols if str(p.get("方案版本", "")) != version
        ]
        if mismatched:
            raise SigningError(
                "VERSION_MISMATCH",
                f"委派版本「{version}」与所选方案版本不一致",
            )
    if len({str(p.get("方案编号", "")) for p in protocols}) > 1:
        raise SigningError("SCOPE_MIXED", "一次委派只能覆盖同一方案编号的方案")

    # 委派范围只认属于本项目的方案，避免把同编号的另一项目方案带进来。
    for protocol in protocols:
        if "所属项目" in protocol and int(protocol.get("所属项目", 0)) != project_id:
            raise SigningError(
                "PROJECT_MISMATCH",
                f"方案「{protocol.get('方案编号')}」不属于项目「{project.get('项目名称')}」",
            )

    numbers = [str(item.get("方案编号", "")) for item in protocols]
    versions = {str(item.get("方案版本", "")) for item in protocols}
    with store.edit(DELEGATION_MODULE):
        rows = store.rows(DELEGATION_MODULE)
        delegation = {
            "id": _next_id(rows),
            "项目": project_id,
            "项目名称": str(project.get("项目名称", "")),
            "负责人": owner,
            "代理人": delegate,
            "起始日期": start.isoformat(),
            "结束日期": end.isoformat(),
            "状态": "有效",
            "方案ids": [int(item["id"]) for item in protocols],
            "方案编号": "、".join(numbers),
            "方案编号列表": numbers,
            "方案版本": (
                "、".join(sorted(versions)) if len(versions) > 1 else next(iter(versions), "")
            ),
            "创建时点": _iso(_now()),
            "收回时点": None,
            "收回生效时点": None,
            "收回原因": "",
        }
        rows.append(delegation)
        return _public_delegation(delegation)


def revoke_delegation(delegation_id: int, values: dict[str, Any] | None = None) -> dict[str, Any]:
    """收回委派；可带生效时点，用来判定受理时授权是否已经失效。"""
    values = values or {}
    with store.edit(DELEGATION_MODULE):
        delegation = _delegation_by_id(delegation_id)
        if delegation.get("状态") == "已收回":
            return _public_delegation(delegation)
        effective = (
            _parse_moment(values.get("生效时点")) if values.get("生效时点") else _now()
        )
        delegation["状态"] = "已收回"
        delegation["收回时点"] = _iso(_now())
        delegation["收回生效时点"] = _iso(effective)
        delegation["收回原因"] = str(values.get("原因", "") or "")
        return _public_delegation(delegation)


def list_delegations(
    *, project: Any = None, delegate: str | None = None, status: str | None = None
) -> list[dict[str, Any]]:
    rows = list(store.rows(DELEGATION_MODULE))
    if project not in (None, ""):
        project_row = _resolve_project(project)
        rows = [row for row in rows if int(row.get("项目", 0)) == int(project_row["id"])]
    if delegate:
        rows = [row for row in rows if str(row.get("代理人", "")) == delegate]
    if status:
        rows = [row for row in rows if str(row.get("状态", "")) == status]
    return sorted(rows, key=lambda row: int(row.get("id", 0)))


# --------------------------------------------------------------------------
# 受理
# --------------------------------------------------------------------------
def _active_delegation(
    *, project_id: int, protocol_id: int, delegate: str, moment: datetime
) -> dict[str, Any] | None:
    candidates = []
    for row in store.rows(DELEGATION_MODULE):
        if int(row.get("项目", 0)) != project_id:
            continue
        if int(protocol_id) not in [int(item) for item in row.get("方案ids", [])]:
            continue
        if str(row.get("代理人", "")) != delegate:
            continue
        if not _delegation_active_on(row, moment):
            continue
        candidates.append(row)
    return (
        sorted(candidates, key=lambda row: int(row.get("id", 0)))[-1]
        if candidates
        else None
    )


def accept_work_item(values: dict[str, Any]) -> dict[str, Any]:
    """代理人领取委派范围内的审签办件，受理时冻结渠道和授权期限。"""
    project = _resolve_project(values.get("项目"))
    project_id = int(project["id"])
    protocol = _resolve_protocol(
        values.get("方案id") or values.get("方案"),
        values.get("方案编号"),
        values.get("方案版本"),
        project_id=project_id,
    )
    delegate = str(values.get("签署者") or values.get("代理人") or "").strip()
    if not delegate:
        raise SigningError("SIGNER_MISSING", "缺少办理人（签署者）")
    channel = str(values.get("渠道") or DELEGATED_CHANNEL).strip()
    if channel != DELEGATED_CHANNEL:
        raise SigningError(
            "CHANNEL_INVALID",
            "只有委派审签渠道可以受理；普通打开的页面或口头委托不能作为审签资格",
        )

    moment = _now()
    delegation = _active_delegation(
        project_id=project_id,
        protocol_id=int(protocol["id"]),
        delegate=delegate,
        moment=moment,
    )
    if delegation is None:
        # 已收回的委派要明确报错，方便区分“范围外”和“已收回”。
        revoked = [
            row for row in store.rows(DELEGATION_MODULE)
            if int(row.get("项目", 0)) == project_id
            and int(protocol["id"]) in [int(item) for item in row.get("方案ids", [])]
            and str(row.get("代理人", "")) == delegate
            and row.get("状态") == "已收回"
        ]
        if revoked:
            raise SigningError(
                "DELEGATION_REVOKED",
                "委派已经收回，收回后新受理的审签一律拒绝",
            )
        raise SigningError(
            "OUT_OF_SCOPE",
            f"「{delegate}」在项目「{project.get('项目名称')}」的"
            f"「{protocol.get('方案编号')}」上没有有效委派",
        )

    with store.edit(WORK_ITEM_MODULE):
        rows = store.rows(WORK_ITEM_MODULE)
        existing = next(
            (
                row for row in rows
                if int(row.get("项目", 0)) == project_id
                and int(row.get("方案id", 0)) == int(protocol["id"])
                and str(row.get("代理人", "")) == delegate
                and str(row.get("委派id", "")) in ("", str(delegation["id"]))
                and str(row.get("状态", "")) == "待批准"
            ),
            None,
        )
        if existing is not None:
            return _public_work_item(existing)

        item = {
            "id": _next_id(rows),
            "项目": project_id,
            "项目名称": str(project.get("项目名称", "")),
            "方案id": int(protocol["id"]),
            "方案编号": str(protocol.get("方案编号", "")),
            "方案版本": str(protocol.get("方案版本", "")),
            "代理人": delegate,
            "渠道": DELEGATED_CHANNEL,
            "受理时点": _iso(moment),
            "受理凭证": uuid.uuid4().hex,
            "委派id": int(delegation["id"]),
            "授权起始": str(delegation.get("起始日期")),
            "授权结束": str(delegation.get("结束日期")),
            "状态": "待批准",
            "批准时点": None,
            "决定id": None,
        }
        rows.append(item)
        return _public_work_item(item)


def list_work_items(
    *, project: Any = None, delegate: str | None = None, status: str | None = None
) -> list[dict[str, Any]]:
    rows = list(store.rows(WORK_ITEM_MODULE))
    if project not in (None, ""):
        project_row = _resolve_project(project)
        rows = [row for row in rows if int(row.get("项目", 0)) == int(project_row["id"])]
    if delegate:
        rows = [row for row in rows if str(row.get("代理人", "")) == delegate]
    if status:
        rows = [row for row in rows if str(row.get("状态", "")) == status]
    return sorted(rows, key=lambda row: int(row.get("id", 0)))


def get_work_item(work_item_id: int) -> dict[str, Any]:
    row = _lookup(WORK_ITEM_MODULE, work_item_id)
    if row is None:
        raise SigningError("WORK_ITEM_NOT_FOUND", f"审签办件 {work_item_id} 不存在")
    return _public_work_item(row)


def find_work_item_by_receipt(receipt: str) -> dict[str, Any] | None:
    return next(
        (
            row for row in store.rows(WORK_ITEM_MODULE)
            if str(row.get("受理凭证", "")) == receipt
        ),
        None,
    )


# --------------------------------------------------------------------------
# 批准
# --------------------------------------------------------------------------
def approve_work_item(work_item_id: int, values: dict[str, Any] | None = None) -> dict[str, Any]:
    """凭受理凭证批准办件；结果同步到方案和项目启用清单。"""
    values = values or {}
    key = str(values.get("请求编号") or values.get("idempotency_key") or "").strip()
    if not key:
        raise SigningError("REQUEST_KEY_MISSING", "缺少请求编号，无法保证断线重试只查原决定")
    signer = str(values.get("签署者") or values.get("代理人") or "").strip()
    if not signer:
        raise SigningError("SIGNER_MISSING", "缺少签署者")
    receipt = str(values.get("受理凭证") or "").strip()
    if not receipt:
        raise SigningError(
            "RECEIPT_REQUIRED",
            "缺少委派审签受理凭证；普通打开的页面或口头委托不能推断审签资格",
        )

    item = _lookup(WORK_ITEM_MODULE, work_item_id)
    if item is None:
        raise SigningError("WORK_ITEM_NOT_FOUND", f"审签办件 {work_item_id} 不存在")

    # 1) 幂等优先：只按请求编号查原决定，不重新解析当前委派。
    original = _decision_by_key(key)
    if original is not None:
        if hmac.compare_digest(str(original.get("绑定指纹", "")), _fingerprint(item, signer)):
            return {
                "decision": _decision_view(original, replayed=True),
                "replayed": True,
                "work_item": _public_work_item(item),
            }
        raise SigningError(
            "REQUEST_KEY_CONFLICT",
            "该请求编号已经用于另一份决定，不能拿新委派冒充上一笔授权依据",
        )

    if not hmac.compare_digest(str(item.get("受理凭证", "")), receipt):
        raise SigningError(
            "RECEIPT_INVALID",
            "受理凭证与办件不一致；普通打开的页面或口头委托不能推断审签资格",
        )
    if str(item.get("代理人", "")) != signer:
        raise SigningError("SIGNER_MISMATCH", "签署者不是该办件的代理人")
    if item.get("状态") == "已批准":
        raise SigningError(
            "ALREADY_APPROVED",
            "该办件已经批准，新的请求编号不能重复批准",
        )
    if item.get("状态") != "待批准":
        raise SigningError("WORK_ITEM_CLOSED", f"办件状态为「{item.get('状态')}」，不能批准")

    delegation = _delegation_by_id(int(item["委派id"]))
    accepted_at = _parse_moment(item.get("受理时点"))
    window_start = _parse_moment(item.get("授权起始"))
    window_end = _parse_moment(item.get("授权结束"))
    if not (window_start.date() <= accepted_at.date() <= window_end.date()):
        raise SigningError("ACCEPT_OUT_OF_WINDOW", "受理时点不在委派授权期限内")
    if int(item.get("项目", 0)) != int(delegation.get("项目", 0)):
        raise SigningError("OUT_OF_SCOPE", "办件项目与委派项目不一致")
    if int(item.get("方案id", 0)) not in [int(v) for v in delegation.get("方案ids", [])]:
        raise SigningError("OUT_OF_SCOPE", "方案不在委派范围内")
    if str(delegation.get("代理人", "")) != signer:
        raise SigningError("OUT_OF_SCOPE", "签署者不在该委派名下")

    # 2) 授权按受理时点核验：收回生效时点早于受理时，受理时授权已经失效。
    revoke_effective = delegation.get("收回生效时点")
    if revoke_effective and accepted_at >= _parse_moment(revoke_effective):
        raise SigningError(
            "REVOKED_BEFORE_ACCEPT",
            "受理时委派已经失效（收回生效时点早于受理时点），本次批准拒绝",
        )

    protocol = _lookup("protocol", int(item["方案id"]))
    if protocol is None:
        raise SigningError("PROTOCOL_NOT_FOUND", "办件关联的实验方案已不存在")

    now = _now()
    basis_note = (
        f"受理时委派有效（授权期限 {item.get('授权起始')} 至 {item.get('授权结束')}）"
    )
    if delegation.get("状态") == "已收回":
        basis_note += "；委派在受理后收回，仍按受理时点的授权办理"

    decision = {
        "id": None,
        "请求编号": key,
        "绑定指纹": _fingerprint(item, signer),
        "办件id": int(item["id"]),
        "项目": int(item["项目"]),
        "项目名称": str(item.get("项目名称", "")),
        "方案id": int(item["方案id"]),
        "方案编号": str(item.get("方案编号", "")),
        "方案版本": str(item.get("方案版本", "")),
        "签署者": signer,
        "受理时点": str(item.get("受理时点")),
        "渠道": str(item.get("渠道", DELEGATED_CHANNEL)),
        "委派id": int(item["委派id"]),
        "授权起始": str(item.get("授权起始")),
        "授权结束": str(item.get("授权结束")),
        "委派是否受理后收回": bool(delegation.get("状态") == "已收回"),
        "结果": "已批准",
        "生效时点": _iso(now),
        "启用结果": "已启用",
        "依据说明": basis_note,
    }

    with store.edit_many(
        [WORK_ITEM_MODULE, DECISION_MODULE, ENABLEMENT_MODULE, "protocol"]
    ):
        # 并发重试优先：另一个请求可能刚提交了同一编号，直接返回原决定。
        concurrent = _decision_by_key(key)
        if concurrent is not None:
            if hmac.compare_digest(
                str(concurrent.get("绑定指纹", "")), _fingerprint(item, signer)
            ):
                return {
                    "decision": _decision_view(concurrent, replayed=True),
                    "replayed": True,
                }
            raise SigningError(
                "REQUEST_KEY_CONFLICT",
                "该请求编号已经用于另一份决定，不能拿新委派冒充上一笔授权依据",
            )
        # 事务快照内重新取办件，避免校验通过后状态已被并发修改。
        live_item = _lookup(WORK_ITEM_MODULE, int(item["id"]))
        if live_item is None:
            raise SigningError("WORK_ITEM_NOT_FOUND", "审签办件在提交时已不存在")
        if live_item.get("状态") != "待批准":
            raise SigningError("WORK_ITEM_CLOSED", "办件状态在提交时已变化，不能批准")

        decision["id"] = _next_id(store.rows(DECISION_MODULE))
        enablement = {
            "id": _next_id(store.rows(ENABLEMENT_MODULE)),
            "项目": int(item["项目"]),
            "项目名称": str(item.get("项目名称", "")),
            "方案id": int(item["方案id"]),
            "方案编号": str(item.get("方案编号", "")),
            "方案版本": str(item.get("方案版本", "")),
            "启用结果": "已启用",
            "决定id": decision["id"],
            "签署者": signer,
            "受理时点": str(item.get("受理时点")),
            "渠道": str(item.get("渠道", DELEGATED_CHANNEL)),
            "委派id": int(item["委派id"]),
            "授权起始": str(item.get("授权起始")),
            "授权结束": str(item.get("授权结束")),
            "生效时点": _iso(now),
        }
        store.rows(DECISION_MODULE).append(decision)
        store.rows(ENABLEMENT_MODULE).append(enablement)
        live_item["状态"] = "已批准"
        live_item["批准时点"] = _iso(now)
        live_item["决定id"] = decision["id"]
        protocol_row = _lookup("protocol", int(item["方案id"]))
        if protocol_row is not None:
            protocol_row["status"] = "已确认"
            protocol_row["pending"] = False
            protocol_row["abnormal"] = False
            protocol_row["批准日期"] = now.date().isoformat()

    return {
        "decision": _decision_view(decision),
        "enablement": dict(enablement),
        "work_item": _public_work_item(
            _lookup(WORK_ITEM_MODULE, int(item["id"])) or item
        ),
    }


def get_decision(key: str) -> dict[str, Any]:
    decision = _decision_by_key(key)
    if decision is None:
        raise SigningError("DECISION_NOT_FOUND", f"请求编号「{key}」没有已提交的决定")
    return _decision_view(decision)


# --------------------------------------------------------------------------
# 权限核验 / 启用清单
# --------------------------------------------------------------------------
def _qualification_basis(item: dict[str, Any]) -> dict[str, Any]:
    delegation = _lookup(DELEGATION_MODULE, int(item.get("委派id", 0)))
    enablement = next(
        (
            row for row in store.rows(ENABLEMENT_MODULE)
            if int(row.get("决定id", 0)) == int(item.get("决定id") or 0)
        ),
        None,
    )
    return {
        "渠道": item.get("渠道"),
        "受理时点": item.get("受理时点"),
        "授权期限": f"{item.get('授权起始')} 至 {item.get('授权结束')}",
        "委派id": item.get("委派id"),
        "委派状态": (delegation or {}).get("状态"),
        "委派收回生效时点": (delegation or {}).get("收回生效时点"),
        "方案id": item.get("方案id"),
        "方案编号": item.get("方案编号"),
        "方案版本": item.get("方案版本"),
        "办件状态": item.get("状态"),
        "启用结果": (enablement or {}).get("启用结果"),
    }


def qualification(values: dict[str, Any] | None = None) -> dict[str, Any]:
    """核验本次有效权限，并说明对应方案是否可启用。

    只有持受理凭证的委派审签办件才能给出资格结论；普通打开的页面或
    口头委托一律返回未获资格，不得据此推断 V3 可启用。
    """
    values = values or {}
    receipt = str(values.get("受理凭证") or "").strip()
    work_item_id = values.get("办件id") or values.get("workItemId")
    item: dict[str, Any] | None
    if receipt:
        item = find_work_item_by_receipt(receipt)
    elif work_item_id not in (None, ""):
        item = _lookup(WORK_ITEM_MODULE, int(work_item_id))
    else:
        item = None
    if not receipt and work_item_id in (None, ""):
        return {
            "qualified": False,
            "可启用": False,
            "code": "RECEIPT_REQUIRED",
            "message": "未提供委派审签受理凭证；普通打开的页面或口头委托不能推断审签资格",
            "basis": None,
        }
    if item is None:
        return {
            "qualified": False,
            "可启用": False,
            "code": "RECEIPT_INVALID",
            "message": "受理凭证无法对应任何委派审签办件",
            "basis": None,
        }
    signer = str(values.get("签署者") or values.get("代理人") or "").strip()
    if signer and signer != str(item.get("代理人", "")):
        return {
            "qualified": False,
            "可启用": False,
            "code": "SIGNER_MISMATCH",
            "message": "受理凭证不属于该签署者",
            "basis": _qualification_basis(item),
        }
    delegation = _lookup(DELEGATION_MODULE, int(item.get("委派id", 0)))
    basis = _qualification_basis(item)
    if item.get("状态") not in ("待批准", "已批准"):
        return {
            "qualified": False,
            "可启用": False,
            "code": "WORK_ITEM_CLOSED",
            "message": f"办件状态为「{item.get('状态')}」",
            "basis": basis,
        }
    revoked_at = (delegation or {}).get("收回生效时点")
    if revoked_at and _parse_moment(item.get("受理时点")) >= _parse_moment(revoked_at):
        return {
            "qualified": False,
            "可启用": False,
            "code": "REVOKED_BEFORE_ACCEPT",
            "message": "受理时点晚于收回生效时点，本次审签资格已失效，V3 不可据此启用",
            "basis": basis,
        }
    approved = item.get("状态") == "已批准"
    message = (
        "凭委派审签受理凭证核验有效，批准已完成，V3 可启用"
        if approved
        else "凭委派审签受理凭证核验有效，办件待批准，批准后方可启用 V3"
    )
    if revoked_at:
        message += "；委派在受理后收回，不追溯否定已受理的审签"
    return {
        "qualified": True,
        "可启用": approved,
        "code": "QUALIFIED",
        "message": message,
        "basis": basis,
    }


def enablement_view(project: Any, protocol_id: int | None = None) -> dict[str, Any]:
    """项目启用清单：区分历史授权事件与本次启用结果。"""
    project_row = _resolve_project(project)
    events = _enablement_events(int(project_row["id"]), protocol_id)
    grouped: dict[int, list[dict[str, Any]]] = {}
    for event in events:
        grouped.setdefault(int(event["方案id"]), []).append(event)

    current: list[dict[str, Any]] = []
    history: list[dict[str, Any]] = []
    for protocol_events in grouped.values():
        latest = protocol_events[-1]
        current.append(
            {
                "方案id": latest["方案id"],
                "方案编号": latest["方案编号"],
                "方案版本": latest["方案版本"],
                "启用结果": latest["启用结果"],
                "本次决定id": latest["决定id"],
                "签署者": latest["签署者"],
                "受理时点": latest["受理时点"],
                "渠道": latest["渠道"],
                "授权期限": f"{latest['授权起始']} 至 {latest['授权结束']}",
                "生效时点": latest["生效时点"],
            }
        )
        history.extend(protocol_events)
    return {
        "项目": int(project_row["id"]),
        "项目名称": str(project_row.get("项目名称", "")),
        "本次启用结果": current,
        "历史授权": history,
    }


def authorizations(project: Any, protocol_id: int | None = None) -> list[dict[str, Any]]:
    """按项目列出历史审批授权（每次委托审签各一条）。"""
    project_row = _resolve_project(project)
    rows = [
        row for row in store.rows(DECISION_MODULE)
        if int(row.get("项目", 0)) == int(project_row["id"])
    ]
    if protocol_id is not None:
        rows = [row for row in rows if int(row.get("方案id", 0)) == int(protocol_id)]
    return sorted(rows, key=lambda row: int(row.get("id", 0)))
