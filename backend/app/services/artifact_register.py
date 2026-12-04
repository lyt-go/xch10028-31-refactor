"""遗物登记 -- 出土遗物的登记与管理。上游依赖地层记录，下游供文物修复和陶器类型学引用。"""
from __future__ import annotations
from typing import Any
from app.services.base import BaseModuleService
from app.services.context_basis import ContextBasisService
from app.store import store


class ArtifactRegisterService(BaseModuleService):
    MODULE = "artifact_register"
    ENTITY = "遗物档案"
    LIST_FIELDS = ["遗物编号", "出土地点", "出土层位", "遗物类型", "器物名称", "完整程度", "登记人", "备注说明"]
    REQUIRED_FIELDS = ["遗物编号", "出土地点", "出土层位"]
    STATUS_ORDER = ["待登记", "已登记", "已清洗", "已入库"]
    ACTION_RULES = {"确认遗物": "已登记", "清洗登记": "已清洗", "入库归档": "已入库"}
    NEGATIVE_ACTIONS = []
    LINK_FIELD = "出土层位"
    LINK_TARGET = "stratum_record"
    LINK_TARGET_FIELD = "层位编号"
    CROSS_CHECK = [
        {"actions": ["确认遗物"], "module": "stratum_record",
         "link_field": "出土层位", "target_field": "层位编号",
         "require_statuses": ["已记录", "已复核"], "require_exists": True},
    ]

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        # 层位关系校验统一归到层位解析依据：先于通用 CROSS_CHECK 做同探方/同号层
        # 矛盾校验，普通无歧义档案在此处与通用校验结论一致，既有口径不变。
        if action == "确认遗物":
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            reason = ContextBasisService().check_artifact_consistency(entry)
            if reason:
                return None, reason
        if action == "入库归档":
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            basis_service = ContextBasisService()
            stratum_code = str(entry.get("出土层位", ""))
            if basis_service.depth_review_blocked(stratum_code):
                receipt = basis_service._find_stratum_receipt(stratum_code)
                reviewer = receipt.get("重测负责人", "") if receipt else ""
                tail = f"，重测负责人{reviewer}" if reviewer else "，请先重开原归属"
                return None, (f"层位{stratum_code}的深度复核已撤回，入库可用状态冻结"
                              f"（仅限未核清的层厚部分）{tail}")
        return super().run_action(entry_id, action)

    def artifact_lifecycle(self, artifact_id: int) -> dict[str, Any]:
        """遗物全生命周期：出土层位→修复状态→类型鉴定→环境监测。"""
        entry = store.find(self.MODULE, artifact_id)
        if entry is None:
            return {"ok": False, "message": f"遗物 {artifact_id} 不存在"}
        art_code = entry.get("遗物编号", "")
        restorations = [r for r in store.rows("restoration_record")
                        if str(r.get("修复对象", "")) == art_code]
        ceramics = [r for r in store.rows("ceramic_typology")
                    if str(r.get("器物编号", "")) == art_code]
        env_records = []
        for rest in restorations:
            env_records.extend([r for r in store.rows("conservation_env")
                                if str(r.get("保存空间", "")) == rest.get("修复对象", "")])
        photos = [r for r in store.rows("photography_log")
                  if str(r.get("拍摄对象", "")) == art_code]
        return {
            "ok": True, "artifact": entry,
            "restorations": [{"id": r["id"], "method": r.get("修复方法"), "status": r.get("status")} for r in restorations],
            "ceramic_analyses": [{"id": c["id"], "type": c.get("器型类型"), "period": c.get("分期断代")} for c in ceramics],
            "environment_records": len(env_records),
            "photos": len(photos),
        }
