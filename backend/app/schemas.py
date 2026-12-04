"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    action: str
    remark: str | None = None


class ArtifactConfirmationPayload(BaseModel):
    """交接台受理遗物现场确认申请所需的双签现场证据。"""
    双签现场证据: str
    双签人员: str
    记录人: str | None = None
    备注说明: str | None = None


class DepthWithdrawPayload(BaseModel):
    """地层组撤回入库可用状态（仅限未核清的层厚部分）。"""
    记录人: str | None = None
    备注说明: str | None = None


class ReopenAttributionPayload(BaseModel):
    """重开原归属时，测量证据归给负责校订的重测负责人。"""
    重测负责人: str
    备注说明: str | None = None
