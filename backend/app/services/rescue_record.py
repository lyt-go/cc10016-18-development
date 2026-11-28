"""救护记录领域服务：状态只能逐级流转，放归必须走放归工作流的结论核对。

约定：
  - 已康复不等于可放归：确认放归动作不再直接改状态，必须先提交放归受理并取得
    放归地可用结论，由 /api/cross/release/.../confirm 核对现场范围与放归对象。
  - 状态不允许跳级（待救护 → 救护中 → 已康复），已放归为终态。
"""
from __future__ import annotations

from app.services.base import BaseModuleService


class RescueRecordService(BaseModuleService):
    MODULE = "rescue_record"
    ENTITY = "救护档案"
    OPERATION_TERM = "开始救护"
    LIST_FIELDS = ["救护对象", "发现地点", "伤病情況", "救护措施", "康复状态", "救护人", "救护日期", "备注说明"]
    REQUIRED_FIELDS = ["救护对象", "发现地点", "伤病情況"]
    STATUS_ORDER = ["待救护", "救护中", "已康复", "已放归"]
    ACTION_RULES = {"开始救护": "救护中", "记录康复": "已康复", "确认放归": "已放归"}
    NEGATIVE_ACTIONS = []

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = self.get_entry(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

        if action == "确认放归":
            return None, (
                "不能直接确认放归：请先提交放归受理，取得覆盖拟放归小片区的"
                "「放归地可用」结论，再由放归工作流确认接口核对现场范围与实际放归对象")

        current_index = (
            self.STATUS_ORDER.index(entry["status"])
            if entry["status"] in self.STATUS_ORDER else -1
        )
        target_index = self.STATUS_ORDER.index(target)
        if target_index != current_index + 1:
            return None, (
                f"状态只能逐级流转：当前「{entry['status']}」不能直接{action}，"
                f"已康复也不能跳过放归受理直接放归")

        entry["status"] = target
        entry["pending"] = target != self.STATUS_ORDER[-1]
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        return entry, f"{self.ENTITY}已{action}"
