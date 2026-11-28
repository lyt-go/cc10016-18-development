"""放归工作流测试：救护记录 × 栖息地调查 × 实际放归的跨模块规则。

覆盖业务约定：
  - 放归受理能识别材料缺失、调查中、同名地域范围不符、适配物种不符、结论过期
  - 一次受理有且仅有一个可执行放归结论；甲区晚到补报只能备用接办
  - 确认放归同时核对结论现场范围与实际放归对象，同一只动物只能放归一次
  - 已放归历史的调查依据按当时范围快照保留，可回查实际投放地点
  - 已康复不能跳过放归受理直接放归，状态只能逐级流转

隔离说明：18 张业务表是跨用例共享的内存仓库，因此每个测试类用唯一的片区
命名空间（area 前缀），避免不同用例造出同片区报告而互相干扰。

运行：python3 -m pytest backend/tests/test_release_workflow.py -v
或：python3 backend/tests/test_release_workflow.py
"""
from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import release_workflow as rw
from app.release_workflow import (
    confirm_release,
    evaluate_candidate,
    get_intake,
    get_release,
    release_store,
    reset_release_store,
    submit_release_intake,
)
from app.services import service_for
from app.store import store

AS_OF = date(2026, 11, 28)


class ReleaseWorkflowTestBase(unittest.TestCase):
    """每个用例从干净的放归专项仓库开始；业务表用唯一片区前缀避免互相污染。"""

    area = "T"  # 子类覆盖为各自唯一命名空间

    def setUp(self) -> None:
        reset_release_store()
        self.rescue_svc = service_for("rescue_record")
        self.hab_svc = service_for("habitat_survey")
        # 重新播种历史放归样例（reset 会清空专项仓库，方法本身幂等）
        release_store._seed_history()
        # 新建一只逐级康复的动物
        entry, missing = self.rescue_svc.create_entry({
            "救护对象": f"{self.area}测试穿山甲", "发现地点": "城郊林地",
            "伤病情況": "前肢外伤",
        })
        self.assertFalse(missing)
        self.rescue_id = entry["id"]
        self.animal = f"{self.area}测试穿山甲"
        self.rescue_svc.run_action(self.rescue_id, "开始救护")
        self.rescue_svc.run_action(self.rescue_id, "记录康复")
        self.assertEqual(store.find("rescue_record", self.rescue_id)["status"], "已康复")

    def region(self, name: str) -> str:
        return f"{self.area}-{name}"

    def subarea(self, name: str) -> str:
        return f"{self.area}-{name}"

    def make_survey(self, region: str, subarea: str, species: str,
                    valid_until: str) -> int:
        created, missing = self.hab_svc.create_entry({
            "调查区域": region, "植被类型": "阔叶林", "水源距离": "500米",
        })
        self.assertFalse(missing)
        started, message = self.hab_svc.run_action(created["id"], "开始调查")
        self.assertIsNotNone(started, message)
        survey_id = started["id"]
        row = store.find("habitat_survey", survey_id)
        row["拟放归小片区"] = subarea
        row["适配物种"] = species
        row["报告有效期至"] = valid_until
        return survey_id

    def submit_report(self, survey_id: int) -> None:
        entry, message = self.hab_svc.run_action(survey_id, "提交报告")
        self.assertIsNotNone(entry, message)
        self.assertEqual(store.find("habitat_survey", survey_id)["status"], "已报告")


class TestRescueStatusGuard(ReleaseWorkflowTestBase):
    """状态流转护栏：不可跳级、康复不等于可放归。"""

    area = "G"

    def test_status_moves_step_by_step(self):
        entry, _ = self.rescue_svc.create_entry({
            "救护对象": f"{self.area}跳级动物", "发现地点": "x", "伤病情況": "y",
        })
        result, message = self.rescue_svc.run_action(entry["id"], "记录康复")
        self.assertIsNone(result)
        self.assertIn("逐级流转", message)

    def test_direct_confirm_release_blocked(self):
        result, message = self.rescue_svc.run_action(self.rescue_id, "确认放归")
        self.assertIsNone(result)
        self.assertIn("放归受理", message)
        self.assertEqual(store.find("rescue_record", self.rescue_id)["status"], "已康复")

    def test_only_recovered_animal_can_apply(self):
        entry, _ = self.rescue_svc.create_entry({
            "救护对象": f"{self.area}未康复动物", "发现地点": "x", "伤病情況": "y",
        })
        with self.assertRaises(ValueError) as ctx:
            submit_release_intake(entry["id"], [
                {"区域": self.region("乙区"), "拟放归小片区": self.subarea("乙区-东沟")}])
        self.assertIn("只有已康复动物才能提交放归受理", str(ctx.exception))

    def test_already_released_animal_cannot_reapply(self):
        # 走完一次放归后，同一只动物再次提交受理必须被拒绝
        sid = self.make_survey(self.region("乙区"), self.subarea("乙区-东沟"),
                               self.animal, "2027-12-31")
        self.submit_report(sid)
        intake = submit_release_intake(self.rescue_id, [
            {"区域": self.region("乙区"), "拟放归小片区": self.subarea("乙区-东沟")}])
        confirm_release(intake["id"],
                        actual_region=self.region("乙区"),
                        actual_subarea=self.subarea("乙区-东沟"),
                        actual_object=self.animal)
        with self.assertRaises(ValueError) as ctx:
            submit_release_intake(self.rescue_id, [
                {"区域": self.region("乙区"), "拟放归小片区": self.subarea("乙区-东沟")}])
        self.assertIn("只能确认一次放归", str(ctx.exception))


