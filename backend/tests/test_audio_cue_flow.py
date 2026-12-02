"""联排导入与音控签到的业务规则测试。

场景词汇：
- 台口 STAGE-01，午场/晚场两个场次，节目 A03，排练码 R-A03
- J01：午场已通过彩排审核、已被试播员领用的音轨（导入批次 B01）
- J02：同场（午场）已审核替代音轨（导入批次 B02）
"""
from __future__ import annotations

MATINEE = {"台口": "STAGE-01", "场次": "午场", "节目编号": "A03", "排练码": "R-A03"}
EVENING = {"台口": "STAGE-01", "场次": "晚场", "节目编号": "A03", "排练码": "R-A03"}


def import_cue(client, payload):
    return client.post("/api/audio_cue/import", json={"values": payload})


def list_cues(client, **filters):
    resp = client.get("/api/audio_cue", params={"size": 200, **filters})
    assert resp.status_code == 200
    return resp.json()["items"]


def cue_by_track(client, track_no, session):
    rows = [r for r in list_cues(client) if r["音轨编号"] == track_no and r["场次"] == session]
    assert len(rows) == 1
    return rows[0]


# ---------------------------------------------------------------------------
# 1. 不完整输入：指出缺哪项确认条件，不创建正式音轨凭证；同一行补齐后恢复且不重复
# ---------------------------------------------------------------------------
def test_incomplete_import_reports_missing_conditions_and_keeps_single_draft(client):
    # 晚场行缺「场次」之外还缺审核结论时，必须逐项点名
    resp = import_cue(client, {"台口": "STAGE-01", "节目编号": "A03", "排练码": "R-A03",
                               "音轨编号": "J09", "导入批次": "B09"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    for field in ("场次", "审核结论"):
        assert field in body["message"]

    # 不完整行只能落到草稿，不能成为可签领的正式凭证
    drafts = [r for r in list_cues(client) if r["音轨编号"] == "J09"]
    assert len(drafts) == 1
    assert drafts[0]["status"] == "草稿"
    assert drafts[0]["pending"] is True

    # 同一行（同台口/场次/节目/排练码/音轨）补齐后恢复原草稿，不能产生两条凭证
    resp = import_cue(client, {**MATINEE, "音轨编号": "J09", "导入批次": "B09",
                               "审核结论": "通过彩排审核"})
    assert resp.json()["ok"] is True
    rows = [r for r in list_cues(client) if r["音轨编号"] == "J09"]
    assert len(rows) == 1
    assert rows[0]["status"] == "已审核"
    assert rows[0]["id"] == drafts[0]["id"]


def test_completing_evening_row_creates_one_cue_not_two(client):
    # 晚场先缺场次，再补齐
    resp = import_cue(client, {"台口": "STAGE-01", "节目编号": "A03", "排练码": "R-A03",
                               "音轨编号": "J03", "导入批次": "B03", "审核结论": "通过彩排审核"})
    assert resp.json()["ok"] is False
    assert "场次" in resp.json()["message"]
    resp = import_cue(client, {**EVENING, "音轨编号": "J03", "导入批次": "B03",
                               "审核结论": "通过彩排审核"})
    assert resp.json()["ok"] is True
    rows = [r for r in list_cues(client) if r["音轨编号"] == "J03" and r["场次"] == "晚场"]
    assert len(rows) == 1
    assert rows[0]["status"] == "已审核"


# ---------------------------------------------------------------------------
# 2. 同场替代音轨：替换后保留实际已用过的音轨与当时的导入批次，不回写已完成试播
# ---------------------------------------------------------------------------
def test_replacement_keeps_used_track_and_batch_immutable(client):
    j01 = cue_by_track(client, "J01", "午场")
    assert j01["status"] == "已签领"
    assert j01["导入批次"] == "B01"

    # 试播员先用原领用 J01 继续：编排节目核验排练码凭证（原领用幂等确认），
    # 再由音控签到确认实际听到 J01。
    program = next(r for r in client.get("/api/entertainment", params={"size": 200}).json()["items"]
                   if r["节目编号"] == "A03" and r["场次"] == "午场")
    assert client.post(f"/api/entertainment/{program['id']}/actions",
                       json={"action": "编排节目", "values": {"排练码": "R-A03"}}).json()["ok"] is True
    resp = client.post(f"/api/entertainment/{program['id']}/actions",
                       json={"action": "音控签到", "actual_track": "J01"})
    assert resp.json()["ok"] is True

    # 导入员在编排到音控签到之间补报同场替代音轨 J02
    resp = import_cue(client, {**MATINEE, "音轨编号": "J02", "导入批次": "B02",
                               "审核结论": "通过彩排审核"})
    assert resp.json()["ok"] is True
    j02 = cue_by_track(client, "J02", "午场")
    assert j02["status"] == "已审核"

    # J01 实际已用过：保留音轨号、当时的导入批次与试播事实，状态不得被回写
    j01_after = cue_by_track(client, "J01", "午场")
    assert j01_after["导入批次"] == "B01"
    assert j01_after["音轨编号"] == "J01"
    assert j01_after["status"] == "已试播"
    assert j01_after["实际试播音轨"] == "J01"
    assert j01_after["试播批次"] == "B01"

    # 再次尝试导入 J01 不能改写已完成的试播记录
    resp = import_cue(client, {**MATINEE, "音轨编号": "J01", "导入批次": "B99",
                               "审核结论": "通过彩排审核"})
    assert resp.json()["ok"] is False
    j01_again = cue_by_track(client, "J01", "午场")
    assert j01_again["导入批次"] == "B01"
    assert j01_again["status"] == "已试播"


def test_replacement_preserves_claimed_track_and_retires_unclaimed_one(client):
    # 已签领的原领用 J01：补报同场替代轨 J02 后仍保留，试播员用原领用继续试播。
    resp = import_cue(client, {**MATINEE, "音轨编号": "J02", "导入批次": "B02",
                               "审核结论": "通过彩排审核"})
    assert resp.json()["ok"] is True
    j01 = cue_by_track(client, "J01", "午场")
    j02 = cue_by_track(client, "J02", "午场")
    assert j01["status"] == "已签领"
    assert j02["status"] == "已审核"

    # 另起一个未领用的已审核凭证：被同场新替代轨顶替时停用，且始终只有一条可签领凭证。
    import_cue(client, {**MATINEE, "音轨编号": "J05", "导入批次": "B05",
                        "审核结论": "通过彩排审核"})
    assert cue_by_track(client, "J02", "午场")["status"] == "已停用"
    assert cue_by_track(client, "J05", "午场")["status"] == "已审核"
    import_cue(client, {**MATINEE, "音轨编号": "J06", "导入批次": "B06",
                        "审核结论": "通过彩排审核"})
    assert cue_by_track(client, "J05", "午场")["status"] == "已停用"
    assert cue_by_track(client, "J06", "午场")["status"] == "已审核"
    # 已签领的 J01 始终不受替代导入影响
    assert cue_by_track(client, "J01", "午场")["status"] == "已签领"


# ---------------------------------------------------------------------------
# 3. 两个场次的音轨不能混用：另一场同名同码不能冒用即将确认的节目
# ---------------------------------------------------------------------------
def test_cross_session_same_code_cannot_claim(client):
    # 晚场凭证仍缺（没有晚场正式凭证），午场 J01 不能拿去给晚场节目签领
    evening_program = next(
        r for r in client.get("/api/entertainment", params={"size": 200}).json()["items"]
        if r["节目编号"] == "A03" and r["场次"] == "晚场")
    resp = client.post(f"/api/entertainment/{evening_program['id']}/actions",
                       json={"action": "编排节目"})
    assert resp.json()["ok"] is False
    assert "晚场" in resp.json()["message"]

    # 直接对午场凭证发起晚场签领同样被拒绝（四元组必须一致）
    j01 = cue_by_track(client, "J01", "午场")
    resp = client.post(f"/api/audio_cue/{j01['id']}/actions",
                       json={"action": "签领凭证", "values": {**EVENING}})
    assert resp.json()["ok"] is False
    assert cue_by_track(client, "J01", "午场")["status"] == "已签领"


def test_evening_cue_isolated_after_completion(client):
    import_cue(client, {**EVENING, "音轨编号": "J03", "导入批次": "B03",
                        "审核结论": "通过彩排审核"})
    evening_j03 = cue_by_track(client, "J03", "晚场")
    matinee_j03 = [r for r in list_cues(client) if r["音轨编号"] == "J03" and r["场次"] == "午场"]
    assert matinee_j03 == []
    # 同码不同场各有独立凭证，互不替代
    assert evening_j03["status"] == "已审核"
    assert cue_by_track(client, "J01", "午场")["status"] == "已签领"


# ---------------------------------------------------------------------------
# 4. 演出节目点「编排节目」先核验排练码对应凭证，再由「音控签到」确认真正试播的音轨
# ---------------------------------------------------------------------------
def test_scheduling_requires_matching_rehearsal_code_credential(client):
    # 排练码不存在对应凭证：编排被拦截
    program = next(r for r in client.get("/api/entertainment", params={"size": 200}).json()["items"]
                   if r["节目编号"] == "A03" and r["场次"] == "午场")
    resp = client.post(f"/api/entertainment/{program['id']}/actions",
                       json={"action": "编排节目", "values": {"排练码": "R-WRONG"}})
    assert resp.json()["ok"] is False
    assert "排练码" in resp.json()["message"]

    # 凭证处于草稿（未审核）时也不能作为可签领入口
    import_cue(client, {"台口": "STAGE-01", "场次": "午场", "节目编号": "A03", "排练码": "R-DRAFT",
                        "音轨编号": "J08", "导入批次": "B08"})
    resp = client.post(f"/api/entertainment/{program['id']}/actions",
                       json={"action": "编排节目", "values": {"排练码": "R-DRAFT"}})
    assert resp.json()["ok"] is False

    # 正确排练码、同台口同场次：编排通过，凭证被该节目签领
    resp = client.post(f"/api/entertainment/{program['id']}/actions",
                       json={"action": "编排节目", "values": {"排练码": "R-A03"}})
    assert resp.json()["ok"] is True
    assert resp.json()["entry"]["status"] == "已编排"
    j01 = cue_by_track(client, "J01", "午场")
    assert j01["签领节目"] == program["id"]


def test_checkin_confirms_actual_heard_track(client):
    program = next(r for r in client.get("/api/entertainment", params={"size": 200}).json()["items"]
                   if r["节目编号"] == "A03" and r["场次"] == "午场")
    # 未编排先签到：拒绝
    resp = client.post(f"/api/entertainment/{program['id']}/actions",
                       json={"action": "音控签到", "actual_track": "J01"})
    assert resp.json()["ok"] is False

    client.post(f"/api/entertainment/{program['id']}/actions",
                json={"action": "编排节目", "values": {"排练码": "R-A03"}})

    # 实际听到的轨号与当前凭证不一致：拒绝签到，不得记录错误试播
    resp = client.post(f"/api/entertainment/{program['id']}/actions",
                       json={"action": "音控签到", "actual_track": "J02"})
    assert resp.json()["ok"] is False
    assert "J02" in resp.json()["message"]

    # 核对实际听到 J01：签到成功，节目与凭证都落下试播事实
    resp = client.post(f"/api/entertainment/{program['id']}/actions",
                       json={"action": "音控签到", "actual_track": "J01"})
    assert resp.json()["ok"] is True
    entry = resp.json()["entry"]
    assert entry["status"] == "已试播"
    assert entry["实际试播音轨"] == "J01"
    j01 = cue_by_track(client, "J01", "午场")
    assert j01["status"] == "已试播"
    assert j01["实际试播音轨"] == "J01"


def test_checkin_is_terminal_and_immutable(client):
    program = next(r for r in client.get("/api/entertainment", params={"size": 200}).json()["items"]
                   if r["节目编号"] == "A03" and r["场次"] == "午场")
    client.post(f"/api/entertainment/{program['id']}/actions",
                json={"action": "编排节目", "values": {"排练码": "R-A03"}})
    client.post(f"/api/entertainment/{program['id']}/actions",
                json={"action": "音控签到", "actual_track": "J01"})
    # 已完成试播后任何动作都不能回写
    resp = client.post(f"/api/entertainment/{program['id']}/actions",
                       json={"action": "音控签到", "actual_track": "J02"})
    assert resp.json()["ok"] is False
    again = client.post(f"/api/entertainment/{program['id']}/actions",
                        json={"action": "编排节目", "values": {"排练码": "R-A03"}})
    assert again.json()["ok"] is False
    entry = client.get(f"/api/entertainment/{program['id']}").json()
    assert entry["实际试播音轨"] == "J01"


# ---------------------------------------------------------------------------
# 5. 完整叙事：午场用原领用继续试播 → 补 J02 → 补晚场 → 两场凭证各自核对
# ---------------------------------------------------------------------------
def test_full_matinee_evening_narrative(client):
    programs = client.get("/api/entertainment", params={"size": 200}).json()["items"]
    matinee = next(r for r in programs if r["节目编号"] == "A03" and r["场次"] == "午场")
    evening = next(r for r in programs if r["节目编号"] == "A03" and r["场次"] == "晚场")

    # 晚场仍缺凭证：晚场节目无法编排
    assert client.post(f"/api/entertainment/{evening['id']}/actions",
                       json={"action": "编排节目", "values": {"排练码": "R-A03"}}).json()["ok"] is False

    # 午场用原领用 J01 继续试播：先核验排练码凭证，再按实际听到的 J01 签到
    assert client.post(f"/api/entertainment/{matinee['id']}/actions",
                       json={"action": "编排节目", "values": {"排练码": "R-A03"}}).json()["ok"] is True
    assert client.post(f"/api/entertainment/{matinee['id']}/actions",
                       json={"action": "音控签到", "actual_track": "J01"}).json()["ok"] is True

    # 导入员补报同场已审核替代音轨 J02：不影响已经完成的 J01 试播
    assert import_cue(client, {**MATINEE, "音轨编号": "J02", "导入批次": "B02",
                               "审核结论": "通过彩排审核"}).json()["ok"] is True
    j01 = cue_by_track(client, "J01", "午场")
    assert j01["status"] == "已试播" and j01["导入批次"] == "B01"
    assert cue_by_track(client, "J02", "午场")["status"] == "已审核"

    # 补齐晚场凭证后，晚场节目才能编排；两场凭证互不混用
    assert import_cue(client, {**EVENING, "音轨编号": "J03", "导入批次": "B03",
                               "审核结论": "通过彩排审核"}).json()["ok"] is True
    assert client.post(f"/api/entertainment/{evening['id']}/actions",
                       json={"action": "编排节目", "values": {"排练码": "R-A03"}}).json()["ok"] is True
    evening_cue = cue_by_track(client, "J03", "晚场")
    assert evening_cue["签领节目"] == evening["id"]
    assert client.post(f"/api/entertainment/{evening['id']}/actions",
                       json={"action": "音控签到", "actual_track": "J03"}).json()["ok"] is True

    # 两场凭证终态核对：同节目同排练码，各自绑定各自场次与音轨
    final = { (r["场次"], r["音轨编号"]): r for r in list_cues(client) }
    assert final[("午场", "J01")]["status"] == "已试播"
    assert final[("午场", "J01")]["试播批次"] == "B01"
    assert final[("午场", "J02")]["status"] == "已审核"
    assert final[("晚场", "J03")]["status"] == "已试播"
    # 同场同轨始终只有一条凭证
    for key in final:
        assert len([r for r in list_cues(client)
                    if (r["场次"], r["音轨编号"]) == key]) == 1


def test_unknown_action_rejected(client):
    program = client.get("/api/entertainment", params={"size": 200}).json()["items"][0]
    resp = client.post(f"/api/entertainment/{program['id']}/actions",
                       json={"action": "不存在的动作"})
    assert resp.json()["ok"] is False
