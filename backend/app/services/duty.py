"""值班待办领域服务：告警处置核对结果驱动接班待办，值班员按原派单号接手并核查。"""
from __future__ import annotations

from app.services.acceptance import effective_acceptance
from app.services.base import BaseModuleService
from app.services.dispatch import find_dispatch
from app.store import store


def append_todo(*, dispatch_no: str, alert_no: str, result: str, owner: str) -> dict:
    """告警关闭时按实际处置核对结果生成接班待办。"""
    rows = store.rows("duty")
    entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
    entry.update(
        {
            "待办编号": f"HD-{entry['id']:04d}",
            "原派单号": dispatch_no,
            "关联告警": alert_no,
            "核对结果": result,
            "接班人": owner,
            "附注": "告警关闭自动生成",
            "status": "待接班",
            "pending": True,
            "abnormal": False,
        }
    )
    rows.append(entry)
    return entry


class DutyService(BaseModuleService):
    MODULE = "duty"
    ENTITY = "值班待办"
    OPERATION_TERM = "待办接手"
    ACTION_HOLD = None
    LIST_FIELDS = ["待办编号", "原派单号", "关联告警", "核对结果", "接班人", "附注"]
    REQUIRED_FIELDS = ["待办编号", "原派单号"]
    STATUS_ORDER = ["待接班", "已接手", "已核查", "已归档"]
    ACTION_RULES = {"接手待办": "已接手", "核查派单": "已核查", "归档待办": "已归档"}
    NEGATIVE_ACTIONS = []

    def run_action(self, entry_id, action):
        with store.edit(self.MODULE, "dispatch", "acceptance"):
            return self._run_action(entry_id, action)

    def _run_action(self, entry_id, action):
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action == "接手待办":
            if entry["status"] != "待接班":
                return None, f"待办{entry['待办编号']}当前为{entry['status']}，不能接手"
            entry["status"] = "已接手"
            return entry, f"{self.ENTITY}已{action}"
        if action == "核查派单":
            if entry["status"] != "已接手":
                return None, f"待办{entry['待办编号']}请先接手再核查"
            dispatch_no = entry["原派单号"]
            dispatch = find_dispatch(dispatch_no)
            current = effective_acceptance(dispatch_no)
            parts = [f"核查：派单{dispatch_no}{dispatch['status'] if dispatch else '不存在'}"]
            if current is not None:
                parts.append(f"生效接单{current['接单编号']}（{current['接单来源']}）")
            else:
                parts.append("无生效接单")
            entry["核对结果"] = "；".join(parts)
            entry["status"] = "已核查"
            entry["pending"] = False
            return entry, f"{self.ENTITY}已{action}：{entry['核对结果']}"
        if action == "归档待办":
            if entry["status"] != "已核查":
                return None, f"待办{entry['待办编号']}核查完成后才能归档"
            entry["status"] = "已归档"
            entry["pending"] = False
            return entry, f"{self.ENTITY}已{action}"
        return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