class TestCandidateEvaluation(ReleaseWorkflowTestBase):
    """候选区材料状态识别。"""

    area = "C"

    def test_missing_material(self):
        verdict = evaluate_candidate(
            self.animal, self.region("无人区"), self.subarea("无人区-一号片"), as_of=AS_OF)
        self.assertEqual(verdict["结论"], rw.材料缺失)
        self.assertFalse(verdict["可执行"])

    def test_in_progress_survey_is_not_conclusion(self):
        self.make_survey(self.region("甲区"), self.subarea("甲区-一号片"),
                         self.animal, "2027-12-31")
        verdict = evaluate_candidate(
            self.animal, self.region("甲区"), self.subarea("甲区-一号片"), as_of=AS_OF)
        self.assertEqual(verdict["结论"], rw.调查中)
        self.assertFalse(verdict["可执行"])

    def test_same_named_region_report_cannot_substitute(self):
        # 同名地域但只覆盖另一片区的已报告材料，不能代用（目标片区无在途调查）
        other = self.make_survey(self.region("同名区"), self.subarea("同名区-二号片"),
                                 self.animal, "2027-12-31")
        self.submit_report(other)
        verdict = evaluate_candidate(
            self.animal, self.region("同名区"), self.subarea("同名区-一号片"), as_of=AS_OF)
        self.assertEqual(verdict["结论"], rw.现场范围不符)
        self.assertIn("同名地域报告不能代用", verdict["说明"])

    def test_in_progress_target_outranks_other_subarea_report(self):
        # 目标片区在途 + 同区另一片区已报告：仍判调查中，不能被同名报告顶替
        target = self.make_survey(self.region("甲区"), self.subarea("甲区-一号片"),
                                  self.animal, "2027-12-31")
        other = self.make_survey(self.region("甲区"), self.subarea("甲区-二号片"),
                                 self.animal, "2027-12-31")
        self.submit_report(other)
        verdict = evaluate_candidate(
            self.animal, self.region("甲区"), self.subarea("甲区-一号片"), as_of=AS_OF)
        self.assertEqual(verdict["结论"], rw.调查中)
        # 引用的必须是覆盖目标片区、且仍在调查中的那份材料（而不是二号片的报告）
        referenced = store.find("habitat_survey", verdict["survey_id"])
        self.assertEqual(referenced["拟放归小片区"], self.subarea("甲区-一号片"))
        self.assertNotEqual(referenced["status"], "已报告")
        self.assertNotEqual(referenced["id"], other)

    def test_species_mismatch(self):
        sid = self.make_survey(self.region("丁区"), self.subarea("丁区-南坡"),
                               "完全不同物种", "2027-12-31")
        self.submit_report(sid)
        verdict = evaluate_candidate(
            self.animal, self.region("丁区"), self.subarea("丁区-南坡"), as_of=AS_OF)
        self.assertEqual(verdict["结论"], rw.适配物种不符)

    def test_expired_report_recognized(self):
        sid = self.make_survey(self.region("丙区"), self.subarea("丙区-北坡"),
                               self.animal, "2026-01-01")
        self.submit_report(sid)
        verdict = evaluate_candidate(
            self.animal, self.region("丙区"), self.subarea("丙区-北坡"), as_of=AS_OF)
        self.assertEqual(verdict["结论"], rw.结论过期)
        self.assertFalse(verdict["可执行"])

    def test_seed_expired_and_available_regions(self):
        # 直接读取种子数据：乙区可用、丙区过期（动物用种子里的中华穿山甲）
        good = evaluate_candidate("中华穿山甲", "乙区", "乙区-东沟", as_of=AS_OF)
        self.assertEqual(good["结论"], rw.放归地可用)
        bad = evaluate_candidate("中华穿山甲", "丙区", "丙区-北坡", as_of=AS_OF)
        self.assertEqual(bad["结论"], rw.结论过期)


