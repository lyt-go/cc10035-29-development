"""更正处置测试：读数绑定、回单幂等、冲突复核与窗口重算。"""
from __future__ import annotations

import pytest

from app.services.correction import CorrectionService


@pytest.fixture
def service():
    return CorrectionService()


def _window(service: CorrectionService, window_id: str) -> dict:
    for window in service.list_windows():
        if window["window_id"] == window_id:
            return window
    raise AssertionError(f"窗口 {window_id} 不存在")


def test_readings_are_bound_to_device_point_and_sampling_identity(service):
    readings = service.list_readings(point_id="T7", minute="2026-11-27T10:00")
    assert len(readings) == 2
    assert {r["sampling_identity"] for r in readings} == {
        "SMP-T7-20261127T1000-01", "SMP-T7-20261127T1000-02",
    }
    for reading in readings:
        assert reading["device_id"] == "DEV-T7"
        assert reading["point_id"] == "T7"
        assert reading["sampling_identity"].startswith("SMP-T7-")
        assert reading["sample_position"].startswith("POS-T7-")


def test_minute_with_two_readings_requires_exact_reference(service):
    result = service.create_batch(
        title="歧义分钟",
        items=[{"point_id": "T7", "minute": "2026-11-27T10:00", "alternate_value": 23}],
    )
    assert result["ok"] is True
    item = result["items"][0]
    assert item["ok"] is False
    assert item["code"] == "ambiguous_reading"


def test_device_point_identity_binding_mismatch(service):
    result = service.create_batch(
        title="绑定校验",
        items=[{
            "reading_id": "RD-T7-0002",
            "device_id": "DEV-P3",
            "alternate_value": 23,
        }],
    )
    assert result["items"][0]["code"] == "binding_mismatch"


def test_t7_correction_recomputes_window_12_to_14(service):
    before = _window(service, "W-T7-20261127T1000-5m")["result"]
    assert before == 12

    result = service.create_batch(
        title="T7 单独更正",
        items=[{
            "reading_id": "RD-T7-0002",
            "sampling_identity": "SMP-T7-20261127T1000-02",
            "alternate_value": 23,
        }],
    )
    batch_id = result["batch_id"]
    submitted = service.submit_correction(batch_id, items=[{"item_id": result["items"][0]["item"]["item_id"]}])
    assert submitted["ok"] is True
    row = submitted["results"][0]
    assert row["status"] == "已生效"
    assert row["window_result_before"] == 12
    assert row["window_result_after"] == 14

    window = _window(service, "W-T7-20261127T1000-5m")
    assert window["result"] == 14
    values = {v["value"] for v in window["values"] if v["accepted"]}
    assert values == {5, 23}


def test_resubmit_after_reload_does_not_apply_delta_twice(service):
    detail = service.batch_detail("CORR-0001")
    t7_item = next(i for i in detail["items"] if i["reading_id"] == "RD-T7-0002")
    service.submit_correction(
        "CORR-0001",
        items=[
            {"item_id": t7_item["item_id"], "alternate_value": 23},
            {"item_id": "ITM-0002", "alternate_value": 34},
        ],
    )
    assert _window(service, "W-T7-20261127T1000-5m")["result"] == 14
    receipt_id = service.batch_detail("CORR-0001")["receipt_id"]
    assert receipt_id

    # 新会话/重新进入：再次提交整批，成功行留在同一回单且不重复累加
    again = service.submit_correction("CORR-0001")
    t7 = next(r for r in again["results"] if r["reading_id"] == "RD-T7-0002")
    assert t7["code"] == "already_applied"
    assert t7["idempotent"] is True
    assert t7["window_result"] == 14
    assert _window(service, "W-T7-20261127T1000-5m")["result"] == 14
    assert _window(service, "W-T7-20261127T1000-5m")["revision"] == 2  # 初始 + 一次更正

    receipt = again["receipt"]
    assert receipt["receipt_id"] == receipt_id
    successful = [r for r in receipt["items"] if r["status"] == "已生效"]
    assert [r["reading_id"] for r in successful] == ["RD-T7-0002"]
    assert successful[0]["result_value"] == 23


