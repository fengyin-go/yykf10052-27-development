"""通道派单领域服务：登记派单、通道回执（原接收）与客户取消，保证一个原派单号最多一次生效接单。"""
from __future__ import annotations

from app.services.acceptance import append_acceptance, effective_acceptance
from app.services.base import BaseModuleService
from app.store import store


def find_dispatch(dispatch_no: str) -> dict | None:
    """按原派单号查派单，供恢复单、告警和值班待办核对。"""
    return next(
        (row for row in store.rows("dispatch") if row.get("派单编号") == dispatch_no),
        None,
    )


class DispatchService(BaseModuleService):
    MODULE = "dispatch"
    ENTITY = "派单"
    OPERATION_TERM = "派单确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["派单编号", "请求编号", "通道编号", "派单时间", "处置状态", "负责人", "附注"]
    REQUIRED_FIELDS = ["派单编号", "请求编号", "通道编号", "派单时间"]
    STATUS_ORDER = ["已派出", "已接单", "已完成", "已取消"]
    ACTION_RULES = {"登记回执": "已接单", "完成派单": "已完成", "客户取消": "已取消"}
    NEGATIVE_ACTIONS = []

    def _create_entry(self, values):
        dispatch_no = str(values.get("派单编号") or "").strip()
        if dispatch_no and find_dispatch(dispatch_no) is not None:
            return None, ["派单编号（已存在同名派单）"]
        entry, missing = super()._create_entry(values)
        if entry is not None and not entry.get("处置状态"):
            entry["处置状态"] = "待通道接收"
        return entry, missing

    def run_action(self, entry_id, action):
        with store.edit(self.MODULE, "acceptance"):
            return self._run_action(entry_id, action)

    def _run_action(self, entry_id, action):
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action == "登记回执":
            return self._receive_receipt(entry)
        if action == "客户取消":
            if entry["status"] in ("已完成", "已取消"):
                return None, f"派单{entry['派单编号']}已{entry['status']}，不能取消"
            entry["status"] = "已取消"
            entry["pending"] = False
            entry["处置状态"] = "客户取消"
            return entry, f"{self.ENTITY}已{action}"
        if action == "完成派单":
            if entry["status"] != "已接单":
                return None, f"派单{entry['派单编号']}尚未接单，不能完成"
            entry["status"] = "已完成"
            entry["pending"] = False
            entry["处置状态"] = "已完成"
            return entry, f"{self.ENTITY}已{action}"
        return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

    def _receive_receipt(self, entry):
        """通道接收回执（原接收）送达：已取消/已完成不再受理；已有生效接单时只留作废凭据。"""
        dispatch_no = entry["派单编号"]
        if entry["status"] == "已取消":
            return None, f"派单{dispatch_no}已取消，通道回执不再登记"
        if entry["status"] == "已完成":
            return None, f"派单{dispatch_no}已完成，通道回执不再登记"
        current = effective_acceptance(dispatch_no)
        if current is not None:
            append_acceptance(
                dispatch_no=dispatch_no,
                source="原接收",
                note=f"迟到回执：生效接单为{current['接单编号']}（{current['接单来源']}），本次作废",
                owner=entry.get("负责人", ""),
                status="已作废",
            )
            entry["处置状态"] = f"原接收迟到，维持{current['接单来源']}接单"
            return entry, (
                f"原接收迟到：{dispatch_no}已有生效接单{current['接单编号']}"
                f"（{current['接单来源']}），本次回执作废登记"
            )
        acc = append_acceptance(
            dispatch_no=dispatch_no,
            source="原接收",
            note="通道回执登记",
            owner=entry.get("负责人", ""),
        )
        entry["status"] = "已接单"
        entry["处置状态"] = "原接收已接单"
        return entry, f"通道回执已登记，{dispatch_no}接单生效（{acc['接单编号']}）"
