"""层位解析依据 -- 统一的探方/层位解析与交接台受理台账。

地层柱状图（剖面）与遗物办理原先各自解析一遍「探方 + 层号」，本模块把这套
依据收敛为同一份解析逻辑（resolve_stratum / resolve_artifact_basis），并承载
交接台的现场确认受理、深度复核撤回/重开等业务记录。普通无歧义档案的既有口径
（层序先后、详情字段、缺档回执）由调用方保持不变。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store

# 现场确认受理与深度复核的台账状态。
RECEIPT_ACCEPTED = "已受理"
RECEIPT_DEPTH_WITHDRAWN = "深度复核已撤回"
RECEIPT_REOPENED = "归属已重开"

# 业务记录类型。
TYPE_ARTIFACT = "遗物现场确认"
TYPE_STRATUM = "层位深度复核"

# 双签现场证据必须同时具备证据说明与双方签字人。
EVIDENCE_FIELD = "双签现场证据"
SIGNERS_FIELD = "双签人员"


class ContextBasisService(BaseModuleService):
    MODULE = "context_basis"
    ENTITY = "层位解析依据"
    LIST_FIELDS = [
        "受理号", "业务类型", "遗物编号", "出土地点", "出土层位", "依据层位",
        "深度复核状态", "双签现场证据", "双签人员", "重测负责人", "记录人", "备注说明",
    ]
    REQUIRED_FIELDS: list[str] = []
    STATUS_ORDER = [RECEIPT_ACCEPTED, RECEIPT_DEPTH_WITHDRAWN, RECEIPT_REOPENED]
    ACTION_RULES: dict[str, str] = {}
    NEGATIVE_ACTIONS: list[str] = []
    LINK_FIELD = "出土层位"
    LINK_TARGET = "stratum_record"
    LINK_TARGET_FIELD = "层位编号"
    # 通用 CROSS_CHECK 不在台账上启用；所有受理校验都走本模块的领域方法。
    CROSS_CHECK: list[dict[str, Any]] = []

    # ------------------------------------------------------------------
    # 统一层位解析依据（剖面与遗物办理共用）
    # ------------------------------------------------------------------
    def resolve_stratum(self, stratum_code: str, trench_code: str = "") -> dict[str, Any] | None:
        """按「层号 + 探方」解析唯一地层记录。

        同号层（不同探方下层位编号相同）不得串用：带探方时仅在该探方内命中；
        若该探方内没有此层、但层号存在于其他探方，则返回 mismatch 记录，交由
        调用方按矛盾处理而不是按缺档处理。原层在任何探方都不存在时返回 None
        （由调用方返回既有缺档结果）。
        """
        code = str(stratum_code or "")
        if not code:
            return None
        rows = store.rows("stratum_record")
        same_code_all = [r for r in rows if str(r.get("层位编号", "")) == code]
        if not same_code_all:
            return None
        ambiguous = len({str(r.get("所属探方", "")) for r in same_code_all}) > 1
        if trench_code:
            trench = str(trench_code)
            matched = [r for r in same_code_all
                       if str(r.get("所属探方", "")) == trench]
            if not matched:
                # 层号存在但归属其他探方：同号层不能顶替，按矛盾而不是缺档处理。
                foreign = same_code_all[0]
                return {
                    "stratum": foreign,
                    "code": code,
                    "trench": str(foreign.get("所属探方", "")),
                    "ambiguous": ambiguous,
                    "mismatch": True,
                }
            row = matched[0]
        else:
            row = same_code_all[0]
        return {
            "stratum": row,
            "code": code,
            "trench": row.get("所属探方", ""),
            "ambiguous": ambiguous,
            "mismatch": False,
        }

    def resolve_artifact_basis(self, artifact_id: int) -> dict[str, Any]:
        """解析一件遗物实际依据的探方/层位，供遗物确认、入库与交接查询共用。"""
        artifact = store.find("artifact_register", artifact_id)
        if artifact is None:
            return {"ok": False, "message": f"遗物 {artifact_id} 不存在或已归档", "artifact": None}
        trench_code = str(artifact.get("出土地点", ""))
        stratum_code = str(artifact.get("出土层位", ""))
        basis = self.resolve_stratum(stratum_code, trench_code)
        return {
            "ok": True,
            "artifact": artifact,
            "trench_code": trench_code,
            "stratum_code": stratum_code,
            "basis": basis,
        }

    def check_artifact_consistency(self, artifact: dict[str, Any]) -> str:
        """同一次遗物确认中的出土探方、层位及复核资格不得来自彼此矛盾的记录。

        返回空串表示通过；否则返回可直接展示的矛盾原因。
        """
        trench_code = str(artifact.get("出土地点", ""))
        stratum_code = str(artifact.get("出土层位", ""))
        basis = self.resolve_stratum(stratum_code, trench_code)
        if basis is None:
            return f"上游stratum_record中不存在关联记录，无法执行确认遗物"
        stratum = basis["stratum"]
        # 出土探方与层位归属探方必须一致，否则探方与层位来自互相矛盾的记录。
        if trench_code and str(stratum.get("所属探方", "")) != trench_code:
            return (f"出土探方{trench_code}与层位{stratum_code}的归属探方"
                    f"{stratum.get('所属探方', '')}矛盾，无法执行确认遗物")
        # 复核资格只能取自该解析依据自身的状态，不能引用同号层或其他探方记录。
        if stratum.get("status") not in ("已记录", "已复核"):
            return f"层位{stratum_code}当前状态为{stratum.get('status')}，不具备复核资格，无法执行确认遗物"
        return ""

    # ------------------------------------------------------------------
    # 交接台：现场确认受理（业务入口保持在遗物/入库原流程之外的独立受理动作）
    # ------------------------------------------------------------------
    def _next_receipt_no(self, prefix: str) -> str:
        rows = store.rows(self.MODULE)
        seq = max((int(str(r.get("受理号", "")).split("-")[-1])
                   for r in rows if str(r.get("受理号", "")).startswith(prefix)
                   and str(r.get("受理号", "")).split("-")[-1].isdigit()), default=0) + 1
        return f"{prefix}-{seq:04d}"

    def accept_artifact_confirmation(self, artifact_id: int, values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        """交接台受理一件带双签现场证据的遗物确认申请，返回受理号。

        最后一次实物交接（入库归档）仍在原遗物入口办理，本受理不改变遗物状态。
        对同一件遗物重复受理时幂等返回仍有效的受理记录。
        """
        with store.edit(self.MODULE):
            resolved = self.resolve_artifact_basis(artifact_id)
            if not resolved["ok"]:
                return None, resolved["message"]
            artifact = resolved["artifact"]
            basis = resolved["basis"]
            if basis is None:
                return None, "上游stratum_record中不存在关联记录，无法受理现场确认"
            evidence = str(values.get(EVIDENCE_FIELD) or "").strip()
            signers = str(values.get(SIGNERS_FIELD) or "").strip()
            if not evidence or not signers:
                return None, "缺少双签现场证据或双签人员，无法受理现场确认"
            contradiction = self.check_artifact_consistency(artifact)
            if contradiction:
                return None, contradiction

            rows = store.rows(self.MODULE)
            # 受理幂等：同一件遗物始终对应一份现场确认受理单，撤回/重开只更新其
            # 深度复核状态，双签现场归属与受理号保持不变、持续可查。
            existing = self._find_artifact_receipt(str(artifact.get("遗物编号", "")))
            if existing is not None:
                return existing, f"现场确认已受理，受理号{existing.get('受理号')}"

            entry = {
                "id": max((int(r.get("id", 0)) for r in rows), default=0) + 1,
                "受理号": self._next_receipt_no("RECV"),
                "业务类型": TYPE_ARTIFACT,
                "遗物编号": artifact.get("遗物编号", ""),
                "出土地点": artifact.get("出土地点", ""),
                "出土层位": artifact.get("出土层位", ""),
                "依据层位": basis["stratum"].get("层位编号", ""),
                "深度复核状态": RECEIPT_ACCEPTED,
                EVIDENCE_FIELD: evidence,
                SIGNERS_FIELD: signers,
                "重测负责人": "",
                "记录人": str(values.get("记录人") or "交接台"),
                "备注说明": str(values.get("备注说明") or ""),
                "status": RECEIPT_ACCEPTED,
                "pending": True,
                "abnormal": False,
            }
            rows.append(entry)
            return entry, f"现场确认已受理，受理号{entry['受理号']}"

    # ------------------------------------------------------------------
    # 地层组：入库可用状态撤回（只影响未核清的层厚部分）
    # ------------------------------------------------------------------
    def _find_artifact_receipt(self, artifact_code: str) -> dict[str, Any] | None:
        matched = [r for r in store.rows(self.MODULE)
                   if r.get("业务类型") == TYPE_ARTIFACT
                   and str(r.get("遗物编号", "")) == str(artifact_code)]
        # 撤回/重开可能产生多条台账，状态读取以最新一条为准。
        return max(matched, key=lambda r: int(r.get("id", 0)), default=None)

    def _find_stratum_receipt(self, stratum_code: str) -> dict[str, Any] | None:
        matched = [r for r in store.rows(self.MODULE)
                   if r.get("业务类型") == TYPE_STRATUM
                   and str(r.get("出土层位", "")) == str(stratum_code)]
        return max(matched, key=lambda r: int(r.get("id", 0)), default=None)

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        # 台账是受控记录，只能经交接台/地层组的领域入口产生，不开放通用登记。
        return None, ["层位解析依据台账请走交接台受理/深度复核入口，不支持通用登记"]

    def withdraw_depth_review(self, stratum_code: str, values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        """撤回某层的入库可用状态（深度复核），仅冻结未核清的层厚部分。

        旧发现记录与双签现场归属保留可查：本动作只在台账登记撤回，不改写
        stratum_record / artifact_register 的既有字段。
        """
        with store.edit(self.MODULE):
            basis = self.resolve_stratum(stratum_code)
            if basis is None:
                return None, f"层位 {stratum_code} 不存在或已归档"
            rows = store.rows(self.MODULE)
            prior = self._find_stratum_receipt(stratum_code)
            if prior is not None and prior.get("深度复核状态") == RECEIPT_DEPTH_WITHDRAWN:
                return prior, f"层位{stratum_code}的深度复核已是撤回状态"
            entry = {
                "id": max((int(r.get("id", 0)) for r in rows), default=0) + 1,
                "受理号": self._next_receipt_no("WD"),
                "业务类型": TYPE_STRATUM,
                "遗物编号": "",
                "出土地点": basis["stratum"].get("所属探方", ""),
                "出土层位": stratum_code,
                "依据层位": stratum_code,
                "深度复核状态": RECEIPT_DEPTH_WITHDRAWN,
                EVIDENCE_FIELD: str(values.get(EVIDENCE_FIELD) or ""),
                SIGNERS_FIELD: str(values.get(SIGNERS_FIELD) or ""),
                "重测负责人": "",
                "记录人": str(values.get("记录人") or "地层组"),
                "备注说明": str(values.get("备注说明") or "撤回入库可用状态，仅限未核清的层厚部分"),
                "status": RECEIPT_DEPTH_WITHDRAWN,
                "pending": True,
                "abnormal": False,
            }
            rows.append(entry)
            # 同步把该层已受理/曾重开但未交接的遗物受理单标记为受撤回影响，便于入库拦截。
            for receipt in rows:
                if (receipt.get("业务类型") == TYPE_ARTIFACT
                        and str(receipt.get("出土层位", "")) == str(stratum_code)
                        and receipt.get("深度复核状态") in (RECEIPT_ACCEPTED, RECEIPT_REOPENED)):
                    receipt["深度复核状态"] = RECEIPT_DEPTH_WITHDRAWN
                    receipt["status"] = RECEIPT_DEPTH_WITHDRAWN
            return entry, f"层位{stratum_code}的深度复核已撤回，仅影响未核清的层厚部分"

    def reopen_attribution(self, artifact_id: int, values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        """打开原归属再办入库：重开该遗物依据层位的深度复核。

        涉及地层修订的测量证据归给负责校订的人（重测负责人），并返回该遗物
        适用的层位解析依据。
        """
        with store.edit(self.MODULE):
            resolved = self.resolve_artifact_basis(artifact_id)
            if not resolved["ok"]:
                return None, resolved["message"]
            artifact = resolved["artifact"]
            stratum_code = resolved["stratum_code"]
            stratum_receipt = self._find_stratum_receipt(stratum_code)
            if stratum_receipt is None or stratum_receipt.get("深度复核状态") != RECEIPT_DEPTH_WITHDRAWN:
                return None, f"层位{stratum_code}不存在已撤回的深度复核，无需重开"
            reviewer = str(values.get("重测负责人") or "").strip()
            if not reviewer:
                return None, "缺少负责校订的重测负责人，无法重开归属"
            stratum_receipt["深度复核状态"] = RECEIPT_REOPENED
            stratum_receipt["status"] = RECEIPT_REOPENED
            stratum_receipt["重测负责人"] = reviewer
            artifact_receipt = self._find_artifact_receipt(str(artifact.get("遗物编号", "")))
            if artifact_receipt is not None:
                artifact_receipt["深度复核状态"] = RECEIPT_REOPENED
                artifact_receipt["status"] = RECEIPT_REOPENED
                artifact_receipt["重测负责人"] = reviewer
            return stratum_receipt, (
                f"原归属已重开，适用依据层位{stratum_code}，重测负责人{reviewer}"
            )

    # ------------------------------------------------------------------
    # 借层位解析依据查询：已受理藏品能继续哪项交接
    # ------------------------------------------------------------------
    def depth_review_blocked(self, stratum_code: str) -> bool:
        receipt = self._find_stratum_receipt(str(stratum_code))
        return bool(receipt and receipt.get("深度复核状态") == RECEIPT_DEPTH_WITHDRAWN)

    def available_handoffs(self, artifact_id: int) -> dict[str, Any]:
        """返回已受理藏品依据当前受理/撤回状态可继续办理的交接动作。"""
        resolved = self.resolve_artifact_basis(artifact_id)
        if not resolved["ok"]:
            return {"ok": False, "message": resolved["message"]}
        artifact = resolved["artifact"]
        artifact_code = str(artifact.get("遗物编号", ""))
        receipt = self._find_artifact_receipt(artifact_code)
        if receipt is None:
            return {"ok": True, "artifact_id": artifact_id, "accepted": False,
                    "receipt": None, "available_actions": [],
                    "message": "该遗物尚未经交接台受理现场确认"}
        blocked = self.depth_review_blocked(resolved["stratum_code"])
        if blocked:
            actions = ["重开原归属（深度复核）"]
        else:
            # 最后一次实物交接：入库归档仍在遗物原业务入口办理。
            actions = ["入库归档"] if artifact.get("status") != "已入库" else []
        return {
            "ok": True,
            "artifact_id": artifact_id,
            "accepted": True,
            "receipt": receipt,
            "basis": resolved["basis"]["stratum"] if resolved["basis"] else None,
            "depth_review_blocked": blocked,
            "available_actions": actions,
        }
