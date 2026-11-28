"""栖息地调查领域服务：提交报告时产出放归地可用结论，并同步到放归待办。

字段扩展：
  - 拟放归小片区：报告的现场范围，必须与拟放归片区完全一致才可作为放归依据
  - 适配物种：报告证明适配的物种，与救护对象核对
  - 报告有效期至：结论有效期，超期即不可作为现行放归依据
  - 放归地可用结论：报告提交后由领域逻辑推导并落库的结论
"""
from __future__ import annotations

from app.release_workflow import (
    REPORTED_STATUS,
    derive_survey_conclusion,
    sync_open_intakes,
)
from app.services.base import BaseModuleService


class HabitatSurveyService(BaseModuleService):
    MODULE = "habitat_survey"
    ENTITY = "调查数据"
    OPERATION_TERM = "开始调查"
    LIST_FIELDS = [
        "调查区域", "植被类型", "水源距离", "人为干扰", "食物丰富度",
        "调查人", "调查日期", "拟放归小片区", "适配物种", "报告有效期至",
        "放归地可用结论", "备注说明",
    ]
    REQUIRED_FIELDS = ["调查区域", "植被类型", "水源距离"]
    REPORT_REQUIRED_FIELDS = ["拟放归小片区", "适配物种", "报告有效期至"]
    STATUS_ORDER = ["待调查", "调查中", "已报告", "需复查"]
    ACTION_RULES = {"开始调查": "调查中", "提交报告": "已报告", "申请复查": "需复查"}
    NEGATIVE_ACTIONS = []

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = self.get_entry(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

        if action == "提交报告":
            missing = [
                field for field in self.REPORT_REQUIRED_FIELDS
                if not str(entry.get(field) or "").strip()
            ]
            if missing:
                return None, f"提交放归地可用结论报告缺少字段：{'、'.join(missing)}"
            entry["status"] = REPORTED_STATUS
            entry["pending"] = False
            entry["abnormal"] = False
            verdict = derive_survey_conclusion(entry)
            if verdict["可用"]:
                entry["放归地可用结论"] = "放归地可用"
                message = "报告已提交并给出放归地可用结论，结论已同步到放归待办"
            else:
                entry["放归地可用结论"] = verdict["结论"]
                message = f"报告已提交但暂不具备放归条件：{verdict['原因']}"
            # 调查结论同步到所有在途放归受理（放归待办）
            synced = sync_open_intakes()
            if synced:
                message += f"；已同步 {len(synced)} 张放归受理单"
            return entry, message

        entry["status"] = target
        entry["pending"] = target != self.STATUS_ORDER[-1]
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        if action == "申请复查":
            entry["放归地可用结论"] = "需复查（结论暂停使用）"
            sync_open_intakes()
        return entry, f"{self.ENTITY}已{action}"

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super().create_entry(values)
        if entry is not None:
            entry.setdefault("放归地可用结论", "待调查")
        return entry, missing

    def update_release_fields(self, entry_id: int, values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        """补录/修订放归核定材料：现场范围、适配物种、有效期。

        已报告记录修订后重新推导结论并同步放归待办，保证结论始终反映最新材料。
        """
        entry = self.get_entry(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        for field in ("拟放归小片区", "适配物种", "报告有效期至", "备注说明"):
            if field in values and str(values.get(field) or "").strip():
                entry[field] = str(values[field]).strip()
        if entry.get("status") == REPORTED_STATUS:
            verdict = derive_survey_conclusion(entry)
            entry["放归地可用结论"] = "放归地可用" if verdict["可用"] else verdict["结论"]
            sync_open_intakes()
        return entry, "放归核定材料已更新"
