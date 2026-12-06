"""异常告警领域服务：告警关闭必须核对原派单的实际接单凭据或撤回依据，并驱动值班接班待办。"""
from __future__ import annotations

from app.services.acceptance import effective_acceptance
from app.services.base import BaseModuleService
from app.services.dispatch import find_dispatch
from app.services.duty import append_todo
from app.store import store


class AlertService(BaseModuleService):
    MODULE = "alert"
    ENTITY = "告警"
    OPERATION_TERM = "告警确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["告警编号", "告警类型", "告警时间", "原派单号", "处置状态", "关闭依据", "负责人", "附注"]
    REQUIRED_FIELDS = ["告警编号", "告警类型", "告警时间"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"告警确认": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def run_action(self, entry_id, action):
        with store.edit(self.MODULE, "dispatch", "acceptance", "duty"):
            return self._run_action(entry_id, action)

    def _run_action(self, entry_id, action):
        if action != "告警确认":
            return super()._run_action(entry_id, action)
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if entry["status"] == "已确认":
            return None, f"告警{entry['告警编号']}已关闭，不能重复确认"
        dispatch_no = str(entry.get("原派单号") or "").strip()
        if not dispatch_no:
            return None, "缺少原派单号，无法核验"
        basis = self._close_basis(dispatch_no)
        if basis is None:
            return None, f"原派单{dispatch_no}没有可追查的接单凭据或撤回依据，告警不能关闭"
        entry["关闭依据"] = basis
        entry["处置状态"] = "已关闭"
        entry["status"] = "已确认"
        entry["pending"] = False
        entry["abnormal"] = False
        append_todo(
            dispatch_no=dispatch_no,
            alert_no=entry.get("告警编号", ""),
            result=basis,
            owner=entry.get("负责人") or "值班员",
        )
        return entry, f"{self.ENTITY}已{action}：{basis}"

    @staticmethod
    def _close_basis(dispatch_no: str) -> str | None:
        """按通道派单恢复单核对原接收和重新分派：有生效接单给接单凭据，客户取消给撤回依据。"""
        current = effective_acceptance(dispatch_no)
        if current is not None:
            return (
                f"接单凭据：{current['凭据编号']}"
                f"（{current['接单来源']}，{current['接单编号']}）"
            )
        dispatch = find_dispatch(dispatch_no)
        if dispatch is not None and dispatch.get("status") == "已取消":
            return "撤回依据：客户取消派单"
        return None
