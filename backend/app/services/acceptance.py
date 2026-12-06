"""通道接单领域服务：一个原派单号最多保留一次生效接单，迟到的重复回执只留作废凭据。"""
from __future__ import annotations

from datetime import datetime

from app.services.base import BaseModuleService
from app.store import store


def effective_acceptance(dispatch_no: str) -> dict | None:
    """按原派单号找当前生效的通道接单，没有则返回 None。"""
    return next(
        (
            row
            for row in store.rows("acceptance")
            if row.get("原派单号") == dispatch_no and row.get("status") == "生效"
        ),
        None,
    )


def append_acceptance(
    *, dispatch_no: str, source: str, note: str, owner: str = "", status: str = "生效"
) -> dict:
    """追加一条通道接单记录；调用方需先保证同一原派单号不会重复生效。"""
    rows = store.rows("acceptance")
    entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
    entry.update(
        {
            "接单编号": f"AC-{entry['id']:04d}",
            "原派单号": dispatch_no,
            "接单来源": source,
            "接单时间": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "凭据编号": f"EV-{entry['id']:04d}",
            "负责人": owner,
            "附注": note,
            "status": status,
            "pending": False,
            "abnormal": status != "生效",
        }
    )
    rows.append(entry)
    return entry


class AcceptanceService(BaseModuleService):
    MODULE = "acceptance"
    ENTITY = "接单"
    OPERATION_TERM = "接单确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["接单编号", "原派单号", "接单来源", "接单时间", "凭据编号", "负责人", "附注"]
    REQUIRED_FIELDS = ["接单编号", "原派单号", "接单来源", "接单时间"]
    STATUS_ORDER = ["生效", "已作废"]
    ACTION_RULES = {"作废接单": "已作废"}
    NEGATIVE_ACTIONS = ["作废接单"]

    def _create_entry(self, values):
        dispatch_no = str(values.get("原派单号") or "").strip()
        if dispatch_no and effective_acceptance(dispatch_no) is not None:
            return None, ["原派单号（已存在生效接单，不能重复占用）"]
        return super()._create_entry(values)
