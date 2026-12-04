"""地层记录 -- 探方内各层位的地层描述。上游依赖探方布设，下游供遗物登记和土样采集引用。"""
from __future__ import annotations
from typing import Any
from app.services.base import BaseModuleService
from app.services.context_basis import ContextBasisService
from app.store import store


class StratumRecordService(BaseModuleService):
    MODULE = "stratum_record"
    ENTITY = "地层档案"
    LIST_FIELDS = ["所属探方", "层位编号", "土层描述", "包含物特征", "土质土色", "层厚数据", "记录人", "备注说明"]
    REQUIRED_FIELDS = ["所属探方", "层位编号", "土层描述"]
    STATUS_ORDER = ["待记录", "已记录", "已复核", "需补充"]
    ACTION_RULES = {"确认层位": "已记录", "提交复核": "已复核", "补充信息": "需补充"}
    NEGATIVE_ACTIONS = []
    LINK_FIELD = "所属探方"
    LINK_TARGET = "trench_layout"
    LINK_TARGET_FIELD = "探方编号"
    CROSS_CHECK = [
        {"actions": ["确认层位", "提交复核"], "module": "trench_layout",
         "link_field": "所属探方", "target_field": "探方编号",
         "require_statuses": ["已布设", "发掘中"], "require_exists": True},
    ]

    def stratum_profile(self, trench_code: str = "") -> dict[str, Any]:
        """地层柱状图数据：按深度排序并附加包含物和土样信息。

        探方与层号的解析统一走层位解析依据（ContextBasisService），与遗物办理
        共用同一份解析；同号层只在所属探方内命中，输出字段与层序口径保持不变。
        """
        basis_service = ContextBasisService()
        strata = store.rows(self.MODULE)
        if trench_code:
            strata = [s for s in strata if str(s.get("所属探方", "")) == trench_code]
        result = []
        for s in strata:
            stratum_code = str(s.get("层位编号", ""))
            # 统一解析依据：剖面与遗物办理不再各自解析探方/层号。
            basis = basis_service.resolve_stratum(
                stratum_code, str(s.get("所属探方", "")))
            resolved_code = basis["code"] if basis else stratum_code
            artifacts = [r for r in store.rows("artifact_register")
                         if str(r.get("出土层位", "")) == resolved_code
                         and (not trench_code or str(r.get("出土地点", "")) == str(s.get("所属探方", "")))]
            samples = [r for r in store.rows("soil_sample_tag")
                       if str(r.get("取样层位", "")) == resolved_code
                       and (not trench_code or str(r.get("取样探方", "")) == str(s.get("所属探方", "")))]
            result.append({
                "id": s["id"], "code": stratum_code,
                "trench": s.get("所属探方", ""),
                "description": s.get("土层描述", ""),
                "soil_color": s.get("土质土色", ""),
                "thickness": s.get("层厚数据", ""),
                "inclusions": s.get("包含物特征", ""),
                "recorder": s.get("记录人", ""),
                "status": s.get("status", ""),
                "artifact_count": len(artifacts),
                "sample_count": len(samples),
                "artifacts": [{"id": a["id"], "name": a.get("器物名称"), "type": a.get("遗物类型")} for a in artifacts[:5]],
                "samples": [{"id": sp["id"], "code": sp.get("样品编号"), "purpose": sp.get("取样目的")} for sp in samples[:3]],
            })
        return {"ok": True, "profile": result, "count": len(result)}