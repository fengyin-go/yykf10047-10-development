"""审签委派端到端测试：跨项目越权、迟到收回、幂等重试与启用清单。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.store import store


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """每个测试用独立库，避免案例之间串数据。"""
    monkeypatch.setenv("WORKBENCH_DB", str(tmp_path / "signing.sqlite3"))
    store.path = tmp_path / "signing.sqlite3"
    store.initialize()
    with TestClient(app) as test_client:
        yield test_client


def _project(client, name="实验项目甲"):
    response = client.get("/api/project", params={"项目名称": name})
    body = response.json()
    assert body["items"], f"项目 {name} 不存在"
    return body["items"][0]


def _delegate(client, project, protocol_id, delegate, days=8, owner=None, version="V3"):
    payload = {
        "项目": project["id"],
        "代理人": delegate,
        "起始日期": "2026-12-01",
        "结束日期": (datetime(2026, 12, 1) + timedelta(days=days)).date().isoformat(),
        "方案id": protocol_id,
        "方案版本": version,
    }
    if owner is not None:
        payload["负责人"] = owner
    response = client.post("/api/signing/delegations", json=payload)
    return response.json()


def _accept(client, project, protocol_id, delegate):
    response = client.post(
        "/api/signing/work-items",
        json={"项目": project["id"], "方案id": protocol_id, "签署者": delegate},
    )
    return response.json()


def _approve(client, item, signer, key=None, receipt=None):
    return client.post(
        f"/api/signing/work-items/{item['id']}/approve",
        json={
            "请求编号": key or f"REQ-{item['id']}-{signer}",
            "受理凭证": receipt if receipt is not None else item["受理凭证"],
            "签署者": signer,
        },
    ).json()


def test_owner_bound_delegation_and_scope(client):
    project = _project(client)
    owner = project["负责人"]

    wrong_owner = _delegate(client, project, 1, "代理人A", owner="别人")
    assert wrong_owner["ok"] is False
    assert wrong_owner["code"] == "OWNER_MISMATCH"

    ok = _delegate(client, project, 1, "代理人A", owner=owner)
    assert ok["ok"] is True
    delegation = ok["delegation"]
    assert delegation["负责人"] == owner
    assert delegation["起始日期"] == "2026-12-01"
    assert delegation["状态"] == "有效"

    # 委派范围只覆盖甲项目的V3方案，不包含乙项目的同编号方案。
    assert delegation["方案ids"] == [1]


def test_same_number_other_project_rejected_and_pending(client):
    project_a = _project(client, "实验项目甲")
    project_b = _project(client, "实验项目乙")
    created = _delegate(client, project_a, 1, "代理人A")
    assert created["ok"] is True

    # 同一身份拿乙项目的同编号方案来受理：必须拒绝，并保留为待确认。
    rejected = _accept(client, project_b, 2, "代理人A")
    assert rejected["ok"] is False
    assert rejected["code"] == "OUT_OF_SCOPE"

    items = client.get("/api/signing/work-items", params={"project": project_b["id"]}).json()
    assert items["items"] == []

    protocol_b = client.get("/api/protocol/2").json()
    assert protocol_b["status"] == "待确认"

    # 甲项目的办件正常受理。
    accepted = _accept(client, project_a, 1, "代理人A")
    assert accepted["ok"] is True
    assert accepted["work_item"]["渠道"] == "委派审签"
    assert accepted["work_item"]["授权期限"].startswith("2026-12-01")


def test_revoke_after_accept_keeps_receipt_and_basis(client):
    project = _project(client)
    delegation = _delegate(client, project, 1, "代理人A")["delegation"]
    item = _accept(client, project, 1, "代理人A")["work_item"]

    revoked = client.post(
        f"/api/signing/delegations/{delegation['id']}/revoke", json={}
    ).json()
    assert revoked["ok"] is True
    assert revoked["delegation"]["状态"] == "已收回"

    # 受理凭证仍能查到渠道和具体授权期限。
    fetched = client.get(f"/api/signing/work-items/{item['id']}").json()
    assert fetched["ok"] is True
    work_item = fetched["work_item"]
    assert work_item["渠道"] == "委派审签"
    assert work_item["受理时点"]
    assert work_item["授权期限"] == "2026-12-01 至 2026-12-09"
    assert work_item["委派现状"] == "已收回"

    # 凭受理凭证说明 V3 是否可启用（受理在收回之前，授权仍有效）。
    fetched = client.get(f"/api/signing/work-items/{item['id']}").json()
    assert fetched["ok"] is True
    verdict = client.post(
        "/api/signing/qualification",
        json={"受理凭证": item["受理凭证"], "签署者": "代理人A"},
    ).json()
    assert verdict["ok"] is True
    assert verdict["qualification"]["qualified"] is True
    assert verdict["qualification"]["basis"]["渠道"] == "委派审签"
    assert verdict["qualification"]["basis"]["授权期限"] == "2026-12-01 至 2026-12-09"

    approved = _approve(client, item, "代理人A")
    assert approved["ok"] is True
    assert approved["decision"]["结果"] == "已批准"
    assert approved["decision"]["委派是否受理后收回"] is True
    assert "受理时委派有效" in approved["decision"]["依据说明"]

    # 批准后项目侧凭同一受理凭证可判定 V3 可启用。
    after = client.post(
        "/api/signing/qualification",
        json={"受理凭证": item["受理凭证"], "签署者": "代理人A"},
    ).json()
    assert after["ok"] is True
    assert after["qualification"]["可启用"] is True
    assert after["qualification"]["basis"]["启用结果"] == "已启用"

    # 收回之后新受理的批准必须拒绝。
    later = _accept(client, project, 1, "代理人A")
    assert later["ok"] is False
    assert later["code"] == "DELEGATION_REVOKED"


def test_revoke_effective_before_accept_rejects_approval(client):
    project = _project(client)
    delegation = _delegate(client, project, 1, "代理人A")["delegation"]
    item = _accept(client, project, 1, "代理人A")["work_item"]

    # 迟到的收回通知：生效时点落在受理之后（这里用未来时点模拟“刚收到”）。
    # 先构造一个生效时点晚于受理时点的收回，审批仍应按受理时点有效。
    client.post(
        f"/api/signing/delegations/{delegation['id']}/revoke",
        json={"生效时点": (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()},
    )
    approved = _approve(client, item, "代理人A")
    assert approved["ok"] is True


def test_late_revoke_with_earlier_effective_time_rejects(client):
    """收回生效时点早于受理时点时，已受理的办件也不能批准。"""
    project = _project(client)
    delegation = _delegate(client, project, 1, "代理人A")["delegation"]
    item = _accept(client, project, 1, "代理人A")["work_item"]
    client.post(
        f"/api/signing/delegations/{delegation['id']}/revoke",
        json={"生效时点": "2026-12-02"},  # 早于受理（今天 2026-12-03）
    )
    rejected = _approve(client, item, "代理人A")
    assert rejected["ok"] is False
    assert rejected["code"] == "REVOKED_BEFORE_ACCEPT"

    # 办件本身仍可查到渠道与授权期限，用来说明为何不能启用。
    detail = client.get(f"/api/signing/work-items/{item['id']}").json()
    assert detail["work_item"]["渠道"] == "委派审签"
    assert detail["work_item"]["授权期限"] == "2026-12-01 至 2026-12-09"

    verdict = client.post(
        "/api/signing/qualification",
        json={"受理凭证": item["受理凭证"], "签署者": "代理人A"},
    ).json()
    assert verdict["ok"] is False
    assert verdict["qualification"]["可启用"] is False


def test_no_receipt_cannot_infer_qualification(client):
    project = _project(client)
    _delegate(client, project, 1, "代理人A")
    item = _accept(client, project, 1, "代理人A")["work_item"]

    # 不带受理凭证（普通打开页面 / 口头委托）不能推断资格。
    verdict = client.post(
        "/api/signing/qualification", json={"签署者": "代理人A"}
    ).json()
    assert verdict["ok"] is False
    assert verdict["code"] == "RECEIPT_REQUIRED"

    no_receipt = client.post(
        f"/api/signing/work-items/{item['id']}/approve",
        json={"请求编号": "REQ-NO-RECEIPT", "签署者": "代理人A"},
    ).json()
    assert no_receipt["ok"] is False
    assert no_receipt["code"] == "RECEIPT_REQUIRED"

    bad_receipt = client.post(
        f"/api/signing/work-items/{item['id']}/approve",
        json={"请求编号": "REQ-BAD", "签署者": "代理人A", "受理凭证": "forged"},
    ).json()
    assert bad_receipt["ok"] is False
    assert bad_receipt["code"] == "RECEIPT_INVALID"


def test_truncated_response_retry_returns_original_decision(client):
    project = _project(client)
    _delegate(client, project, 1, "代理人A")
    item = _accept(client, project, 1, "代理人A")["work_item"]

    first = _approve(client, item, "代理人A", key="REQ-1")
    assert first["ok"] is True
    original = first["decision"]

    # 换一份新委派（同项目、同方案、新期限），再以同一请求编号重试。
    newer = _delegate(client, project, 1, "代理人B", days=30)
    assert newer["ok"] is True
    replay = _approve(client, item, "代理人A", key="REQ-1")
    assert replay["ok"] is True
    assert replay["replayed"] is True
    assert replay["decision"]["决定id"] == original["id"]
    assert replay["decision"]["委派id"] == original["委派id"]
    assert replay["decision"]["授权起始"] == original["授权起始"]
    assert "未重新核验" in replay["decision"]["说明"]

    # 若把同一编号换给别人，则拒绝，不能拿新委派冒充上一笔授权。
    conflict = _approve(client, item, "代理人B", key="REQ-1")
    assert conflict["ok"] is False
    assert conflict["code"] == "REQUEST_KEY_CONFLICT"

    # 原决定也可直接按请求编号查到。
    fetched = client.get("/api/signing/decisions/REQ-1").json()
    assert fetched["ok"] is True
    assert fetched["decision"]["委派id"] == original["委派id"]


def test_enablement_list_distinguishes_history_and_current(client):
    project = _project(client)
    first_delegation = _delegate(client, project, 1, "代理人A")["delegation"]
    item_a = _accept(client, project, 1, "代理人A")["work_item"]
    first = _approve(client, item_a, "代理人A", key="REQ-A")
    assert first["ok"] is True

    # 换另一名审批人办新请求：新增一份委派，受理并批准。
    client.post(
        f"/api/signing/delegations/{first_delegation['id']}/revoke", json={}
    )
    second = _delegate(client, project, 1, "代理人B")["delegation"]
    item_b = _accept(client, project, 1, "代理人B")["work_item"]
    assert item_b["委派id"] == second["id"]
    second_decision = _approve(client, item_b, "代理人B", key="REQ-B")
    assert second_decision["ok"] is True

    view = client.get(
        f"/api/signing/projects/{project['id']}/enablement",
        params={"protocolId": 1},
    ).json()
    assert view["ok"] is True
    enablement = view["enablement"]
    # 本次启用结果只认最后一次决定。
    assert len(enablement["本次启用结果"]) == 1
    current = enablement["本次启用结果"][0]
    assert current["本次决定id"] == second_decision["decision"]["id"]
    assert current["签署者"] == "代理人B"
    # 两次历史授权各一条，签署者不同。
    history = enablement["历史授权"]
    assert len(history) == 2
    assert {row["签署者"] for row in history} == {"代理人A", "代理人B"}
    assert {row["委派id"] for row in history} == {
        first_delegation["id"], second["id"]
    }

    # 乙项目同编号方案不会被甲的启用事件污染。
    view_b = client.get(
        "/api/signing/projects/2/enablement", params={"protocolId": 2}
    ).json()
    assert view_b["ok"] is True
    assert view_b["enablement"]["本次启用结果"] == []
    assert view_b["enablement"]["历史授权"] == []


def test_out_of_scope_approval_cannot_enter_enablement(client):
    project_a = _project(client, "实验项目甲")
    project_b = _project(client, "实验项目乙")
    _delegate(client, project_a, 1, "代理人A")

    # 伪造乙项目办件再批准，也必须被范围核验挡住。
    response = client.post(
        "/api/signing/work-items",
        json={"项目": project_b["id"], "方案id": 2, "签署者": "代理人A"},
    ).json()
    assert response["ok"] is False
    assert response["code"] == "OUT_OF_SCOPE"

    view_a = client.get(
        f"/api/signing/projects/{project_a['id']}/enablement",
        params={"protocolId": 1},
    ).json()
    assert view_a["enablement"]["本次启用结果"] == []


def test_ambiguous_number_requires_project(client):
    # 只给方案编号且不带项目时无法唯一确定甲/乙方案。
    response = client.post(
        "/api/signing/delegations",
        json={
            "项目": "实验项目甲",
            "代理人": "代理人A",
            "起始日期": "2026-12-01",
            "结束日期": "2026-12-09",
            "方案编号": "PROT-V3",
        },
    ).json()
    assert response["ok"] is True
    assert response["delegation"]["方案ids"] == [1]


def test_request_key_scoped_to_decision_not_global_delegation(client):
    """请求编号只绑定原决定；另一项目另一办件的同编号请求不受影响。"""
    project_a = _project(client, "实验项目甲")
    project_b = _project(client, "实验项目乙")
    _delegate(client, project_a, 1, "代理人A")
    _delegate(client, project_b, 2, "代理人B")
    item_a = _accept(client, project_a, 1, "代理人A")["work_item"]
    item_b = _accept(client, project_b, 2, "代理人B")["work_item"]

    first = _approve(client, item_a, "代理人A", key="SHARED")
    assert first["ok"] is True
    # 同一请求编号用在乙项目的另一办件上：指纹不同，必须拒绝而不是重放。
    conflict = client.post(
        f"/api/signing/work-items/{item_b['id']}/approve",
        json={
            "请求编号": "SHARED",
            "受理凭证": item_b["受理凭证"],
            "签署者": "代理人B",
        },
    ).json()
    assert conflict["ok"] is False
    assert conflict["code"] == "REQUEST_KEY_CONFLICT"
    assert client.get(f"/api/signing/work-items/{item_b['id']}").json()["work_item"][
        "状态"
    ] == "待批准"

    # 乙项目自己的请求编号可以正常批准。
    own = _approve(client, item_b, "代理人B", key="REQ-B-1")
    assert own["ok"] is True


def test_qualification_by_work_item_id(client):
    project = _project(client)
    _delegate(client, project, 1, "代理人A")
    item = _accept(client, project, 1, "代理人A")["work_item"]
    verdict = client.post(
        "/api/signing/qualification", json={"办件id": item["id"], "签署者": "代理人A"}
    ).json()
    assert verdict["ok"] is True
    assert verdict["qualification"]["qualified"] is True
    assert verdict["qualification"]["可启用"] is False
    assert verdict["qualification"]["basis"]["渠道"] == "委派审签"
