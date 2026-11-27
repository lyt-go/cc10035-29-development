"""更正处置领域服务：检定读数更正、回单幂等与降采样窗口重算。

核心约束：
1. 每条原值都绑定设备、测点、采样身份（sampling_identity）和采样位置
   （sample_position）。同一分钟可以有多条读数，只有被明确指定的那一条
   才能更正。
2. 一个更正批次对应一张回单（receipt）。已经生效的行永久留在回单里，
   重复提交不会再次累加差值，窗口始终按当前原值重新聚合。
3. 待更正读数如果已经被新的上报覆盖，提交时返回实际被接受的原值和新的
   读数，而不是把旧读数静默删除。所有被覆盖、被更正的读数都保留审计轨迹。
4. 只有本次被确认的行所命中的窗口才会重新出值，相邻窗口不动。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

CST = timezone(timedelta(hours=8))

# 窗口聚合支持的粒度（秒）
GRANULARITY_SECONDS = {
    "1m": 60, "5m": 300, "10m": 600, "15m": 900,
    "30m": 1800, "1h": 3600, "4h": 14400, "1d": 86400,
}


def _now() -> str:
    return datetime.now(CST).isoformat(timespec="seconds")


def _number(value: Any) -> int | float:
    """把输入转成可比较的数值，整数保持整数展示。"""
    if isinstance(value, bool):
        raise ValueError("读数必须是数值")
    number = float(value)
    if number != number or number in (float("inf"), float("-inf")):
        raise ValueError("读数必须是有限数值")
    return int(number) if number.is_integer() else round(number, 6)


class CorrectionService:
    """更正批次、原值绑定、回单与降采样窗口重算的内存实现。"""

    def __init__(self) -> None:
        self.reset()

    # ------------------------------------------------------------------
    # 初始化与内部工具
    # ------------------------------------------------------------------
    def reset(self) -> None:
        self._readings: dict[str, dict[str, Any]] = {}
        self._windows: dict[str, dict[str, Any]] = {}
        self._batches: dict[str, dict[str, Any]] = {}
        self._reading_seq = 0
        self._batch_seq = 0
        self._item_seq = 0
        self._seed()

    def _next_reading_id(self, point_id: str) -> str:
        # 种子数据带固定编号，生成新编号时必须跳过已占用的编号，避免覆盖原值
        while True:
            self._reading_seq += 1
            candidate = f"RD-{point_id}-{self._reading_seq:04d}"
            if candidate not in self._readings:
                return candidate

    def _next_item_id(self) -> str:
        while True:
            self._item_seq += 1
            candidate = f"ITM-{self._item_seq:04d}"
            if not any(
                item["item_id"] == candidate
                for batch in self._batches.values() for item in batch["items"]
            ):
                return candidate

    def _new_window(
        self, window_id: str, device_id: str, point_id: str,
        start: str, end: str, granularity: str = "5m", agg_function: str = "avg",
    ) -> dict[str, Any]:
        window = {
            "window_id": window_id,
            "device_id": device_id,
            "point_id": point_id,
            "start": start,
            "end": end,
            "granularity": granularity,
            "agg_function": agg_function,
            "result": None,
            "revision": 0,
            "reading_ids": [],
            "last_recomputed_at": None,
            "last_batch_id": None,
            "recompute_history": [],
        }
        self._windows[window_id] = window
        return window

    def _new_reading(
        self,
        *,
        device_id: str,
        point_id: str,
        sampling_identity: str,
        sample_position: str,
        sampled_at: str,
        value: Any,
        window_id: str,
        value_source: str = "设备上报",
        status: str = "有效",
        accepted: bool = True,
        reading_id: str | None = None,
    ) -> dict[str, Any]:
        reading_id = reading_id or self._next_reading_id(point_id)
        number = _number(value)
        reading = {
            "reading_id": reading_id,
            "device_id": device_id,
            "point_id": point_id,
            "sampling_identity": sampling_identity,
            "sample_position": sample_position,
            "minute": sampled_at[:16],
            "sampled_at": sampled_at,
            "value": number,
            "raw_value": number,
            "value_source": value_source,
            "status": status,
            "accepted": accepted,
            "superseded_by": None,
            "supersedes": None,
            "pending_review_reading_id": None,
            "conflict_with": None,
            "window_id": window_id,
            "revision": 0,
            "history": [{
                "value": number,
                "source": value_source,
                "action": "接收",
                "at": sampled_at,
                "note": "原始上报值",
            }],
        }
        self._readings[reading_id] = reading
        window = self._windows.get(window_id)
        if window is not None and reading_id not in window["reading_ids"]:
            window["reading_ids"].append(reading_id)
        return reading

    def _seed(self) -> None:
        # ---- 温度 T7：同一分钟内两条读数（5 与 19），窗口均值 12 ----
        w_t7 = self._new_window(
            "W-T7-20261127T1000-5m", "DEV-T7", "T7",
            "2026-11-27T10:00:00+08:00", "2026-11-27T10:05:00+08:00",
        )
        self._new_reading(
            device_id="DEV-T7", point_id="T7",
            sampling_identity="SMP-T7-20261127T1000-01",
            sample_position="POS-T7-20261127T1000-01",
            sampled_at="2026-11-27T10:00:05+08:00", value=5,
            window_id=w_t7["window_id"], reading_id="RD-T7-0001",
        )
        self._new_reading(
            device_id="DEV-T7", point_id="T7",
            sampling_identity="SMP-T7-20261127T1000-02",
            sample_position="POS-T7-20261127T1000-02",
            sampled_at="2026-11-27T10:00:42+08:00", value=19,
            window_id=w_t7["window_id"], reading_id="RD-T7-0002",
        )
        self._recompute_window(w_t7["window_id"], batch_id="SEED", note="初始聚合")

        # ---- T7 相邻窗口：不参与更正，重算时不能被动到 ----
        w_t7_next = self._new_window(
            "W-T7-20261127T1005-5m", "DEV-T7", "T7",
            "2026-11-27T10:05:00+08:00", "2026-11-27T10:10:00+08:00",
        )
        self._new_reading(
            device_id="DEV-T7", point_id="T7",
            sampling_identity="SMP-T7-20261127T1005-01",
            sample_position="POS-T7-20261127T1005-01",
            sampled_at="2026-11-27T10:05:11+08:00", value=7,
            window_id=w_t7_next["window_id"], reading_id="RD-T7-0101",
        )
        self._new_reading(
            device_id="DEV-T7", point_id="T7",
            sampling_identity="SMP-T7-20261127T1005-02",
            sample_position="POS-T7-20261127T1005-02",
            sampled_at="2026-11-27T10:05:47+08:00", value=9,
            window_id=w_t7_next["window_id"], reading_id="RD-T7-0102",
        )
        self._recompute_window(w_t7_next["window_id"], batch_id="SEED", note="初始聚合")

        # ---- 压力 P3：原值 30 已被同一采样位置的新上报 46 覆盖 ----
        w_p3 = self._new_window(
            "W-P3-20261127T1000-5m", "DEV-P3", "P3",
            "2026-11-27T10:00:00+08:00", "2026-11-27T10:05:00+08:00",
        )
        old_p3 = self._new_reading(
            device_id="DEV-P3", point_id="P3",
            sampling_identity="SMP-P3-20261127T1000-01",
            sample_position="POS-P3-20261127T1000-01",
            sampled_at="2026-11-27T10:00:09+08:00", value=30,
            window_id=w_p3["window_id"], reading_id="RD-P3-0001",
        )
        new_p3 = self._new_reading(
            device_id="DEV-P3", point_id="P3",
            sampling_identity="SMP-P3-20261127T1000-02",
            sample_position="POS-P3-20261127T1000-01",
            sampled_at="2026-11-27T10:00:31+08:00", value=46,
            window_id=w_p3["window_id"], reading_id="RD-P3-0002",
        )
        old_p3["status"] = "已被新上报覆盖"
        old_p3["accepted"] = False
        old_p3["superseded_by"] = new_p3["reading_id"]
        new_p3["supersedes"] = old_p3["reading_id"]
        old_p3["history"].append({
            "value": 46,
            "source": "设备上报",
            "action": "被新上报覆盖",
            "at": new_p3["sampled_at"],
            "note": f"同采样位置 {old_p3['sample_position']} 收到新上报，旧读数保留可追溯",
            "superseded_by": new_p3["reading_id"],
        })
        new_p3["history"].append({
            "value": 46,
            "source": "设备上报",
            "action": "接受",
            "at": new_p3["sampled_at"],
            "note": f"覆盖同位置旧读数 {old_p3['reading_id']}",
            "supersedes": old_p3["reading_id"],
        })
        self._recompute_window(w_p3["window_id"], batch_id="SEED", note="新上报覆盖后重算")

        # ---- 示例更正批次：T7 的 19→23，同批还有 P3 的 30→34 ----
        batch = {
            "batch_id": "CORR-0001",
            "title": "T7/P3 检定读数更正",
            "status": "待提交",
            "created_at": "2026-11-27T10:06:00+08:00",
            "submitted_at": None,
            "last_submitted_at": None,
            "receipt_id": None,
            "receipt": None,
            "review_required": False,
            "items": [],
            "audit": [{
                "action": "创建更正批次",
                "at": "2026-11-27T10:06:00+08:00",
                "note": "检定员提交成组检定读数",
            }],
        }
        self._batches[batch["batch_id"]] = batch
        self._batch_seq = 1
        self._append_item(batch, {
            "reading_id": "RD-T7-0002",
            "sampling_identity": "SMP-T7-20261127T1000-02",
            "alternate_value": 23,
            "confirmed": True,
        })
        self._append_item(batch, {
            "reading_id": "RD-P3-0001",
            "sampling_identity": "SMP-P3-20261127T1000-01",
            "alternate_value": 34,
            "confirmed": True,
        })

    # ------------------------------------------------------------------
    # 公开读数/窗口视图
    # ------------------------------------------------------------------
    def reading_public(self, reading: dict[str, Any]) -> dict[str, Any]:
        public = {
            "reading_id": reading["reading_id"],
            "device_id": reading["device_id"],
            "point_id": reading["point_id"],
            "sampling_identity": reading["sampling_identity"],
            "sample_position": reading["sample_position"],
            "minute": reading["minute"],
            "sampled_at": reading["sampled_at"],
            "value": reading["value"],
            "raw_value": reading["raw_value"],
            "current_value": reading["value"],
            "value_source": reading["value_source"],
            "status": reading["status"],
            "accepted": reading["accepted"],
            "superseded_by": reading["superseded_by"],
            "supersedes": reading["supersedes"],
            "pending_review_reading_id": reading["pending_review_reading_id"],
            "conflict_with": reading["conflict_with"],
            "window_id": reading["window_id"],
            "revision": reading["revision"],
            "history": list(reading["history"]),
            # 中文别名：页面和导出直接复用业务字段名
            "设备编号": reading["device_id"],
            "测点编号": reading["point_id"],
            "采样身份": reading["sampling_identity"],
            "采样位置": reading["sample_position"],
            "原值": reading["raw_value"],
            "当前值": reading["value"],
            "状态": reading["status"],
        }
        return public

    def window_public(self, window: dict[str, Any]) -> dict[str, Any]:
        readings = [
            self._readings[rid] for rid in window["reading_ids"]
            if rid in self._readings
        ]
        public = {
            "window_id": window["window_id"],
            "device_id": window["device_id"],
            "point_id": window["point_id"],
            "start": window["start"],
            "end": window["end"],
            "granularity": window["granularity"],
            "agg_function": window["agg_function"],
            "result": window["result"],
            "revision": window["revision"],
            "reading_ids": list(window["reading_ids"]),
            "values": [
                {"reading_id": r["reading_id"], "value": r["value"],
                 "accepted": r["accepted"], "status": r["status"]}
                for r in readings
            ],
            "last_recomputed_at": window["last_recomputed_at"],
            "last_batch_id": window["last_batch_id"],
            "recompute_history": list(window["recompute_history"]),
            # 中文别名
            "窗口": window["window_id"],
            "窗均值": window["result"],
            "版本": window["revision"],
        }
        return public

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def list_readings(
        self, *, device_id: str | None = None, point_id: str | None = None,
        window_id: str | None = None, minute: str | None = None,
    ) -> list[dict[str, Any]]:
        readings = sorted(
            self._readings.values(), key=lambda r: (r["sampled_at"], r["reading_id"]),
        )
        result = []
        for reading in readings:
            if device_id and reading["device_id"] != device_id:
                continue
            if point_id and reading["point_id"] != point_id:
                continue
            if window_id and reading["window_id"] != window_id:
                continue
            if minute and reading["minute"] != minute:
                continue
            result.append(self.reading_public(reading))
        return result

    def list_windows(
        self, *, device_id: str | None = None, point_id: str | None = None,
    ) -> list[dict[str, Any]]:
        windows = sorted(self._windows.values(), key=lambda w: (w["start"], w["window_id"]))
        return [
            self.window_public(w) for w in windows
            if (not device_id or w["device_id"] == device_id)
            and (not point_id or w["point_id"] == point_id)
        ]

    def get_batch(self, batch_id: str) -> dict[str, Any] | None:
        return self._batches.get(batch_id)

    def list_batches(self) -> list[dict[str, Any]]:
        return [self._batch_summary(b) for b in self._batches.values()]

    def _batch_summary(self, batch: dict[str, Any]) -> dict[str, Any]:
        counts: dict[str, int] = {}
        for item in batch["items"]:
            counts[item["status"]] = counts.get(item["status"], 0) + 1
        return {
            "batch_id": batch["batch_id"],
            "title": batch["title"],
            "status": batch["status"],
            "review_required": batch["review_required"],
            "receipt_id": batch["receipt_id"],
            "item_count": len(batch["items"]),
            "counts": counts,
            "created_at": batch["created_at"],
            "submitted_at": batch["submitted_at"],
            "batch_id_cn": batch["batch_id"],
            "批次编号": batch["batch_id"],
        }

    def batch_detail(self, batch_id: str) -> dict[str, Any] | None:
        batch = self._batches.get(batch_id)
        if batch is None:
            return None

        # 与批次相关的所有测点窗口，用来在页面上区分“会重算/未重算”
        involved_points = {
            (item.get("device_id"), item.get("point_id")) for item in batch["items"]
        }
        involved_windows = [
            window for window in sorted(
                self._windows.values(), key=lambda w: (w["start"], w["window_id"]),
            )
            if (window["device_id"], window["point_id"]) in involved_points
        ]
        window_items: dict[str, list[dict[str, Any]]] = {}
        for item in batch["items"]:
            window_items.setdefault(item.get("window_id"), []).append(item)

        windows = []
        for window in involved_windows:
            items = window_items.get(window["window_id"], [])
            if not items:
                recompute_state = "未参与更正"
            elif any(i["status"] == "已生效" for i in items):
                recompute_state = "已重算"
            elif any(i["status"] == "待提交" and i["confirmed"] for i in items):
                recompute_state = "待重算"
            else:
                recompute_state = "未重算"
            public = self.window_public(window)
            public.update({
                "affected_item_ids": [i["item_id"] for i in items],
                "recompute_state": recompute_state,
                "will_recompute": recompute_state == "待重算",
            })
            windows.append(public)

        items = [self._item_public(batch, item) for item in batch["items"]]
        counts: dict[str, int] = {}
        for item in batch["items"]:
            counts[item["status"]] = counts.get(item["status"], 0) + 1

        detail = {
            "batch_id": batch["batch_id"],
            "title": batch["title"],
            "status": batch["status"],
            "review_required": batch["review_required"],
            "created_at": batch["created_at"],
            "submitted_at": batch["submitted_at"],
            "last_submitted_at": batch["last_submitted_at"],
            "receipt_id": batch["receipt_id"],
            "receipt": batch["receipt"],
            "items": items,
            "windows": windows,
            "summary": {
                "total": len(batch["items"]),
                "counts": counts,
                "successful": counts.get("已生效", 0),
                "pending_review": counts.get("需复核", 0),
                "failed": counts.get("失败", 0),
                "unsubmitted": counts.get("待提交", 0),
            },
            "audit": list(batch["audit"]),
            "批次编号": batch["batch_id"],
            "回单": batch["receipt"],
        }
        return detail

    def _item_public(self, batch: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
        reading = self._readings.get(item.get("reading_id") or "")
        public = {
            "item_id": item["item_id"],
            "batch_id": batch["batch_id"],
            "reading_id": item.get("reading_id"),
            "device_id": item.get("device_id"),
            "point_id": item.get("point_id"),
            "sampling_identity": item.get("sampling_identity"),
            "sample_position": item.get("sample_position"),
            "minute": item.get("minute"),
            "window_id": item.get("window_id"),
            "original_value": item.get("original_value"),
            "alternate_value": item.get("alternate_value"),
            "confirmed": item["confirmed"],
            "status": item["status"],
            "code": item.get("code"),
            "message": item.get("message"),
            "result_value": item.get("result_value"),
            "accepted_value": item.get("accepted_value"),
            "accepted_reading_id": item.get("accepted_reading_id"),
            "applied_at": item.get("applied_at"),
            "attempts": item.get("attempts", 0),
            "window_result_before": item.get("window_result_before"),
            "window_result_after": item.get("window_result_after"),
            "conflict": item.get("conflict"),
            "reading": self.reading_public(reading) if reading else None,
            # 中文别名
            "设备编号": item.get("device_id"),
            "测点编号": item.get("point_id"),
            "采样身份": item.get("sampling_identity"),
            "原值": item.get("original_value"),
            "替代值": item.get("alternate_value"),
            "状态": item["status"],
            "回单编号": batch.get("receipt_id"),
        }
        return public

    # ------------------------------------------------------------------
    # 批次与条目
    # ------------------------------------------------------------------
    def create_batch(
        self, title: str | None = None, items: Iterable[dict[str, Any]] | None = None,
        batch_id: str | None = None,
    ) -> dict[str, Any]:
        if batch_id and batch_id in self._batches:
            return {"ok": False, "message": f"更正批次 {batch_id} 已存在"}
        if batch_id is None:
            self._batch_seq += 1
            batch_id = f"CORR-{self._batch_seq:04d}"
        now = _now()
        batch = {
            "batch_id": batch_id,
            "title": title or f"更正批次 {batch_id}",
            "status": "待提交",
            "created_at": now,
            "submitted_at": None,
            "last_submitted_at": None,
            "receipt_id": None,
            "receipt": None,
            "review_required": False,
            "items": [],
            "audit": [{"action": "创建更正批次", "at": now, "note": "检定员提交成组检定读数"}],
        }
        self._batches[batch_id] = batch
        results = []
        for payload in items or []:
            result = self._append_item(batch, payload)
            results.append(result)
        detail = self.batch_detail(batch_id)
        return {
            "ok": True,
            "message": f"更正批次 {batch_id} 已创建",
            "batch": detail,
            "items": results,
            "batch_id": batch_id,
        }

    def add_item(self, batch_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        batch = self._batches.get(batch_id)
        if batch is None:
            return {"ok": False, "message": f"更正批次 {batch_id} 不存在"}
        result = self._append_item(batch, payload)
        if not result["ok"]:
            return result
        return {
            "ok": True,
            "message": "更正行已加入批次",
            "item": result["item"],
            "batch": self.batch_detail(batch_id),
        }

    def _append_item(self, batch: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        resolved = self._resolve_reading_reference(payload)
        item = {
            "item_id": self._next_item_id(),
            "reading_id": None,
            "device_id": None,
            "point_id": None,
            "sampling_identity": None,
            "sample_position": None,
            "minute": None,
            "window_id": None,
            "original_value": None,
            "alternate_value": None,
            "confirmed": bool(payload.get("confirmed", True)),
            "status": "待提交",
            "code": None,
            "message": None,
            "result_value": None,
            "accepted_value": None,
            "accepted_reading_id": None,
            "applied_at": None,
            "attempts": 0,
            "window_result_before": None,
            "window_result_after": None,
            "conflict": None,
            "history": [],
        }
        batch["items"].append(item)

        if resolved["error"]:
            item["status"] = "失败"
            item["code"] = resolved["error"]
            item["message"] = resolved["message"]
            return {"ok": False, "code": resolved["error"],
                    "message": resolved["message"], "item": self._item_public(batch, item)}

        reading = resolved["reading"]
        item.update({
            "reading_id": reading["reading_id"],
            "device_id": reading["device_id"],
            "point_id": reading["point_id"],
            "sampling_identity": reading["sampling_identity"],
            "sample_position": reading["sample_position"],
            "minute": reading["minute"],
            "window_id": reading["window_id"],
            "original_value": reading["value"],
        })
        raw_alt = self._pick(payload, "alternate_value", "replacement_value", "new_value", "替代值", "value")
        if raw_alt is None or str(raw_alt).strip() == "":
            item["status"] = "失败"
            item["code"] = "missing_alternate_value"
            item["message"] = "缺少检定员填报的替代值"
            return {"ok": False, "code": item["code"], "message": item["message"],
                    "item": self._item_public(batch, item)}
        try:
            item["alternate_value"] = _number(raw_alt)
        except (TypeError, ValueError):
            item["status"] = "失败"
            item["code"] = "invalid_alternate_value"
            item["message"] = f"替代值 {raw_alt!r} 不是有效数值"
            return {"ok": False, "code": item["code"], "message": item["message"],
                    "item": self._item_public(batch, item)}
        return {"ok": True, "item": self._item_public(batch, item)}

    @staticmethod
    def _pick(payload: dict[str, Any], *keys: str) -> Any:
        for key in keys:
            if key in payload and payload[key] is not None:
                return payload[key]
        return None

    def _resolve_reading_reference(self, payload: dict[str, Any]) -> dict[str, Any]:
        """定位唯一一条原值；同一分钟多条读数必须用采样身份/读数编号指明。"""
        reading_id = self._pick(payload, "reading_id", "读数编号")
        if reading_id:
            reading = self._readings.get(str(reading_id))
            if reading is None:
                return {"error": "reading_not_found",
                        "message": f"读数 {reading_id} 不存在"}
            return self._check_binding(reading, payload)

        sampling_identity = self._pick(payload, "sampling_identity", "采样身份")
        if sampling_identity:
            matches = [
                r for r in self._readings.values()
                if r["sampling_identity"] == str(sampling_identity)
            ]
            if not matches:
                return {"error": "reading_not_found",
                        "message": f"采样身份 {sampling_identity} 没有对应读数"}
            if len(matches) > 1:
                return {"error": "ambiguous_reading",
                        "message": "采样身份对应多条读数，请补充读数编号"}
            return self._check_binding(matches[0], payload)

        point_id = self._pick(payload, "point_id", "测点编号")
        device_id = self._pick(payload, "device_id", "设备编号")
        minute = self._pick(payload, "minute", "分钟", "采样分钟")
        if point_id and minute:
            matches = [
                r for r in self._readings.values()
                if r["point_id"] == str(point_id) and r["minute"] == str(minute)
                and (not device_id or r["device_id"] == str(device_id))
            ]
            if len(matches) > 1:
                return {
                    "error": "ambiguous_reading",
                    "message": (
                        f"测点 {point_id} 在 {minute} 有 {len(matches)} 条读数，"
                        "请用采样身份或读数编号指明要更正的那一条"
                    ),
                }
            if len(matches) == 1:
                return self._check_binding(matches[0], payload)
            return {"error": "reading_not_found",
                    "message": f"测点 {point_id} 在 {minute} 没有读数"}
        return {"error": "missing_reading_reference",
                "message": "必须提供读数编号或采样身份来绑定原值"}

    @staticmethod
    def _check_binding(reading: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        device_id = CorrectionService._pick(payload, "device_id", "设备编号")
        point_id = CorrectionService._pick(payload, "point_id", "测点编号")
        sampling_identity = CorrectionService._pick(payload, "sampling_identity", "采样身份")
        if device_id and str(device_id) != reading["device_id"]:
            return {
                "error": "binding_mismatch",
                "message": (
                    f"读数 {reading['reading_id']} 绑定设备 {reading['device_id']}，"
                    f"与提交的设备 {device_id} 不一致"
                ),
            }
        if point_id and str(point_id) != reading["point_id"]:
            return {
                "error": "binding_mismatch",
                "message": (
                    f"读数 {reading['reading_id']} 绑定测点 {reading['point_id']}，"
                    f"与提交的测点 {point_id} 不一致"
                ),
            }
        if sampling_identity and str(sampling_identity) != reading["sampling_identity"]:
            return {
                "error": "binding_mismatch",
                "message": (
                    f"读数 {reading['reading_id']} 的采样身份是 "
                    f"{reading['sampling_identity']}，与提交值不一致"
                ),
            }
        return {"error": None, "reading": reading}

    # ------------------------------------------------------------------
    # 提交与回单
    # ------------------------------------------------------------------
    def submit_correction(
        self, batch_id: str, items: Iterable[Any] | None = None,
        receipt_id: str | None = None,
    ) -> dict[str, Any]:
        batch = self._batches.get(batch_id)
        if batch is None:
            return {"ok": False, "message": f"更正批次 {batch_id} 不存在"}

        selections = self._normalise_selections(batch, items)
        if isinstance(selections, dict) and selections.get("error"):
            return {"ok": False, "code": selections["error"],
                    "message": selections["message"]}

        now = _now()
        if batch["receipt"] is None:
            assigned = receipt_id or f"RCPT-{batch_id}"
            batch["receipt_id"] = assigned
            batch["receipt"] = {
                "receipt_id": assigned,
                "batch_id": batch_id,
                "issued_at": now,
                "updated_at": now,
                "status": "已开立",
                "items": [],
                "successful_items": [],
                "pending_items": [],
                "summary": {},
            }
        if receipt_id and receipt_id != batch["receipt_id"]:
            return {
                "ok": False, "code": "receipt_mismatch",
                "message": (
                    f"批次 {batch_id} 已开立回单 {batch['receipt_id']}，"
                    f"不能改挂到 {receipt_id}"
                ),
            }
        receipt = batch["receipt"]

        results: list[dict[str, Any]] = []
        for selection in selections:
            item, payload = selection
            if payload is not None:
                alt = self._pick(payload, "alternate_value", "replacement_value", "new_value", "替代值", "value")
                if alt is not None and str(alt).strip() != "":
                    try:
                        item["alternate_value"] = _number(alt)
                        if item["status"] not in ("已生效", "需复核"):
                            item["status"] = "待提交"
                            item["code"] = None
                            item["message"] = None
                    except (TypeError, ValueError):
                        item["status"] = "失败"
                        item["code"] = "invalid_alternate_value"
                        item["message"] = f"替代值 {alt!r} 不是有效数值"
                        item["confirmed"] = True
                item["confirmed"] = bool(payload.get("confirmed", item["confirmed"]))
                if not item["confirmed"]:
                    results.append({
                        "ok": True, "item_id": item["item_id"],
                        "reading_id": item["reading_id"], "status": item["status"],
                        "code": "not_confirmed", "skipped": True,
                        "message": "该行未被确认，窗口不重新出值",
                    })
                    continue
            elif not item["confirmed"]:
                results.append({
                    "ok": True, "item_id": item["item_id"],
                    "reading_id": item["reading_id"], "status": item["status"],
                    "code": "not_confirmed", "skipped": True,
                    "message": "该行未被确认，窗口不重新出值",
                })
                continue
            if payload is not None and item["status"] != "已生效":
                repointed = self._repoint_item(batch, item, payload)
                if repointed is not None:
                    results.append(repointed)
                    continue
            results.append(self._apply_item(batch, item))

        batch["submitted_at"] = batch["submitted_at"] or now
        batch["last_submitted_at"] = now
        has_pending = any(i["status"] == "需复核" for i in batch["items"])
        has_failed = any(i["status"] == "失败" for i in batch["items"])
        batch["review_required"] = has_pending
        batch["status"] = "已接收" if (has_pending or has_failed) else "已完成"
        receipt["updated_at"] = now
        receipt["status"] = "需复核" if has_pending else (
            "部分失败" if has_failed else "已完成"
        )
        self._refresh_receipt(batch)
        batch["audit"].append({
            "action": "提交更正",
            "at": now,
            "note": f"本次处理 {len(results)} 行，回单 {batch['receipt_id']}",
        })

        detail = self.batch_detail(batch_id)
        return {
            "ok": True,
            "message": (
                f"批次 {batch_id} 已接收"
                + ("，存在需复核行" if has_pending else "")
            ),
            "batch": detail,
            "results": results,
            "receipt": receipt,
            "receipt_id": batch["receipt_id"],
            "review_required": has_pending,
            "conflict_count": sum(1 for r in results if r.get("code") == "conflict"),
            "idempotent": any(r.get("idempotent") for r in results),
        }

    def _normalise_selections(
        self, batch: dict[str, Any], items: Iterable[Any] | None,
    ) -> list[tuple[dict[str, Any], dict[str, Any] | None]] | dict[str, Any]:
        if items is None:
            return [(item, None) for item in batch["items"]]
        if not isinstance(items, (list, tuple)):
            return {"error": "invalid_items", "message": "items 必须是数组"}
        selections: list[tuple[dict[str, Any], dict[str, Any] | None]] = []
        for entry in items:
            payload: dict[str, Any]
            if isinstance(entry, str):
                payload = {"item_id": entry}
            elif isinstance(entry, dict):
                payload = entry
            else:
                return {"error": "invalid_items", "message": "每个更正行必须是对象或编号"}
            item = self._find_batch_item(batch, payload)
            if item is None:
                return {
                    "error": "item_not_found",
                    "message": (
                        "未在批次中找到指定行，请用 item_id、reading_id 或采样身份指明"
                    ),
                }
            selections.append((item, payload))
        return selections

    @staticmethod
    def _find_batch_item(batch: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any] | None:
        item_id = CorrectionService._pick(payload, "item_id", "行编号")
        if item_id:
            for item in batch["items"]:
                if item["item_id"] == str(item_id):
                    return item
        reading_id = CorrectionService._pick(payload, "reading_id", "读数编号")
        if reading_id:
            for item in batch["items"]:
                if item.get("reading_id") == str(reading_id):
                    return item
        sampling_identity = CorrectionService._pick(payload, "sampling_identity", "采样身份")
        if sampling_identity:
            matches = [
                item for item in batch["items"]
                if item.get("sampling_identity") == str(sampling_identity)
            ]
            if len(matches) == 1:
                return matches[0]
            return None
        return None

    def _repoint_item(
        self, batch: dict[str, Any], item: dict[str, Any], payload: dict[str, Any],
    ) -> dict[str, Any] | None:
        """允许未改成的行改绑到明确指明的另一条读数后单独补正。"""
        reading_id = self._pick(payload, "reading_id", "读数编号")
        sampling_identity = self._pick(payload, "sampling_identity", "采样身份")
        if not reading_id and not sampling_identity:
            return None
        if reading_id and str(reading_id) == item.get("reading_id"):
            return None
        if sampling_identity and str(sampling_identity) == item.get("sampling_identity"):
            return None
        resolved = self._resolve_reading_reference(payload)
        if resolved["error"]:
            return self._fail_item(batch, item, resolved["error"], resolved["message"])
        reading = resolved["reading"]
        item.update({
            "reading_id": reading["reading_id"],
            "device_id": reading["device_id"],
            "point_id": reading["point_id"],
            "sampling_identity": reading["sampling_identity"],
            "sample_position": reading["sample_position"],
            "minute": reading["minute"],
            "window_id": reading["window_id"],
            "original_value": reading["value"],
            "status": "待提交",
            "code": None,
            "message": None,
            "conflict": None,
            "accepted_value": None,
            "accepted_reading_id": None,
            "window_result_before": None,
            "window_result_after": None,
        })
        item["history"].append({
            "action": "改绑读数",
            "at": _now(),
            "reading_id": reading["reading_id"],
            "note": "未改成的行改绑到明确指明的读数后单独补正",
        })
        return None

    def _apply_item(self, batch: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
        item["attempts"] += 1
        reading = self._readings.get(item.get("reading_id") or "")

        # 回单幂等：已生效的行直接复用原结果，不重新累加、不重算窗口
        if item["status"] == "已生效":
            window = self._windows.get(item.get("window_id") or "")
            return {
                "ok": True,
                "item_id": item["item_id"],
                "reading_id": item.get("reading_id"),
                "status": "已生效",
                "code": "already_applied",
                "idempotent": True,
                "result_value": item.get("result_value"),
                "window_id": item.get("window_id"),
                "window_result": window["result"] if window else None,
                "receipt_id": batch.get("receipt_id"),
                "message": "该行已生效，回单结果保持不变，不会再次加上差值",
            }

        if reading is None:
            return self._fail_item(batch, item, "reading_not_found",
                                   "待更正读数不存在，无法绑定原值")

        binding = self._check_binding(reading, item)
        if binding["error"]:
            return self._fail_item(batch, item, binding["error"], binding["message"])

        if item["alternate_value"] is None:
            return self._fail_item(batch, item, "missing_alternate_value",
                                   "缺少检定员填报的替代值")

        # 冲突一：原读数已被同位置的新上报覆盖
        if not reading["accepted"]:
            conflict = self._build_conflict(reading)
            if conflict is not None:
                item["status"] = "需复核"
                item["code"] = "conflict"
                item["accepted_value"] = conflict["accepted_value"]
                item["accepted_reading_id"] = conflict["accepted_reading_id"]
                item["conflict"] = conflict
                item["window_result_before"] = (
                    self._windows[item["window_id"]]["result"]
                    if item.get("window_id") in self._windows else None
                )
                item["window_result_after"] = item["window_result_before"]
                item["message"] = (
                    f"待更正读数 {reading['value']} 已被同采样位置的新上报 "
                    f"{conflict['accepted_value']} 覆盖，实际接受值为 "
                    f"{conflict['accepted_value']}；新读数 "
                    f"{conflict['new_reading']['reading_id']} 需复核"
                )
                item["history"].append({
                    "action": "提交被拒-冲突",
                    "at": _now(),
                    "accepted_value": conflict["accepted_value"],
                    "new_reading_id": conflict["new_reading"]["reading_id"],
                })
                return {
                    "ok": False,
                    "item_id": item["item_id"],
                    "reading_id": reading["reading_id"],
                    "status": "需复核",
                    "code": "conflict",
                    "accepted_value": conflict["accepted_value"],
                    "accepted_reading_id": conflict["accepted_reading_id"],
                    "new_reading": conflict["new_reading"],
                    "window_id": item.get("window_id"),
                    "window_result": item["window_result_after"],
                    "message": item["message"],
                    "item": self._item_public(batch, item),
                }
            item["status"] = "需复核"
            item["code"] = "reading_not_accepted"
            item["message"] = (
                f"读数 {reading['reading_id']} 当前状态为 {reading['status']}，"
                "没有可接受的原值，需人工复核"
            )
            return {
                "ok": False, "item_id": item["item_id"],
                "reading_id": reading["reading_id"], "status": "需复核",
                "code": item["code"], "message": item["message"],
                "item": self._item_public(batch, item),
            }

        # 冲突二：该读数本身已被采用，但同采样位置还有一条待复核的新上报
        pending = self._readings.get(reading.get("pending_review_reading_id") or "")
        if (
            pending is not None and pending["status"] == "待复核"
            and item["alternate_value"] != reading["value"]
        ):
            item["status"] = "需复核"
            item["code"] = "conflict"
            item["accepted_value"] = reading["value"]
            item["accepted_reading_id"] = reading["reading_id"]
            conflict = {
                "accepted_value": reading["value"],
                "accepted_reading_id": reading["reading_id"],
                "new_reading": self.reading_public(pending),
                "review_reading_id": pending["reading_id"],
                "reason": "同采样位置存在待复核的新读数",
            }
            item["conflict"] = conflict
            item["message"] = (
                f"同采样位置存在待复核的新读数 {pending['value']}，"
                f"当前实际接受原值为 {reading['value']}，请先复核新读数"
            )
            return {
                "ok": False, "item_id": item["item_id"],
                "reading_id": reading["reading_id"], "status": "需复核",
                "code": "conflict", "accepted_value": reading["value"],
                "accepted_reading_id": reading["reading_id"],
                "new_reading": self.reading_public(pending),
                "message": item["message"],
                "item": self._item_public(batch, item),
            }

        # 正常更正：原值进入历史，窗口按当前原值整体重算（不是累加差值）
        window = self._windows.get(reading["window_id"])
        before = window["result"] if window else None
        previous_value = reading["value"]
        new_value = item["alternate_value"]

        if new_value != previous_value:
            reading["history"].append({
                "value": previous_value,
                "source": reading["value_source"],
                "action": "被更正",
                "at": _now(),
                "note": f"更正批次 {batch['batch_id']}，行 {item['item_id']}",
                "batch_id": batch["batch_id"],
                "item_id": item["item_id"],
            })
            reading["value"] = new_value
            reading["value_source"] = "人工更正"
            reading["status"] = "已更正"
            reading["revision"] += 1
            after = self._recompute_window(
                reading["window_id"], batch_id=batch["batch_id"],
                item_id=item["item_id"], note="确认更正行后重算",
            )
        else:
            reading["status"] = "已更正"
            reading["value_source"] = "人工更正"
            after = before

        item["status"] = "已生效"
        item["code"] = "applied"
        item["message"] = (
            f"原值 {previous_value} 已更正为 {new_value}"
            if previous_value != new_value
            else f"替代值与当前值一致，窗口保持 {after}"
        )
        item["result_value"] = new_value
        item["accepted_value"] = new_value
        item["accepted_reading_id"] = reading["reading_id"]
        item["applied_at"] = item["applied_at"] or _now()
        item["window_result_before"] = before
        item["window_result_after"] = after
        item["conflict"] = None
        item["history"].append({
            "action": "生效",
            "at": item["applied_at"],
            "value": new_value,
            "window_before": before,
            "window_after": after,
        })
        return {
            "ok": True,
            "item_id": item["item_id"],
            "reading_id": reading["reading_id"],
            "status": "已生效",
            "code": "applied",
            "result_value": new_value,
            "accepted_value": new_value,
            "window_id": reading["window_id"],
            "window_result_before": before,
            "window_result_after": after,
            "window_result": after,
            "receipt_id": batch.get("receipt_id"),
            "message": item["message"],
            "item": self._item_public(batch, item),
        }

    def _fail_item(
        self, batch: dict[str, Any], item: dict[str, Any], code: str, message: str,
    ) -> dict[str, Any]:
        item["status"] = "失败"
        item["code"] = code
        item["message"] = message
        item["history"].append({"action": "提交失败", "at": _now(), "code": code})
        return {
            "ok": False, "item_id": item["item_id"],
            "reading_id": item.get("reading_id"), "status": "失败",
            "code": code, "message": message,
            "item": self._item_public(batch, item),
        }

    def _build_conflict(self, reading: dict[str, Any]) -> dict[str, Any] | None:
        accepted = self._accepted_at_position(reading)
        if accepted is None:
            return None
        pending = self._readings.get(accepted.get("pending_review_reading_id") or "")
        conflict = {
            "accepted_value": accepted["value"],
            "accepted_reading_id": accepted["reading_id"],
            "accepted_reading": self.reading_public(accepted),
            "new_reading": self.reading_public(pending or accepted),
            "reason": (
                f"读数 {reading['reading_id']} 已被同采样位置 "
                f"{reading['sample_position']} 的新上报覆盖"
            ),
        }
        if pending is not None:
            conflict["review_reading_id"] = pending["reading_id"]
        return conflict

    def _accepted_at_position(self, reading: dict[str, Any]) -> dict[str, Any] | None:
        for candidate in self._readings.values():
            if (
                candidate["reading_id"] != reading["reading_id"]
                and candidate["point_id"] == reading["point_id"]
                and candidate["sample_position"] == reading["sample_position"]
                and candidate["accepted"]
            ):
                return candidate
        superseded_by = self._readings.get(reading.get("superseded_by") or "")
        if superseded_by and superseded_by["accepted"]:
            return superseded_by
        return None

    def _refresh_receipt(self, batch: dict[str, Any]) -> None:
        receipt = batch["receipt"]
        if receipt is None:
            return
        # 已生效行永久保留：按 item_id 合并，不因为后续提交其他行而被覆盖
        rows = {row["item_id"]: row for row in receipt["items"]}
        for item in batch["items"]:
            reading = self._readings.get(item.get("reading_id") or "")
            row = {
                "item_id": item["item_id"],
                "reading_id": item.get("reading_id"),
                "device_id": item.get("device_id"),
                "point_id": item.get("point_id"),
                "sampling_identity": item.get("sampling_identity"),
                "original_value": item.get("original_value"),
                "replacement_value": item.get("alternate_value"),
                "result_value": item.get("result_value"),
                "accepted_value": item.get("accepted_value"),
                "accepted_reading_id": item.get("accepted_reading_id"),
                "status": item["status"],
                "code": item.get("code"),
                "message": item.get("message"),
                "applied_at": item.get("applied_at"),
                "window_id": item.get("window_id"),
                "window_result_before": item.get("window_result_before"),
                "window_result_after": item.get("window_result_after"),
                "current_reading_value": reading["value"] if reading else None,
            }
            existing = rows.get(item["item_id"])
            if existing and existing.get("status") == "已生效" and item["status"] == "已生效":
                # 成功行在回单中保持首次生效时的时间和窗口结果
                continue
            rows[item["item_id"]] = row
        receipt["items"] = list(rows.values())
        receipt["successful_items"] = [
            row for row in receipt["items"] if row["status"] == "已生效"
        ]
        receipt["pending_items"] = [
            row for row in receipt["items"] if row["status"] in ("需复核", "失败")
        ]
        receipt["summary"] = {
            "successful": len(receipt["successful_items"]),
            "pending": len(receipt["pending_items"]),
            "total": len(receipt["items"]),
        }

    # ------------------------------------------------------------------
    # 新上报 / 冲突复核
    # ------------------------------------------------------------------
    def record_reading(
        self, *, device_id: str, point_id: str, sampling_identity: str,
        value: Any, sampled_at: str | None = None,
        sample_position: str | None = None, window_id: str | None = None,
    ) -> dict[str, Any]:
        """接收一条新上报；同采样位置会与已有读数/更正产生可追溯的冲突。"""
        try:
            number = _number(value)
        except (TypeError, ValueError):
            return {"ok": False, "message": f"上报值 {value!r} 不是有效数值"}
        sampled_at = sampled_at or _now()
        sample_position = sample_position or sampling_identity
        window = self._windows.get(window_id) if window_id else None
        if window is None:
            window = self._window_for(point_id, device_id, sampled_at)
        if window is None:
            window = self._new_window(
                f"W-{point_id}-{sampled_at[:16].replace('-', '').replace(':', '')}-5m",
                device_id, point_id, sampled_at, sampled_at, granularity="5m",
            )
        if sampling_identity in {r["sampling_identity"] for r in self._readings.values()
                                 if r["point_id"] == point_id}:
            return {
                "ok": False, "code": "duplicate_sampling_identity",
                "message": f"采样身份 {sampling_identity} 已存在，不能重复接收",
            }

        existing = [
            r for r in self._readings.values()
            if r["point_id"] == point_id and r["sample_position"] == sample_position
        ]
        corrected_in_use = [
            r for r in existing
            if r["accepted"] and (r["value_source"] == "人工更正" or r["status"] == "已更正")
        ]
        reading = self._new_reading(
            device_id=device_id, point_id=point_id,
            sampling_identity=sampling_identity,
            sample_position=sample_position, sampled_at=sampled_at,
            value=number, window_id=window["window_id"],
            value_source="设备上报", status="有效", accepted=True,
        )

        if corrected_in_use:
            # 已使用的更正读数不能被新上报无痕挤掉：新读数挂起待复核
            current = corrected_in_use[0]
            reading["accepted"] = False
            reading["status"] = "待复核"
            reading["conflict_with"] = current["reading_id"]
            reading["history"].append({
                "action": "待复核",
                "at": sampled_at,
                "note": (
                    f"同采样位置已有生效更正读数 {current['value']}，"
                    "新上报不能直接替换，保留待复核"
                ),
                "conflict_with": current["reading_id"],
            })
            current["pending_review_reading_id"] = reading["reading_id"]
            return {
                "ok": True,
                "message": (
                    f"新上报 {number} 与同位置已使用读数 {current['value']} 冲突，"
                    "已转待复核"
                ),
                "reading": self.reading_public(reading),
                "accepted_value": current["value"],
                "accepted_reading_id": current["reading_id"],
                "review_required": True,
                "review_reading": self.reading_public(reading),
                "superseded": [],
                "window": self.window_public(window),
            }

        superseded = []
        for old in existing:
            if old["accepted"]:
                old["accepted"] = False
                old["status"] = "已被新上报覆盖"
                old["superseded_by"] = reading["reading_id"]
                old["history"].append({
                    "value": number,
                    "source": "设备上报",
                    "action": "被新上报覆盖",
                    "at": sampled_at,
                    "note": f"同采样位置收到新上报，旧读数保留可追溯",
                    "superseded_by": reading["reading_id"],
                })
                superseded.append(self.reading_public(old))
        reading["supersedes"] = [r["reading_id"] for r in superseded]

        # 已被更正的读数即使被覆盖，也要继续能给出“实际接受值”，并提示新读数
        corrected_before = [r for r in existing if r["value_source"] == "人工更正"]
        if corrected_before:
            current = corrected_before[0]
            reading["status"] = "待复核"
            reading["conflict_with"] = current["reading_id"]
            reading["history"].append({
                "action": "待复核",
                "at": sampled_at,
                "note": (
                    f"同采样位置已有生效更正读数 {current['value']}，"
                    "被更正的原值不能无痕消失，新上报保留待复核"
                ),
                "conflict_with": current["reading_id"],
            })
            current["pending_review_reading_id"] = reading["reading_id"]
            return {
                "ok": True,
                "message": (
                    f"新上报 {number} 已接收，与被更正的原值 {current['value']} 冲突，"
                    "已转待复核"
                ),
                "reading": self.reading_public(reading),
                "accepted_value": reading["value"],
                "accepted_reading_id": reading["reading_id"],
                "superseded": superseded,
                "review_required": True,
                "review_reading": self.reading_public(reading),
                "corrected_original_value": current["value"],
                "corrected_original_reading_id": current["reading_id"],
                "window": self.window_public(window),
                "window_result_before": window["result"],
                "window_result_after": window["result"],
            }
        reading["history"].append({
            "action": "接受",
            "at": sampled_at,
            "note": "新上报成为该采样位置的实际接受原值",
        })
        before = window["result"]
        after = self._recompute_window(
            window["window_id"], batch_id="REPORT", reading_id=reading["reading_id"],
            note="新上报覆盖后重算",
        )
        return {
            "ok": True,
            "message": f"新上报 {number} 已接受，覆盖同位置 {len(superseded)} 条旧读数",
            "reading": self.reading_public(reading),
            "accepted_value": reading["value"],
            "accepted_reading_id": reading["reading_id"],
            "review_required": False,
            "review_reading": None,
            "superseded": superseded,
            "window": self.window_public(window),
            "window_result_before": before,
            "window_result_after": after,
        }

    def review_reading(
        self, reading_id: str, decision: str, note: str | None = None,
    ) -> dict[str, Any]:
        reading = self._readings.get(reading_id)
        if reading is None:
            return {"ok": False, "message": f"读数 {reading_id} 不存在"}
        if reading["status"] != "待复核":
            return {
                "ok": False, "code": "not_pending_review",
                "message": f"读数 {reading_id} 当前状态为 {reading['status']}，不在待复核状态",
            }
        conflict_id = reading.get("conflict_with")
        current = self._readings.get(conflict_id or "")
        decision = decision.strip()
        if decision in ("accept_new", "采用新读数", "接受新读数"):
            if current is not None:
                current["pending_review_reading_id"] = None
                current["accepted"] = False
                current["status"] = "被复核新读数替代"
                current["superseded_by"] = reading["reading_id"]
                current["history"].append({
                    "value": reading["value"],
                    "action": "复核后被替代",
                    "at": _now(),
                    "note": note or "复核确认采用新读数",
                    "superseded_by": reading["reading_id"],
                })
            reading["accepted"] = True
            reading["status"] = "有效"
            reading["reviewed_at"] = _now()
            reading["history"].append({
                "action": "复核通过",
                "at": _now(),
                "note": note or "复核确认新上报有效",
            })
            window = self._windows.get(reading["window_id"])
            before = window["result"] if window else None
            after = self._recompute_window(
                reading["window_id"], batch_id="REVIEW", reading_id=reading_id,
                note="复核采用新读数后重算",
            )
            return {
                "ok": True, "message": "已采用新读数，相关窗口重算",
                "reading": self.reading_public(reading),
                "accepted_value": reading["value"],
                "window": self.window_public(window) if window else None,
                "window_result_before": before, "window_result_after": after,
            }
        if decision in ("keep_current", "reject_new", "保留原读数", "退回新读数"):
            if current is not None:
                current["pending_review_reading_id"] = None
            reading["accepted"] = False
            reading["status"] = "复核退回"
            reading["history"].append({
                "action": "复核退回",
                "at": _now(),
                "note": note or "保留已使用的原读数，新上报退回",
            })
            window = self._windows.get(reading["window_id"])
            return {
                "ok": True, "message": "已退回新读数，原读数继续使用",
                "reading": self.reading_public(reading),
                "accepted_value": current["value"] if current else None,
                "accepted_reading_id": current["reading_id"] if current else None,
                "window": self.window_public(window) if window else None,
            }
        return {
            "ok": False, "code": "invalid_decision",
            "message": "decision 仅支持 accept_new / keep_current",
        }

    def _window_for(
        self, point_id: str, device_id: str, sampled_at: str,
    ) -> dict[str, Any] | None:
        for window in self._windows.values():
            if (
                window["point_id"] == point_id
                and window["device_id"] == device_id
                and window["start"] <= sampled_at < window["end"]
            ):
                return window
        return None

    # ------------------------------------------------------------------
    # 窗口重算
    # ------------------------------------------------------------------
    def _recompute_window(
        self, window_id: str | None, *, batch_id: str | None = None,
        item_id: str | None = None, reading_id: str | None = None,
        note: str | None = None,
    ) -> Any:
        if not window_id or window_id not in self._windows:
            return None
        window = self._windows[window_id]
        accepted = [
            self._readings[rid] for rid in window["reading_ids"]
            if rid in self._readings and self._readings[rid]["accepted"]
        ]
        accepted.sort(key=lambda r: (r["sampled_at"], r["reading_id"]))
        values = [r["value"] for r in accepted]
        if not values:
            result = None
        elif window["agg_function"] == "max":
            result = max(values)
        elif window["agg_function"] == "min":
            result = min(values)
        elif window["agg_function"] == "sum":
            result = round(sum(values), 6)
        else:
            result = round(sum(values) / len(values), 6)
        before = window["result"]
        window["result"] = result
        window["revision"] += 1
        window["last_recomputed_at"] = _now()
        window["last_batch_id"] = batch_id
        window["recompute_history"].append({
            "batch_id": batch_id,
            "item_id": item_id,
            "reading_id": reading_id,
            "before": before,
            "after": result,
            "at": window["last_recomputed_at"],
            "note": note,
        })
        return result

    # ------------------------------------------------------------------
    # 值去向追踪
    # ------------------------------------------------------------------
    def trace_value(
        self, *, point_id: str | None = None, device_id: str | None = None,
        reading_id: str | None = None, value: Any = None,
    ) -> dict[str, Any]:
        targets = []
        if reading_id:
            target = self._readings.get(reading_id)
            if target:
                targets = [target]
        elif value is not None:
            try:
                number = _number(value)
            except (TypeError, ValueError):
                return {"found": False, "message": f"值 {value!r} 不是有效数值", "events": []}
            for reading in self._readings.values():
                if point_id and reading["point_id"] != point_id:
                    continue
                if device_id and reading["device_id"] != device_id:
                    continue
                hit = reading["value"] == number or reading["raw_value"] == number
                hit = hit or any(h.get("value") == number for h in reading["history"])
                if hit:
                    targets.append(reading)
        else:
            targets = [
                r for r in self._readings.values()
                if (not point_id or r["point_id"] == point_id)
                and (not device_id or r["device_id"] == device_id)
            ]
        if not targets:
            return {
                "found": False, "events": [], "readings": [],
                "windows": [], "correction_items": [],
            }

        positions = {(t["point_id"], t["sample_position"]) for t in targets}
        chain = [
            r for r in self._readings.values()
            if (r["point_id"], r["sample_position"]) in positions
        ]
        chain.sort(key=lambda r: (r["sampled_at"], r["reading_id"]))

        events: list[dict[str, Any]] = []
        for reading in chain:
            for entry in reading["history"]:
                event = {
                    "type": "reading",
                    "at": entry.get("at"),
                    "reading_id": reading["reading_id"],
                    "device_id": reading["device_id"],
                    "point_id": reading["point_id"],
                    "sampling_identity": reading["sampling_identity"],
                    "sample_position": reading["sample_position"],
                    "value": entry.get("value", reading["value"]),
                    "action": entry.get("action"),
                    "source": entry.get("source"),
                    "note": entry.get("note"),
                    "superseded_by": entry.get("superseded_by"),
                }
                events.append(event)
            events.append({
                "type": "reading_state",
                "at": reading["sampled_at"],
                "reading_id": reading["reading_id"],
                "value": reading["value"],
                "status": reading["status"],
                "accepted": reading["accepted"],
                "sampling_identity": reading["sampling_identity"],
            })

        correction_items = []
        for batch in self._batches.values():
            for item in batch["items"]:
                if item.get("reading_id") in {r["reading_id"] for r in chain}:
                    correction_items.append({
                        "batch_id": batch["batch_id"],
                        "receipt_id": batch["receipt_id"],
                        "item_id": item["item_id"],
                        "reading_id": item.get("reading_id"),
                        "original_value": item.get("original_value"),
                        "alternate_value": item.get("alternate_value"),
                        "status": item["status"],
                        "result_value": item.get("result_value"),
                        "accepted_value": item.get("accepted_value"),
                        "message": item.get("message"),
                        "applied_at": item.get("applied_at"),
                    })
                    events.append({
                        "type": "correction",
                        "at": item.get("applied_at") or batch.get("last_submitted_at") or batch["created_at"],
                        "batch_id": batch["batch_id"],
                        "item_id": item["item_id"],
                        "reading_id": item.get("reading_id"),
                        "value": item.get("alternate_value"),
                        "status": item["status"],
                        "accepted_value": item.get("accepted_value"),
                        "message": item.get("message"),
                    })

        windows = []
        window_ids = {r["window_id"] for r in chain}
        for window_id in window_ids:
            window = self._windows.get(window_id)
            if window:
                public = self.window_public(window)
                public["contains_accepted_value"] = any(
                    r["accepted"] and (
                        value is None or r["value"] == _number(value)
                    )
                    for r in chain if r["window_id"] == window_id
                )
                windows.append(public)

        accepted = [r for r in chain if r["accepted"]]
        accepted_reading = accepted[0] if len(accepted) == 1 else None
        events.sort(key=lambda e: (e.get("at") or "", e.get("type") or ""))
        return {
            "found": True,
            "point_id": targets[0]["point_id"],
            "device_id": targets[0]["device_id"],
            "sample_position": targets[0]["sample_position"],
            "accepted_value": accepted_reading["value"] if accepted_reading else None,
            "accepted_reading_id": accepted_reading["reading_id"] if accepted_reading else None,
            "accepted_reading": (
                self.reading_public(accepted_reading) if accepted_reading else None
            ),
            "events": events,
            "readings": [self.reading_public(r) for r in chain],
            "correction_items": correction_items,
            "windows": windows,
            "where_used": [
                {
                    "window_id": w["window_id"],
                    "result": w["result"],
                    "reading_values": [
                        v["value"] for v in w["values"] if v["accepted"]
                    ],
                    "revision": w["revision"],
                }
                for w in windows
            ],
        }


correction_service = CorrectionService()
