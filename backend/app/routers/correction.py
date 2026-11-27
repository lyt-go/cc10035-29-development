"""更正处置接口：检定读数对比、成组提交、回单、值去向追踪与窗口重算。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.correction import correction_service

router = APIRouter(prefix="/api/correction", tags=["更正处置"])


class CorrectionItemPayload(BaseModel):
    reading_id: str | None = None
    sampling_identity: str | None = None
    device_id: str | None = None
    point_id: str | None = None
    minute: str | None = None
    alternate_value: Any = None
    confirmed: bool = True


class CorrectionBatchPayload(BaseModel):
    title: str | None = None
    batch_id: str | None = None
    items: list[CorrectionItemPayload] = Field(default_factory=list)


class CorrectionItemSelection(BaseModel):
    item_id: str | None = None
    reading_id: str | None = None
    sampling_identity: str | None = None
    alternate_value: Any = None
    confirmed: bool | None = None


class CorrectionSubmitPayload(BaseModel):
    items: list[CorrectionItemSelection] | None = None
    receipt_id: str | None = None


class ReadingReportPayload(BaseModel):
    device_id: str
    point_id: str
    sampling_identity: str
    value: Any
    sampled_at: str | None = None
    sample_position: str | None = None
    window_id: str | None = None


class ReviewPayload(BaseModel):
    decision: str
    note: str | None = None


def _dump(payload: BaseModel) -> dict[str, Any]:
    return payload.model_dump(exclude_none=True)


@router.get("/readings")
def list_readings(
    device_id: str | None = None,
    point_id: str | None = None,
    window_id: str | None = None,
    minute: str | None = None,
):
    """列出原值：每条都带设备、测点、采样身份与采样位置。"""
    return {
        "data": correction_service.list_readings(
            device_id=device_id, point_id=point_id,
            window_id=window_id, minute=minute,
        )
    }


@router.get("/readings/{reading_id}")
def get_reading(reading_id: str):
    rows = correction_service.list_readings()
    for row in rows:
        if row["reading_id"] == reading_id:
            return row
    raise HTTPException(status_code=404, detail=f"读数 {reading_id} 不存在")


@router.get("/windows")
def list_windows(device_id: str | None = None, point_id: str | None = None):
    """列出降采样窗口及其当前聚合值、版本和参与读数。"""
    return {"data": correction_service.list_windows(device_id=device_id, point_id=point_id)}


@router.get("/batches")
def list_batches():
    return {"data": correction_service.list_batches()}


@router.post("/batches")
def create_batch(payload: CorrectionBatchPayload):
    """创建更正批次：可一次带入多行（温度 T7 与压力 P3 同批）。"""
    body = _dump(payload)
    result = correction_service.create_batch(
        title=body.get("title"), batch_id=body.get("batch_id"),
        items=body.get("items", []),
    )
    return result


@router.get("/batches/{batch_id}")
def get_batch(batch_id: str):
    """更正处置详情：比较原值与替代值、回单、窗口与未参与更正窗口。"""
    detail = correction_service.batch_detail(batch_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"更正批次 {batch_id} 不存在")
    return detail


@router.post("/batches/{batch_id}/items")
def add_item(batch_id: str, payload: CorrectionItemPayload):
    return correction_service.add_item(batch_id, _dump(payload))


@router.post("/batches/{batch_id}/submit")
def submit_batch(batch_id: str, payload: CorrectionSubmitPayload | None = None):
    """成组提交更正；只处理本次确认的行，已生效行留在回单且不重复累加。"""
    body = _dump(payload) if payload else {}
    items = body.get("items")
    return correction_service.submit_correction(
        batch_id, items=items, receipt_id=body.get("receipt_id"),
    )


@router.post("/reports")
def record_report(payload: ReadingReportPayload):
    """接收新上报；与待更正/已使用读数冲突时给出实际接受值或需复核的新读数。"""
    return correction_service.record_reading(**_dump(payload))


@router.post("/readings/{reading_id}/review")
def review_reading(reading_id: str, payload: ReviewPayload):
    return correction_service.review_reading(reading_id, payload.decision, payload.note)


@router.get("/trace")
def trace_value(
    point_id: str | None = None,
    device_id: str | None = None,
    reading_id: str | None = None,
    value: float | None = None,
):
    """追踪某个值的去向：原值、覆盖、更正、复核与使用它的窗口。"""
    return correction_service.trace_value(
        point_id=point_id, device_id=device_id,
        reading_id=reading_id, value=value,
    )
