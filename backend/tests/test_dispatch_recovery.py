# 跨模块测试-超时派单恢复与告警核对
# 场景：签名通道没有超时派单查回，值班员按原派单号核实结果并从异常告警接手；
# 一个原派单号最多一次生效接单，告警关闭必须凭接单凭据或撤回依据。
import pytest

from app.store import store
from app.services import SERVICES


@pytest.fixture(autouse=True)
def fresh_store(tmp_path, monkeypatch):
    """每个用例一套全新的种子数据，互不影响。"""
    monkeypatch.setenv("WORKBENCH_DB", str(tmp_path / "workbench.sqlite3"))
    store.__init__()
    yield


@pytest.fixture
def svc():
    return {
        "dispatch": SERVICES["dispatch"],
        "acceptance": SERVICES["acceptance"],
        "recovery": SERVICES["recovery"],
        "alert": SERVICES["alert"],
        "duty": SERVICES["duty"],
    }


def _publish(svc, dispatch_no, request_no="REQU-9001"):
    """发布新派单。"""
    entry, missing = svc["dispatch"].create_entry(
        {
            "派单编号": dispatch_no,
            "请求编号": request_no,
            "通道编号": "CHAN-0001",
            "派单时间": "2026-12-06",
            "负责人": "告警员",
        }
    )
    assert entry is not None, f"派单{dispatch_no}登记失败：{missing}"
    assert entry["status"] == "已派出"
    return entry


def _raise_alert(svc, alert_no, dispatch_no):
    """告警员超时后登记异常告警。"""
    entry, missing = svc["alert"].create_entry(
        {
            "告警编号": alert_no,
            "告警类型": "派单超时",
            "告警时间": "2026-12-06",
            "原派单号": dispatch_no,
            "负责人": "告警员",
        }
    )
    assert entry is not None, f"告警{alert_no}登记失败：{missing}"
    return entry


def _start_recovery(svc, recovery_no, dispatch_no):
    """告警员超时后发起恢复单。"""
    entry, missing = svc["recovery"].create_entry(
        {
            "恢复单号": recovery_no,
            "原派单号": dispatch_no,
            "发起时间": "2026-12-06",
            "负责人": "告警员",
        }
    )
    assert entry is not None, f"恢复单{recovery_no}登记失败：{missing}"
    return entry


def _acceptances(dispatch_no):
    return [
        row for row in store.rows("acceptance") if row.get("原派单号") == dispatch_no
    ]


def _effective(dispatch_no):
    return [row for row in _acceptances(dispatch_no) if row.get("status") == "生效"]