def test_adjacent_window_not_recomputed(service):
    adjacent_before = _window(service, "W-T7-20261127T1005-5m")
    revision = adjacent_before["revision"]
    history_len = len(adjacent_before["recompute_history"])

    service.submit_correction(
        "CORR-0001",
        items=[{"item_id": "ITM-0001", "alternate_value": 23}],
    )
    adjacent_after = _window(service, "W-T7-20261127T1005-5m")
    assert adjacent_after["result"] == adjacent_before["result"] == 8
    assert adjacent_after["revision"] == revision
    assert len(adjacent_after["recompute_history"]) == history_len


def test_confirmed_rows_drive_recompute_only(service):
    # 只提交 T7 行，P3 行不确认
    result = service.submit_correction(
        "CORR-0001",
        items=[
            {"item_id": "ITM-0001", "alternate_value": 23},
            {"item_id": "ITM-0002", "confirmed": False},
        ],
    )
    skipped = next(r for r in result["results"] if r["item_id"] == "ITM-0002")
    assert skipped["skipped"] is True
    assert skipped["code"] == "not_confirmed"
    assert _window(service, "W-T7-20261127T1000-5m")["result"] == 14
    assert _window(service, "W-P3-20261127T1000-5m")["result"] == 46


def test_p3_conflict_returns_accepted_value_and_new_reading(service):
    result = service.submit_correction(
        "CORR-0001",
        items=[{"item_id": "ITM-0002", "alternate_value": 34}],
    )
    row = result["results"][0]
    assert row["ok"] is False
    assert row["status"] == "需复核"
    assert row["code"] == "conflict"
    assert row["accepted_value"] == 46
    assert row["accepted_reading_id"] == "RD-P3-0002"
    assert row["new_reading"]["reading_id"] == "RD-P3-0002"
    assert row["new_reading"]["value"] == 46
    # 被覆盖的原值没有消失
    trace = service.trace_value(point_id="P3", value=30)
    assert trace["found"] is True
    assert trace["accepted_value"] == 46
    actions = [e["action"] for e in trace["events"] if e.get("action")]
    assert "被新上报覆盖" in actions


def test_trace_p3_46_shows_where_it_went(service):
    trace = service.trace_value(point_id="P3", value=46)
    assert trace["found"] is True
    assert trace["accepted_value"] == 46
    assert trace["accepted_reading_id"] == "RD-P3-0002"
    assert any(event["type"] == "reading_state" for event in trace["events"])
    assert trace["where_used"][0]["window_id"] == "W-P3-20261127T1000-5m"
    assert 46 in trace["where_used"][0]["reading_values"]


def test_failed_row_can_be_corrected_separately(service):
    # 先整批提交：T7 成功，P3 冲突
    first = service.submit_correction("CORR-0001")
    assert first["receipt"]["summary"] == {"successful": 1, "pending": 1, "total": 2}

    # P3 的新上报 46 已经是实际接受值；未改成的行必须能明确改绑后单独补正
    second = service.submit_correction(
        "CORR-0001",
        items=[{
            "item_id": "ITM-0002",
            "reading_id": "RD-P3-0002",
            "alternate_value": 47,
        }],
    )
    row = second["results"][0]
    assert row["status"] == "已生效"
    assert row["result_value"] == 47
    assert _window(service, "W-P3-20261127T1000-5m")["result"] == 47
    # T7 成功行仍在同一回单，值不变
    receipt = second["receipt"]
    t7 = next(r for r in receipt["items"] if r["reading_id"] == "RD-T7-0002")
    assert t7["status"] == "已生效"
    assert t7["result_value"] == 23
    assert _window(service, "W-T7-20261127T1000-5m")["result"] == 14


