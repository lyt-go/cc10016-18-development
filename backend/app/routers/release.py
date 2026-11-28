"""放归工作流 API：放归受理、待办同步、确认放归与历史回查。

接口一览：
  POST /api/cross/release/intakes                 康复组提交放归受理
  GET  /api/cross/release/intakes                 值班组查看放归待办与候选区结论
  GET  /api/cross/release/intakes/{intake_id}     单张受理单详情（含唯一可执行结论）
  POST /api/cross/release/intakes/{id}/confirm    确认放归（核对现场范围与放归对象）
  GET  /api/cross/release/records                 实际放归历史（含调查依据快照）
  GET  /api/cross/release/records/{release_id}    单次放归回查实际投放地点与出处
  POST /api/cross/release/reset                   测试辅助：清空专项仓库
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.release_workflow import (
    confirm_release,
    get_intake,
    get_release,
    list_intakes,
    list_releases,
    reset_release_store,
    submit_release_intake,
)

router = APIRouter(prefix="/api/cross/release", tags=["放归工作流"])


class CandidateIn(BaseModel):
    区域: str
    拟放归小片区: str


class IntakeIn(BaseModel):
    rescue_id: int
    candidates: list[CandidateIn] = Field(default_factory=list)
    handler: str = "值班员"


class ConfirmIn(BaseModel):
    actual_region: str
    actual_subarea: str
    actual_object: str
    operator: str = "值班员"


@router.post("/intakes")
def create_intake(payload: IntakeIn) -> dict[str, Any]:
    """放归受理入口：识别各候选区材料缺失/过期/调查中，排出唯一可执行放归地点。"""
    try:
        intake = submit_release_intake(
            payload.rescue_id,
            [item.model_dump() for item in payload.candidates],
            handler=payload.handler,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return intake


@router.get("/intakes")
def get_intakes() -> dict[str, Any]:
    """放归待办：返回全部受理单及每张单的候选区结论。"""
    intakes = list_intakes()
    open_count = sum(1 for item in intakes if item.get("status") == "待放归")
    executable_count = sum(1 for item in intakes if item.get("executable_conclusion"))
    return {
        "items": intakes,
        "total": len(intakes),
        "open_count": open_count,
        "executable_count": executable_count,
    }


@router.get("/intakes/{intake_id}")
def get_one_intake(intake_id: int) -> dict[str, Any]:
    intake = get_intake(intake_id)
    if intake is None:
        raise HTTPException(status_code=404, detail=f"放归受理单 {intake_id} 不存在")
    return intake


@router.post("/intakes/{intake_id}/confirm")
def confirm_intake_release(intake_id: int, payload: ConfirmIn) -> dict[str, Any]:
    """确认放归：同时核对结论现场范围与实际放归对象，固化调查依据快照。"""
    try:
        release = confirm_release(
            intake_id,
            actual_region=payload.actual_region,
            actual_subarea=payload.actual_subarea,
            actual_object=payload.actual_object,
            operator=payload.operator,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "message": "实际放归已确认，调查依据已按当时范围快照保留",
            "release": release}


@router.get("/records")
def get_release_records(animal: str | None = None) -> dict[str, Any]:
    """已执行放归历史：依据快照不随后续调查改动而变化，可按动物筛选回查。"""
    items = list_releases(animal)
    return {"items": items, "total": len(items)}


@router.get("/records/{release_id}")
def get_one_release(release_id: int) -> dict[str, Any]:
    release = get_release(release_id)
    if release is None:
        raise HTTPException(status_code=404, detail=f"放归记录 {release_id} 不存在")
    return release


@router.post("/reset")
def reset_workflow() -> dict[str, Any]:
    """测试辅助：清空放归受理与放归记录专项仓库。"""
    reset_release_store()
    return {"ok": True, "message": "放归专项仓库已清空"}