class TestTimeoutDispatchRecovery:
    def test_d34_no_reply_but_accepted_alert_closes_with_evidence(self, svc):
        """场景一：发布新的 D34，没有回包但通道已接单，告警查到接单凭据后关闭。"""
        dispatch = _publish(svc, "D34")
        alert = _raise_alert(svc, "ALER-D34", "D34")

        # 没有回包、也没有接单凭据时，告警不能关闭
        result, message = svc["alert"].run_action(alert["id"], "告警确认")
        assert result is None
        assert "接单凭据或撤回依据" in message

        # 告警员超时后发起恢复，派单端受理恢复单，通道重派后接单
        recovery = _start_recovery(svc, "R-D34", "D34")
        recovery, message = svc["recovery"].run_action(recovery["id"], "受理恢复")
        assert recovery["status"] == "已受理"
        assert "恢复重派接单" in recovery["核对结果"]

        effective = _effective("D34")
        assert len(effective) == 1
        assert effective[0]["接单来源"] == "恢复重派"

        # 告警查到接单凭据后可以关闭，关闭依据可追查
        alert, message = svc["alert"].run_action(alert["id"], "告警确认")
        assert alert is not None and alert["status"] == "已确认"
        assert alert["处置状态"] == "已关闭"
        assert effective[0]["凭据编号"] in alert["关闭依据"]
        assert effective[0]["接单编号"] in alert["关闭依据"]
        assert "恢复重派" in alert["关闭依据"]

        # 实际处置核对结果驱动接班待办，值班员可按原派单号查到
        todos = [
            row for row in store.rows("duty") if row.get("原派单号") == "D34"
        ]
        assert len(todos) == 1
        assert todos[0]["status"] == "待接班"
        assert todos[0]["关联告警"] == "ALER-D34"
        assert todos[0]["核对结果"] == alert["关闭依据"]

    def test_d35_cancelled_before_recovery_gets_no_new_acceptance(self, svc):
        """场景二：取消 D35 后触发恢复，D35 没有新的接单记录。"""
        dispatch = _publish(svc, "D35", request_no="REQU-9002")
        dispatch, message = svc["dispatch"].run_action(dispatch["id"], "客户取消")
        assert dispatch["status"] == "已取消"

        recovery = _start_recovery(svc, "R-D35", "D35")
        recovery, message = svc["recovery"].run_action(recovery["id"], "受理恢复")
        assert recovery["status"] == "已受理"
        assert "客户已取消" in recovery["核对结果"]

        # 客户取消的请求不能靠超时恢复获得新接单
        assert _acceptances("D35") == []

        # 告警凭撤回依据关闭
        alert = _raise_alert(svc, "ALER-D35", "D35")
        alert, message = svc["alert"].run_action(alert["id"], "告警确认")
        assert alert is not None and alert["status"] == "已确认"
        assert alert["关闭依据"] == "撤回依据：客户取消派单"

    def test_d34_late_original_receive_keeps_single_effective_acceptance(self, svc):
        """场景三：D34 恢复先受理、原接收随后回来，只允许一份生效接单。"""
        dispatch = _publish(svc, "D34")
        alert = _raise_alert(svc, "ALER-D34", "D34")
        recovery = _start_recovery(svc, "R-D34", "D34")

        # 恢复先受理，恢复重派接单生效
        recovery, _ = svc["recovery"].run_action(recovery["id"], "受理恢复")
        assert "恢复重派接单" in recovery["核对结果"]

        # 派单端跑完恢复前，第一次接收结果（原接收）迟到送达
        dispatch, message = svc["dispatch"].run_action(dispatch["id"], "登记回执")
        assert "原接收迟到" in message

        # 不能同时有两份生效接单：恢复重派保持生效，迟到回执作废留痕
        all_rows = _acceptances("D34")
        effective = _effective("D34")
        assert len(all_rows) == 2
        assert len(effective) == 1
        assert effective[0]["接单来源"] == "恢复重派"
        voided = [row for row in all_rows if row["status"] == "已作废"]
        assert len(voided) == 1
        assert voided[0]["接单来源"] == "原接收"
        assert effective[0]["接单编号"] in voided[0]["附注"]

        # 通用登记入口同样拒绝第二份生效接单
        dup, missing = svc["acceptance"].create_entry(
            {
                "接单编号": "AC-9001",
                "原派单号": "D34",
                "接单来源": "原接收",
                "接单时间": "2026-12-06",
            }
        )
        assert dup is None

        # 告警端关闭理由指向唯一生效接单的归属（恢复重派）
        alert, message = svc["alert"].run_action(alert["id"], "告警确认")
        assert alert is not None and alert["status"] == "已确认"
        assert effective[0]["接单编号"] in alert["关闭依据"]
        assert "恢复重派" in alert["关闭依据"]
        assert voided[0]["接单编号"] not in alert["关闭依据"]

    def test_d34_recovery_retry_idempotent_and_history_restorable(self, svc):
        """场景四：恢复中断后重投，重查两个来源，不添第二笔占用，告警结果能复原。"""
        dispatch = _publish(svc, "D34")
        alert = _raise_alert(svc, "ALER-D34", "D34")
        recovery = _start_recovery(svc, "R-D34", "D34")

        # 第一次受理：恢复重派接单生效
        recovery, _ = svc["recovery"].run_action(recovery["id"], "受理恢复")
        first = _effective("D34")
        assert len(first) == 1
        first_no = first[0]["接单编号"]

        # 恢复中断后重试：核对历史保留，两个来源的处理仍可重查
        recovery, _ = svc["recovery"].run_action(recovery["id"], "中断恢复")
        assert recovery["status"] == "已中断"
        sources = {item["来源"] for item in recovery["核对历史"]}
        assert {"原接收", "重新分派"} <= sources

        recovery, _ = svc["recovery"].run_action(recovery["id"], "重投恢复")
        assert recovery["status"] == "待受理"
        recovery, message = svc["recovery"].run_action(recovery["id"], "受理恢复")
        assert recovery["status"] == "已受理"
        assert "不再占用" in recovery["核对结果"]

        # 查 D34 的最初派单和恢复历史：仍只有一笔生效接单，且是同一笔
        dispatch = svc["dispatch"].get_entry(dispatch["id"])
        assert dispatch["status"] == "已接单"
        assert len(_effective("D34")) == 1
        assert _effective("D34")[0]["接单编号"] == first_no
        assert len(_acceptances("D34")) == 1
        sources = {item["来源"] for item in recovery["核对历史"]}
        assert {"原接收", "重新分派"} <= sources

        # 告警结果能复原：同一原派单号关闭依据仍是同一笔接单凭据
        alert, _ = svc["alert"].run_action(alert["id"], "告警确认")
        assert alert["status"] == "已确认"
        assert first_no in alert["关闭依据"]
        again = _raise_alert(svc, "ALER-D34-2", "D34")
        again, _ = svc["alert"].run_action(again["id"], "告警确认")
        assert again["关闭依据"] == alert["关闭依据"]

    def test_duty_officer_takes_over_and_verifies_by_dispatch_no(self, svc):
        """值班员从异常告警接手未完成派单，并按原派单号核查。"""
        dispatch = _publish(svc, "D36", request_no="REQU-9003")
        alert = _raise_alert(svc, "ALER-D36", "D36")
        recovery = _start_recovery(svc, "R-D36", "D36")
        svc["recovery"].run_action(recovery["id"], "受理恢复")
        alert, _ = svc["alert"].run_action(alert["id"], "告警确认")

        # 告警关闭后产生接班待办，值班员按原派单号接手
        todos, total = svc["duty"].list_entries(
            filters={"原派单号": "D36"}, page=1, size=20
        )
        assert total == 1
        todo = todos[0]
        assert todo["status"] == "待接班"

        todo, message = svc["duty"].run_action(todo["id"], "接手待办")
        assert todo["status"] == "已接手"

        # 值班员按原派单号核查：派单状态与生效接单归属都能核对
        todo, message = svc["duty"].run_action(todo["id"], "核查派单")
        assert todo["status"] == "已核查"
        assert "派单D36已接单" in todo["核对结果"]
        effective = _effective("D36")
        assert len(effective) == 1
        assert effective[0]["接单编号"] in todo["核对结果"]

        todo, message = svc["duty"].run_action(todo["id"], "归档待办")
        assert todo["status"] == "已归档"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