class TestIntakeSingleExecutable(ReleaseWorkflowTestBase):
    """核心场景：甲区在途、乙区可用；补报晚到不产生第二个可执行结论。"""

    area = "I"

    def test_one_and_only_one_executable_conclusion(self):
        jia = self.make_survey(self.region("甲区"), self.subarea("甲区-一号片"),
                               self.animal, "2027-12-31")
        yi = self.make_survey(self.region("乙区"), self.subarea("乙区-东沟"),
                              self.animal, "2027-12-31")
        self.submit_report(yi)

        intake = submit_release_intake(self.rescue_id, [
            {"区域": self.region("甲区"), "拟放归小片区": self.subarea("甲区-一号片")},
            {"区域": self.region("乙区"), "拟放归小片区": self.subarea("乙区-东沟")},
        ])
        candidates = {item["区域"]: item for item in intake["candidates"]}
        self.assertEqual(candidates[self.region("甲区")]["结论"], rw.调查中)
        self.assertEqual(candidates[self.region("乙区")]["结论"], rw.放归地可用)
        executable = [item for item in intake["candidates"] if item["可执行"]]
        self.assertEqual(len(executable), 1)
        self.assertEqual(executable[0]["区域"], self.region("乙区"))
        self.assertEqual(intake["executable_conclusion"]["区域"], self.region("乙区"))

        # 甲区补报晚到：结论同步到放归待办，但只能备用接办
        self.submit_report(jia)
        refreshed = get_intake(intake["id"])
        candidates = {item["区域"]: item for item in refreshed["candidates"]}
        self.assertEqual(candidates[self.region("甲区")]["结论"], rw.备用可用)
        executable = [item for item in refreshed["candidates"] if item["可执行"]]
        self.assertEqual(len(executable), 1)
        self.assertEqual(executable[0]["区域"], self.region("乙区"))

    def test_missing_material_region_has_no_executable(self):
        intake = submit_release_intake(self.rescue_id, [
            {"区域": self.region("无人区"), "拟放归小片区": self.subarea("无人区-一号片")},
        ])
        self.assertIsNone(intake["executable_conclusion"])
        self.assertEqual(intake["candidates"][0]["结论"], rw.材料缺失)
        self.assertIn("等待材料补齐", intake["受理提示"])

    def test_duplicate_open_intake_rejected(self):
        yi = self.make_survey(self.region("乙区"), self.subarea("乙区-东沟"),
                              self.animal, "2027-12-31")
        self.submit_report(yi)
        request = [{"区域": self.region("乙区"),
                    "拟放归小片区": self.subarea("乙区-东沟")}]
        submit_release_intake(self.rescue_id, request)
        with self.assertRaises(ValueError):
            submit_release_intake(self.rescue_id, request)

    def test_only_expired_region_yields_no_executable(self):
        # 唯一候选区只有过期报告：受理成功但不给可执行结论，等待材料补齐
        sid = self.make_survey(self.region("丙区"), self.subarea("丙区-北坡"),
                               self.animal, "2026-01-01")
        self.submit_report(sid)
        intake = submit_release_intake(self.rescue_id, [
            {"区域": self.region("丙区"), "拟放归小片区": self.subarea("丙区-北坡")}])
        self.assertIsNone(intake["executable_conclusion"])
        self.assertEqual(intake["candidates"][0]["结论"], rw.结论过期)
        self.assertIn("等待材料补齐", intake["受理提示"])


