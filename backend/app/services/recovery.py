"""派单恢复领域服务：超时恢复单的受理、完成、中断与重投；受理时核对原接收与重新分派两个来源。"""
from __future__ import annotations

from app.services.acceptance import append_acceptance, effective_acceptance
from app.services.base import BaseModuleService
from app.services.dispatch import find_dispatch
from app.store import store


class RecoveryService(BaseModuleService):
    MODULE = "recovery"
    ENTITY = "恢复单"
    OPERATION_TERM = "恢复受理"
    ACTION_HOLD = None
    LIST_FIELDS = ["恢复单号", "原派单号", "发起时间", "核对结果", "负责人", "附注"]
    REQUIRED_FIELDS = ["恢复单号", "原派单号", "发起时间"]
    STATUS_ORDER = ["待受理", "已受理", "已完成", "已中断"]
    ACTION_RULES = {"受理恢复": "已受理", "完成恢复": "已完成", "中断恢复": "已中断", "重投恢复": "待受理"}
    NEGATIVE_ACTIONS = ["中断恢复"]

    def after_create(self, entry):
        entry["核对历史"] = []
        if not entry.get("核对结果"):
            entry["核对结果"] = "待核对"

    def run_action(self, entry_id, action):
        with store.edit(self.MODULE, "dispatch", "acceptance"):
            return self._run_action(entry_id, action)

    def _run_action(self, entry_id, action):
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action == "受理恢复":
            if entry["status"] != "待受理":
                return None, f"恢复单{entry['恢复单号']}当前为{entry['status']}，不能受理"
            self._reconcile(entry)
            entry["status"] = "已受理"
            entry["pending"] = True
            return entry, f"恢复单已受理：{entry['核对结果']}"
        if action == "完成恢复":
            if entry["status"] != "已受理":
                return None, f"恢复单{entry['恢复单号']}尚未受理，不能完成"
            entry["status"] = "已完成"
            entry["pending"] = False
            return entry, f"{self.ENTITY}已{action}"
        if action == "中断恢复":
            if entry["status"] not in ("待受理", "已受理"):
                return None, f"恢复单{entry['恢复单号']}当前为{entry['status']}，不能中断"
            entry["status"] = "已中断"
            entry["pending"] = False
            entry["abnormal"] = True
            return entry, f"{self.ENTITY}已{action}"
        if action == "重投恢复":
            if entry["status"] != "已中断":
                return None, f"恢复单{entry['恢复单号']}未中断，不能重投"
            entry["status"] = "待受理"
            entry["pending"] = True
            entry["abnormal"] = False
            return entry, f"{self.ENTITY}已{action}，核对历史保留可重查"
        return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

    def _reconcile(self, entry):
        """受理时核对原接收与重新分派：客户取消不再派单；已有生效接单不再占用。"""
        dispatch_no = entry["原派单号"]
        history = entry.setdefault("核对历史", [])
        dispatch = find_dispatch(dispatch_no)
        if dispatch is None:
            entry["核对结果"] = f"原派单{dispatch_no}不存在"
            entry["abnormal"] = True
            history.append({"来源": "原接收", "处理": "重查派单", "结果": "原派单不存在"})
            return
        if dispatch.get("status") == "已取消":
            entry["核对结果"] = "客户已取消：不再产生新接单"
            history.append({"来源": "原接收", "处理": "重查派单", "结果": "派单已取消"})
            history.append({"来源": "重新分派", "处理": "终止", "结果": "客户取消，恢复不再派单"})
            return
        current = effective_acceptance(dispatch_no)
        if current is not None:
            entry["核对结果"] = (
                f"已有生效接单：{current['接单编号']}（{current['接单来源']}），不再占用"
            )
            history.append(
                {
                    "来源": current["接单来源"],
                    "处理": "重查接单",
                    "结果": f"生效接单{current['接单编号']}仍有效，未新增占用",
                }
            )
            return
        acc = append_acceptance(
            dispatch_no=dispatch_no,
            source="恢复重派",
            note=f"恢复单{entry['恢复单号']}超时重派",
            owner=entry.get("负责人", ""),
        )
        dispatch["status"] = "已接单"
        dispatch["处置状态"] = "恢复重派已接单"
        entry["核对结果"] = f"恢复重派接单：{acc['接单编号']}"
        history.append({"来源": "原接收", "处理": "重查接单", "结果": "无生效接单"})
        history.append({"来源": "重新分派", "处理": "重派", "结果": f"生效接单{acc['接单编号']}"})