def test_review_keeps_value_traceable(service):
    # 待复核的新读数只有明确复核后才能替换已使用的原值
    service.submit_correction("CORR-0001", items=[{"item_id": "ITM-0001", "alternate_value": 23}])
    report = service.record_reading(
        device_id="DEV-T7",
        point_id="T7",
        sampling_identity="SMP-T7-20261127T1000-03",
        sample_position="POS-T7-20261127T1000-02",
        sampled_at="2026-11-27T10:00:55+08:00",
        value=31,
    )
    assert report["review_required"] is True
    review = service.review_reading("RD-T7-0002", "keep_current")
    assert review["ok"] is False  # RD-T7-0002 不是待复核读数

    kept = service.review_reading("SMP-T7-20261127T1000-03", "keep_current")
    assert kept["ok"] is False  # 读数编号必须精确
    review_id = report["review_reading"]["reading_id"]
    decided = service.review_reading(review_id, "keep_current")
    assert decided["ok"] is True
    assert decided["accepted_value"] == 23
    assert _window(service, "W-T7-20261127T1000-5m")["result"] == 14

    trace = service.trace_value(point_id="T7", value=31)
    assert trace["found"] is True
    assert any(e.get("action") == "复核退回" for e in trace["events"])


def test_new_report_conflicting_with_used_correction_is_kept_for_review(service):
    service.submit_correction("CORR-0001", items=[{"item_id": "ITM-0001", "alternate_value": 23}])
    report = service.record_reading(
        device_id="DEV-T7",
        point_id="T7",
        sampling_identity="SMP-T7-20261127T1000-03",
        sample_position="POS-T7-20261127T1000-02",
        sampled_at="2026-11-27T10:00:55+08:00",
        value=31,
    )
    assert report["ok"] is True
    assert report["review_required"] is True
    assert report["review_reading"]["value"] == 31
    assert report["review_reading"]["status"] == "待复核"
    assert report["accepted_value"] == 23
    # 已使用的更正读数没有被无痕替换
    assert _window(service, "W-T7-20261127T1000-5m")["result"] == 14

    # 再次提交更正行：给出实际接受值 + 需复核的新读数
    again = service.submit_correction(
        "CORR-0001", items=[{"item_id": "ITM-0001", "alternate_value": 23}],
    )
    assert again["results"][0]["code"] == "already_applied"

    other = service.create_batch(
        title="冲突校验",
        items=[{"reading_id": "RD-T7-0002", "alternate_value": 25}],
    )
    conflict = service.submit_correction(
        other["batch_id"], items=[{"item_id": other["items"][0]["item"]["item_id"]}],
    )
    row = conflict["results"][0]
    assert row["code"] == "conflict"
    assert row["accepted_value"] == 23
    assert row["accepted_reading_id"] == "RD-T7-0002"
    assert row["new_reading"]["reading_id"] == report["review_reading"]["reading_id"]
    assert row["message"]


def test_new_report_supersedes_uncorrected_reading_without_losing_it(service):
    # 未更正的读数被同位置新上报覆盖：新值生效，旧值仍可追踪
    report = service.record_reading(
        device_id="DEV-P3",
        point_id="P3",
        sampling_identity="SMP-P3-20261127T1000-04",
        sample_position="POS-P3-20261127T1000-01",
        sampled_at="2026-11-27T10:00:50+08:00",
        value=52,
    )
    assert report["review_required"] is False
    assert report["accepted_value"] == 52
    assert _window(service, "W-P3-20261127T1000-5m")["result"] == 52

    trace = service.trace_value(point_id="P3", value=46)
    assert trace["found"] is True
    assert trace["accepted_value"] == 52
    actions = [e.get("action") for e in trace["events"]]
    assert "被新上报覆盖" in actions


def test_created_reading_ids_never_overwrite_seed_readings(service):
    before = {r["reading_id"]: r["value"] for r in service.list_readings()}
    report = service.record_reading(
        device_id="DEV-T7",
        point_id="T7",
        sampling_identity="SMP-T7-20261127T1000-11",
        sample_position="POS-T7-20261127T1000-11",
        sampled_at="2026-11-27T10:00:59+08:00",
        value=11,
    )
    new_id = report["reading"]["reading_id"]
    assert new_id not in before
    after = {r["reading_id"]: r["value"] for r in service.list_readings()}
    for reading_id, value in before.items():
        assert after[reading_id] == value
