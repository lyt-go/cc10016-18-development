"""放归工作流引擎：把救护记录、栖息地调查结论和实际放归执行串成一条可审计链路。

核心规则（对应业务约定）：
  1. 放归受理不凭空产生结论：候选区只有在栖息地调查“已报告”、报告覆盖拟放归
     小片区（同名地域不能代用）、适配物种匹配且结论未过期时，才给出“放归地可用”。
  2. 调查中/待调查的片区只能识别为“调查中”，材料从未提交识别为“材料缺失”，
     报告超期识别为“结论过期”——这些都不是可放归结论。
  3. 一次受理有且仅有一个可执行放归结论；晚到的补报即使变为可用，也只能作为
     备用接办，不能再制造第二个可执行结论。
  4. 确认放归时同时核对结论的现场范围与实际放归对象（片区、动物双重核对），
     同一只动物只能确认一次实际放归。
  5. 已执行放归的调查依据按当时范围快照保留，后续调查改动不影响历史回查。

本模块维护独立内存仓库（不进入 store 的 18 张业务表），保证通用模块完整性测试
与放归专项工作流互不干扰。
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date
from typing import Any

from app.store import store

# 候选区材料/结论状态
材料缺失 = "材料缺失"
调查中 = "调查中"
现场范围不符 = "现场范围不符"
适配物种不符 = "适配物种不符"
结论过期 = "结论过期"
放归地可用 = "放归地可用"
备用可用 = "放归地可用（备用）"

REPORTED_STATUS = "已报告"
INTAKE_OPEN = "待放归"
INTAKE_DONE = "已放归"


class ReleaseStore:
    """放归受理与实际放归记录的独立内存仓库。"""

    def __init__(self) -> None:
        self.intakes: list[dict[str, Any]] = []
        self.releases: list[dict[str, Any]] = []
        self._seed_history()

    def _seed_history(self) -> None:
        """预置一条已执行放归的历史样例，演示依据快照与实际投放地点回查。

        幂等：重复调用不会产生重复样例，且 id 走统一自增，避免与后续放归撞号。
        """
        survey = store.find("habitat_survey", 6)
        rescue = store.find("rescue_record", 5)
        if survey is None or rescue is None:
            return
        if any(item.get("rescue_id") == rescue["id"] and item.get("intake_id") is None
               for item in self.releases):
            return
        snapshot = deepcopy(survey)
        release = {
            "id": self.next_release_id(),
            "intake_id": None,
            "rescue_id": rescue["id"],
            "救护对象": rescue.get("救护对象", ""),
            "实际放归区域": survey.get("调查区域", ""),
            "实际放归小片区": survey.get("拟放归小片区", ""),
            "survey_id": survey["id"],
            "调查依据快照": snapshot,
            "结论快照": {
                "结论": 放归地可用,
                "拟放归小片区": survey.get("拟放归小片区", ""),
                "适配物种": survey.get("适配物种", ""),
                "报告有效期至": survey.get("报告有效期至", ""),
            },
            "放归日期": "2026-10-15",
            "放归执行人": "值班组样例",
        }
        self.releases.append(release)

    def reset(self) -> None:
        """清空专项仓库（仅供测试回到确定状态），随后恢复种子历史样例。"""
        self.intakes.clear()
        self.releases.clear()
        self._seed_history()

    def next_intake_id(self) -> int:
        return max((int(item["id"]) for item in self.intakes), default=0) + 1

    def next_release_id(self) -> int:
        return max((int(item["id"]) for item in self.releases), default=0) + 1

    def find_intake(self, intake_id: int) -> dict[str, Any] | None:
        return next((item for item in self.intakes if int(item["id"]) == intake_id), None)

    def find_release(self, release_id: int) -> dict[str, Any] | None:
        return next((item for item in self.releases if int(item["id"]) == release_id), None)

    def open_intake_for_rescue(self, rescue_id: int) -> dict[str, Any] | None:
        return next(
            (
                item
                for item in self.intakes
                if int(item.get("rescue_id", 0)) == rescue_id and item.get("status") == INTAKE_OPEN
            ),
            None,
        )

    def released_animals(self) -> set[str]:
        return {str(item.get("救护对象", "")) for item in self.releases}


release_store = ReleaseStore()


def reset_release_store() -> None:
    """测试辅助：清空放归专项仓库。"""
    release_store.reset()


def _parse_day(value: Any) -> date | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _species_match(animal: str, certified: str) -> bool:
    animal = str(animal or "").strip()
    certified = str(certified or "").strip()
    if not animal or not certified:
        return False
    return animal in certified or certified in animal


def derive_survey_conclusion(
    survey: dict[str, Any],
    *,
    animal: str | None = None,
    subarea: str | None = None,
    as_of: date | None = None,
) -> dict[str, Any]:
    """对单条栖息地调查推导放归地可用结论。

    只有“已报告”且（指定时）现场范围、适配物种、有效期全部满足才判可用；
    任一条件不满足都返回带原因的不可用结论，绝不默认放行。
    """
    as_of = as_of or date.today()
    survey_id = survey.get("id")
    if survey.get("status") != REPORTED_STATUS:
        return {"可用": False, "结论": 调查中, "survey_id": survey_id,
                "原因": f"调查状态为「{survey.get('status')}」，尚未提交报告"}

    covered = str(survey.get("拟放归小片区", "")).strip()
    if subarea is not None and covered != str(subarea).strip():
        return {"可用": False, "结论": 现场范围不符, "survey_id": survey_id,
                "原因": f"报告覆盖「{covered or '未注明'}」，不覆盖拟放归小片区「{subarea}」"}

    certified = str(survey.get("适配物种", "")).strip()
    if animal is not None and not _species_match(animal, certified):
        return {"可用": False, "结论": 适配物种不符, "survey_id": survey_id,
                "原因": f"报告适配物种「{certified or '未注明'}」与放归对象「{animal}」不符"}

    valid_until = _parse_day(survey.get("报告有效期至"))
    if valid_until is None:
        return {"可用": False, "结论": 结论过期, "survey_id": survey_id,
                "原因": "报告未注明有效期，无法作为现行放归依据"}
    if valid_until < as_of:
        return {"可用": False, "结论": 结论过期, "survey_id": survey_id,
                "原因": f"报告有效期至 {valid_until.isoformat()}，已于 {as_of.isoformat()} 过期"}

    return {"可用": True, "结论": 放归地可用, "survey_id": survey_id,
            "原因": "报告覆盖拟放归小片区、适配物种匹配且在有效期内",
            "报告有效期至": valid_until.isoformat()}


def evaluate_candidate(
    animal: str,
    region: str,
    subarea: str,
    *,
    as_of: date | None = None,
) -> dict[str, Any]:
    """评估一个候选放归区，返回值班员可直接阅读的结论卡片。

    选择顺序：材料缺失 → 调查中 → 现场范围不符 → 适配物种不符 → 结论过期 → 可用。
    同名地域但小片区不同的报告只能判“现场范围不符”，不得代用。
    """
    as_of = as_of or date.today()
    base = {
        "区域": region,
        "拟放归小片区": subarea,
        "可执行": False,
        "survey_id": None,
        "调查依据快照": None,
    }
    surveys = [
        row for row in store.rows("habitat_survey")
        if str(row.get("调查区域", "")).strip() == str(region).strip()
    ]
    if not surveys:
        return {**base, "材料状态": 材料缺失, "结论": 材料缺失,
                "说明": f"候选区「{region}」从未提交栖息地调查材料"}

    reports = [row for row in surveys if row.get("status") == REPORTED_STATUS]
    if not reports:
        statuses = sorted({str(row.get("status", "")) for row in surveys})
        return {**base, "材料状态": 调查中, "结论": 调查中,
                "survey_id": surveys[0].get("id"),
                "说明": f"候选区「{region}」调查仍在进行（状态：{'、'.join(statuses)}），"
                        "在途调查不能当作已有可放归结论"}

    scoped = [
        row for row in reports
        if str(row.get("拟放归小片区", "")).strip() == str(subarea).strip()
    ]
    if not scoped:
        # 目标片区仍有在途调查时，优先提示“调查中”——在途调查不能被同名地域的
        # 既有报告顶替，也不能当成已有可放归结论
        in_progress = [
            row for row in surveys
            if row.get("status") != REPORTED_STATUS
            and str(row.get("拟放归小片区", "")).strip() == str(subarea).strip()
        ]
        if in_progress:
            statuses = "、".join(sorted({str(row.get("status", "")) for row in in_progress}))
            return {**base, "材料状态": 调查中, "结论": 调查中,
                    "survey_id": in_progress[0].get("id"),
                    "说明": f"拟放归小片区「{subarea}」调查仍在进行（状态：{statuses}），"
                            "在途调查不能当作已有可放归结论；其他片区的同名地域报告不能代用"}
        covered = "、".join(sorted({str(row.get("拟放归小片区", "")).strip() or "未注明"
                                   for row in reports}))
        return {**base, "材料状态": 现场范围不符, "结论": 现场范围不符,
                "survey_id": reports[0].get("id"),
                "说明": f"「{region}」已有报告仅覆盖 {covered}，"
                        f"不覆盖拟放归小片区「{subarea}」；同名地域报告不能代用"}

    species_ok = [row for row in scoped if _species_match(animal, row.get("适配物种", ""))]
    if not species_ok:
        return {**base, "材料状态": 适配物种不符, "结论": 适配物种不符,
                "survey_id": scoped[0].get("id"),
                "说明": f"覆盖「{subarea}」的报告均未适配放归对象「{animal}」"}

    verdicts = [
        (row, derive_survey_conclusion(row, animal=animal, subarea=subarea, as_of=as_of))
        for row in species_ok
    ]
    usable = [(row, verdict) for row, verdict in verdicts if verdict["可用"]]
    if not usable:
        row, verdict = verdicts[0]
        return {**base, "材料状态": 结论过期, "结论": 结论过期,
                "survey_id": row.get("id"),
                "说明": f"覆盖「{subarea}」的适配报告均已失效：{verdict['原因']}"}

    # 多份有效报告时取调查日期最新的一份
    usable.sort(key=lambda pair: str(pair[0].get("调查日期", "")), reverse=True)
    row, verdict = usable[0]
    return {**base, "材料状态": 放归地可用, "结论": 放归地可用,
            "可执行": True,
            "survey_id": row.get("id"),
            "调查依据快照": deepcopy(row),
            "说明": verdict["原因"]}


def _refresh_intake(intake: dict[str, Any], *, as_of: date | None = None) -> None:
    """按当前仓库数据重新评估受理单全部候选区，并维持“唯一可执行结论”。"""
    as_of = as_of or date.today()
    animal = intake["救护对象"]
    refreshed = []
    for request in intake["candidate_requests"]:
        candidate = evaluate_candidate(
            animal, request["区域"], request["拟放归小片区"], as_of=as_of)
        refreshed.append(candidate)

    previous = intake.get("executable_conclusion")
    previous_key = None
    if previous:
        previous_key = (previous["区域"], previous["拟放归小片区"])

    usable = [candidate for candidate in refreshed if candidate["结论"] == 放归地可用]
    executable: dict[str, Any] | None = None
    if usable:
        preferred = next(
            (candidate for candidate in usable
             if (candidate["区域"], candidate["拟放归小片区"]) == previous_key),
            None,
        )
        executable = deepcopy(preferred or usable[0])
        for candidate in refreshed:
            if (
                candidate["结论"] == 放归地可用
                and (candidate["区域"], candidate["拟放归小片区"])
                != (executable["区域"], executable["拟放归小片区"])
            ):
                # 晚到补报等后到的可用结论只能备用接办，不能产生第二个可执行结论
                candidate["材料状态"] = 备用可用
                candidate["结论"] = 备用可用
                candidate["可执行"] = False
                candidate["说明"] += "；当前受理已有可执行放归结论，本结论留作备用接办"

    intake["candidates"] = refreshed
    intake["executable_conclusion"] = executable


def sync_open_intakes(*, as_of: date | None = None) -> list[int]:
    """栖息地调查提交报告/申请复查后，把最新结论同步到所有未完成的放归待办。"""
    synced: list[int] = []
    for intake in release_store.intakes:
        if intake.get("status") == INTAKE_OPEN:
            _refresh_intake(intake, as_of=as_of)
            synced.append(int(intake["id"]))
    return synced


def submit_release_intake(
    rescue_id: int,
    candidates: list[dict[str, str]],
    *,
    handler: str = "值班员",
    as_of: date | None = None,
) -> dict[str, Any]:
    """康复组提交放归受理：识别各候选区材料状态，给值班组排出唯一可执行地点。"""
    as_of = as_of or date.today()
    rescue = store.find("rescue_record", rescue_id)
    if rescue is None:
        raise ValueError(f"救护记录 {rescue_id} 不存在")
    animal = str(rescue.get("救护对象", ""))
    # 唯一性规则优先：已实际放归的动物不能再次受理（同一只动物只能放归一次）
    if animal in release_store.released_animals():
        raise ValueError(f"动物「{animal}」已完成实际放归，同一只动物只能确认一次放归")
    if rescue.get("status") != "已康复":
        raise ValueError(
            f"救护记录 {rescue_id} 当前状态为「{rescue.get('status')}」，"
            "只有已康复动物才能提交放归受理；已康复也仍须取得放归地可用结论后才能放归")
    if release_store.open_intake_for_rescue(rescue_id) is not None:
        raise ValueError(f"救护记录 {rescue_id} 已存在未完成的放归受理，请勿重复提交")

    requests: list[dict[str, str]] = []
    for item in candidates:
        region = str(item.get("区域", "")).strip()
        subarea = str(item.get("拟放归小片区", "")).strip()
        if not region or not subarea:
            raise ValueError("每个候选区都必须填写「区域」和「拟放归小片区」")
        requests.append({"区域": region, "拟放归小片区": subarea})
    if not requests:
        raise ValueError("放归受理至少需要一个候选放归区")

    intake: dict[str, Any] = {
        "id": release_store.next_intake_id(),
        "rescue_id": rescue_id,
        "救护对象": animal,
        "受理人": handler,
        "受理日期": as_of.isoformat(),
        "candidate_requests": requests,
        "candidates": [],
        "executable_conclusion": None,
        "status": INTAKE_OPEN,
        "release_id": None,
    }
    release_store.intakes.append(intake)
    _refresh_intake(intake, as_of=as_of)

    executable = intake["executable_conclusion"]
    if executable is None:
        intake["受理提示"] = "全部候选区暂无可放归结论，值班组需等待材料补齐或重新选点"
    else:
        intake["受理提示"] = (
            f"可执行放归地点：{executable['区域']} / {executable['拟放归小片区']}"
            f"（依据调查报告 #{executable['survey_id']}）")
    return intake


def confirm_release(
    intake_id: int,
    *,
    actual_region: str,
    actual_subarea: str,
    actual_object: str,
    operator: str = "值班员",
    as_of: date | None = None,
) -> dict[str, Any]:
    """确认放归：核对结论现场范围与实际放归对象，通过后固化调查依据快照。"""
    as_of = as_of or date.today()
    intake = release_store.find_intake(intake_id)
    if intake is None:
        raise ValueError(f"放归受理单 {intake_id} 不存在")
    if intake.get("status") == INTAKE_DONE:
        raise ValueError(f"受理单 {intake_id} 已完成放归，同一只动物只能确认一次实际放归")

    # 以最新数据重新核对，防止结论在执行前失效
    _refresh_intake(intake, as_of=as_of)
    conclusion = intake.get("executable_conclusion")
    if conclusion is None:
        raise ValueError("当前没有可执行放归结论（候选区材料缺失、过期或调查中），不能确认放归")

    animal = intake["救护对象"]
    if str(actual_object or "").strip() != animal:
        raise ValueError(
            f"实际放归对象「{actual_object}」与受理动物「{animal}」不一致，拒绝确认放归")
    if str(actual_region or "").strip() != conclusion["区域"]:
        raise ValueError(
            f"实际放归区域「{actual_region}」不在结论现场范围「{conclusion['区域']}」内")
    if str(actual_subarea or "").strip() != conclusion["拟放归小片区"]:
        raise ValueError(
            f"实际放归小片区「{actual_subarea}」与结论核定片区"
            f"「{conclusion['拟放归小片区']}」不符，同名地域不得代用")

    survey = store.find("habitat_survey", int(conclusion["survey_id"]))
    if survey is None:
        raise ValueError("结论引用的栖息地调查报告已不存在，无法核对现场范围")
    live_verdict = derive_survey_conclusion(
        survey, animal=animal, subarea=conclusion["拟放归小片区"], as_of=as_of)
    if not live_verdict["可用"]:
        raise ValueError(f"放归地可用结论已失效：{live_verdict['原因']}")

    rescue = store.find("rescue_record", int(intake["rescue_id"]))
    if rescue is None:
        raise ValueError("关联救护记录不存在")
    if animal in release_store.released_animals():
        raise ValueError(f"动物「{animal}」已有实际放归记录，不能二次放归")

    evidence_snapshot = deepcopy(survey)
    release = {
        "id": release_store.next_release_id(),
        "intake_id": intake["id"],
        "rescue_id": rescue["id"],
        "救护对象": animal,
        "实际放归区域": conclusion["区域"],
        "实际放归小片区": conclusion["拟放归小片区"],
        "survey_id": survey["id"],
        "调查依据快照": evidence_snapshot,
        "结论快照": deepcopy(conclusion),
        "放归日期": as_of.isoformat(),
        "放归执行人": operator,
    }
    release_store.releases.append(release)

    intake["status"] = INTAKE_DONE
    intake["release_id"] = release["id"]
    intake["受理提示"] = f"已按结论在 {conclusion['区域']}/{conclusion['拟放归小片区']} 完成放归"

    rescue["status"] = "已放归"
    rescue["pending"] = False
    return release


def list_intakes() -> list[dict[str, Any]]:
    return release_store.intakes


def get_intake(intake_id: int) -> dict[str, Any] | None:
    return release_store.find_intake(intake_id)


def list_releases(animal: str | None = None) -> list[dict[str, Any]]:
    if animal:
        return [row for row in release_store.releases if animal in str(row.get("救护对象", ""))]
    return release_store.releases


def get_release(release_id: int) -> dict[str, Any] | None:
    return release_store.find_release(release_id)