class TestConfirmRelease(ReleaseWorkflowTestBase):
    """确认放归的现场范围与放归对象双重核对。"""

    area = "F"

    def _intake(self) -> int:
        yi = self.make_survey(self.region("乙区"), self.subarea("乙区-东沟"),
                              self.animal, "2027-12-31")
        self.submit_report(yi)
        intake = submit_release_intake(self.rescue_id, [
            {"区域": self.region("乙区"), "拟放归小片区": self.subarea("乙区-东沟")}])
        return intake["id"]

    def test_confirm_updates_rescue_and_records_evidence(self):
        intake_id = self._intake()
        release = confirm_release(
            intake_id,
            actual_region=self.region("乙区"),
            actual_subarea=self.subarea("乙区-东沟"),
            actual_object=self.animal,
        )
        self.assertEqual(release["救护对象"], self.animal)
        self.assertEqual(release["实际放归区域"], self.region("乙区"))
        self.assertEqual(release["实际放归小片区"], self.subarea("乙区-东沟"))
        self.assertEqual(store.find("rescue_record", self.rescue_id)["status"], "已放归")
        self.assertEqual(get_intake(intake_id)["status"], "已放归")
        self.assertEqual(get_intake(intake_id)["release_id"], release["id"])

    def test_confirm_rejects_wrong_object(self):
        with self.assertRaises(ValueError) as ctx:
            confirm_release(self._intake(),
                            actual_region=self.region("乙区"),
                            actual_subarea=self.subarea("乙区-东沟"),
                            actual_object="别的动物")
        self.assertIn("实际放归对象", str(ctx.exception))

    def test_confirm_rejects_wrong_region_and_subarea(self):
        intake_id = self._intake()
        with self.assertRaises(ValueError) as ctx:
            confirm_release(intake_id,
                            actual_region=self.region("甲区"),
                            actual_subarea=self.subarea("甲区-一号片"),
                            actual_object=self.animal)
        self.assertIn("现场范围", str(ctx.exception))
        with self.assertRaises(ValueError) as ctx:
            confirm_release(intake_id,
                            actual_region=self.region("乙区"),
                            actual_subarea=self.subarea("乙区-西沟"),
                            actual_object=self.animal)
        self.assertIn("同名地域不得代用", str(ctx.exception))

    def test_same_animal_released_only_once(self):
        intake_id = self._intake()
        kwargs = dict(actual_region=self.region("乙区"),
                      actual_subarea=self.subarea("乙区-东沟"),
                      actual_object=self.animal)
        confirm_release(intake_id, **kwargs)
        with self.assertRaises(ValueError) as ctx:
            confirm_release(intake_id, **kwargs)
        self.assertIn("只能确认一次", str(ctx.exception))
        self.assertEqual(len(rw.list_releases(self.animal)), 1)

    def test_recheck_invalidates_conclusion_and_blocks_confirm(self):
        sid = self.make_survey(self.region("戊区"), self.subarea("戊区-西坡"),
                               self.animal, "2027-12-31")
        self.submit_report(sid)
        intake = submit_release_intake(self.rescue_id, [
            {"区域": self.region("戊区"), "拟放归小片区": self.subarea("戊区-西坡")}])
        self.assertIsNotNone(intake["executable_conclusion"])
        # 报告申请复查后结论暂停使用，确认放归必须被拒绝
        self.hab_svc.run_action(sid, "申请复查")
        with self.assertRaises(ValueError) as ctx:
            confirm_release(intake["id"],
                            actual_region=self.region("戊区"),
                            actual_subarea=self.subarea("戊区-西坡"),
                            actual_object=self.animal)
        self.assertIn("可执行放归结论", str(ctx.exception))


class TestHistorySnapshot(ReleaseWorkflowTestBase):
    """已执行放归的调查依据按当时范围保留，可回查实际投放地点与出处。"""

    area = "H"

    def test_snapshot_survives_later_survey_change(self):
        sid = self.make_survey(self.region("乙区"), self.subarea("乙区-东沟"),
                               self.animal, "2027-12-31")
        self.submit_report(sid)
        intake = submit_release_intake(self.rescue_id, [
            {"区域": self.region("乙区"), "拟放归小片区": self.subarea("乙区-东沟")}])
        release = confirm_release(
            intake["id"],
            actual_region=self.region("乙区"),
            actual_subarea=self.subarea("乙区-东沟"),
            actual_object=self.animal,
        )
        self.assertEqual(release["survey_id"], sid)

        # 事后修改调查报告的现场范围，已固化的快照不受影响
        store.find("habitat_survey", sid)["拟放归小片区"] = "事后被修改的片区"
        stored = get_release(release["id"])
        self.assertEqual(stored["调查依据快照"]["id"], sid)
        self.assertEqual(stored["调查依据快照"]["拟放归小片区"], self.subarea("乙区-东沟"))
        self.assertEqual(stored["实际放归区域"], self.region("乙区"))
        self.assertEqual(stored["实际放归小片区"], self.subarea("乙区-东沟"))

    def test_seed_history_traceable(self):
        # 种子里预置的红隼历史放归始终可回查实际投放地点与调查出处
        items = rw.list_releases("红隼")
        self.assertGreaterEqual(len(items), 1)
        record = next(item for item in items if item.get("intake_id") is None)
        self.assertEqual(record["实际放归小片区"], "南岭-青塘")
        self.assertEqual(record["调查依据快照"]["调查区域"], "南岭林区")
        self.assertIsNotNone(record["survey_id"])


def run_unittest() -> int:
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    for cls in [
        TestRescueStatusGuard,
        TestCandidateEvaluation,
        TestIntakeSingleExecutable,
        TestConfirmRelease,
        TestHistorySnapshot,
    ]:
        suite.addTests(loader.loadTestsFromTestCase(cls))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(run_unittest())
