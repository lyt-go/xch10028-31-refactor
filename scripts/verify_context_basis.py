#!/usr/bin/env python3
"""层位解析依据重构的端到端核验脚本（通过真实 HTTP 接口）。

覆盖：
A. 普通无歧义档案既有行为不变（层序、详情字段、缺档回执、确认/入库口径）；
B. 交接台受理双签现场证据 -> 撤回深度复核 -> 入库拦截 -> 重开归属 -> 原入口入库；
C. 同一次遗物确认中探方/层位/复核资格矛盾记录被拒；
D. 与本次关系无关的同号层不串用；原层不存在返回既有缺档结果。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = "http://127.0.0.1:8011"
DB = "/tmp/verify_context_basis.sqlite3"

PASS = 0
FAIL = 0


def _encode_path(path: str) -> str:
    if "?" not in path:
        return path
    route, query = path.split("?", 1)
    pairs = urllib.parse.parse_qsl(query, keep_blank_values=True)
    return route + "?" + urllib.parse.urlencode(pairs, encoding="utf-8")


def call(method: str, path: str, payload: dict | None = None, expect_status: int = 200):
    data = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
    req = urllib.request.Request(
        BASE + _encode_path(path), data=data, method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        body = json.loads(exc.read().decode())
        if exc.code != expect_status:
            raise
        return exc.code, body


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def section(title: str) -> None:
    print(f"\n=== {title} ===")


def wait_ready(proc: subprocess.Popen) -> None:
    for _ in range(60):
        if proc.poll() is not None:
            output = proc.stdout.read().decode() if proc.stdout else ""
            raise RuntimeError(f"server exited early:\n{output}")
        try:
            call("GET", "/api/health")
            return
        except OSError:
            time.sleep(0.5)
    raise RuntimeError("server did not start")


def main() -> int:
    if os.path.exists(DB):
        os.remove(DB)
    env = dict(os.environ, WORKBENCH_DB=DB)
    venv_python = "/workspace/backend/.venv/bin/python"
    proc = subprocess.Popen(
        [venv_python, "-m", "uvicorn", "app.main:app",
         "--host", "127.0.0.1", "--port", "8011", "--log-level", "warning"],
        cwd="/workspace/backend", env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )
    try:
        wait_ready(proc)

        # ---------------- A. 既有行为不变 ----------------
        section("A. 普通无歧义档案既有行为不变")
        _, health = call("GET", "/api/health")
        check("健康检查模块数含 context_basis", health["modules"] == 19, str(health))

        _, profile = call("GET", "/api/stratum-profile?trench_code=TREN-0003")
        check("剖面层序/字段口径不变(count=1)", profile["count"] == 1, str(profile))
        item = profile["profile"][0]
        expected_keys = {"id", "code", "trench", "description", "soil_color", "thickness",
                         "inclusions", "recorder", "status", "artifact_count",
                         "sample_count", "artifacts", "samples"}
        check("剖面详情字段集合不变", set(item.keys()) == expected_keys, str(item.keys()))
        check("剖面同号解析仍指向本探方层", item["code"] == "STRA-0003" and item["trench"] == "TREN-0003")
        check("剖面遗物计数口径不变", item["artifact_count"] == 1 and item["artifacts"][0]["name"] == "骨针")

        _, arts = call("GET", "/api/artifact_register?size=200")
        check("遗物列表口径不变(total=18)", arts["total"] == 18, str(arts["total"]))

        # 无更正记录：既有确认流程照常（ARTI-0003 依据 STRA-0003 已复核）
        _, ok = call("POST", "/api/artifact_register/3/actions", {"action": "确认遗物"})
        check("无更正记录确认遗物成功(既有口径)", ok["ok"] and ok["entry"]["status"] == "已登记", ok.get("message"))
        _, ok = call("POST", "/api/artifact_register/3/actions", {"action": "入库归档"})
        check("无更正记录入库成功(既有口径)", ok["ok"] and ok["entry"]["status"] == "已入库", ok.get("message"))

        # 缺档回执（GET 详情与动作均保持既有消息）
        status, missing = call("GET", "/api/artifact_register/999", expect_status=404)
        check("缺档详情回执不变(404)", status == 404 and "999 不存在或已归档" in missing["detail"], str(missing))
        status, missing = call("POST", "/api/artifact_register/999/actions",
                               {"action": "确认遗物"}, expect_status=200)
        check("缺档动作回执不变(ok=false)", missing["ok"] is False
              and "999 不存在或已归档" in missing["message"], str(missing))

        # ---------------- B. 受理 -> 撤回 -> 拦截 -> 重开 -> 入库 ----------------
        section("B. ARTI-419 交接台受理与深度复核撤回流程")
        # 经原业务入口准备一条有合法依据的新探方/层位/遗物
        call("POST", "/api/trench_layout", {"values": {
            "探方编号": "TREN-0419", "所属遗址": "SITE-0003", "边长尺寸": "5×5m",
            "探方坐标": "E1,N1", "发掘层位": "第1层", "布设人": "技师H",
            "布设日期": "2026-12-01", "备注说明": "交接核验探方"}})
        _, trenches = call("GET", "/api/trench_layout?探方编号=TREN-0419&size=10")
        trench_id = trenches["items"][0]["id"]
        call("POST", f"/api/trench_layout/{trench_id}/actions", {"action": "确认探方"})
        call("POST", "/api/stratum_record", {"values": {
            "所属探方": "TREN-0419", "层位编号": "STRA-419",
            "土层描述": "核验文化层，黑褐色", "包含物特征": "陶片",
            "土质土色": "黑褐色", "层厚数据": "42cm", "记录人": "技师H",
            "备注说明": "待剖面核验"}})
        # 找到新记录 id 并把层位推进到已记录（原业务入口）
        _, strata = call("GET", "/api/stratum_record?所属探方=TREN-0419&size=10")
        stratum_id = strata["items"][0]["id"]
        call("POST", f"/api/stratum_record/{stratum_id}/actions", {"action": "确认层位"})
        call("POST", "/api/artifact_register", {"values": {
            "遗物编号": "ARTI-419", "出土地点": "TREN-0419", "出土层位": "STRA-419",
            "遗物类型": "陶器", "器物名称": "核验陶罐", "完整程度": "完整",
            "登记人": "技师H", "备注说明": "交接台核验件"}})
        _, arts = call("GET", "/api/artifact_register?遗物编号=ARTI-419&size=10")
        artifact_id = arts["items"][0]["id"]

        # B1 受理：缺双签证据应被拒
        status, bad = call("POST", f"/api/handoff/artifacts/{artifact_id}/confirmation",
                           {"双签现场证据": "", "双签人员": ""}, expect_status=400)
        check("无双签证据不予受理", status == 400 and "双签" in bad["detail"], str(bad))

        # B2 正式受理
        _, recv = call("POST", f"/api/handoff/artifacts/{artifact_id}/confirmation", {
            "双签现场证据": "剖面核对 STRA-419 现场双签确认单",
            "双签人员": "技师H、盘点员", "记录人": "交接台",
            "备注说明": "盘点员从剖面核了 STRA-419"})
        check("现场确认申请已受理并给受理号",
              recv["ok"] and str(recv["entry"]["受理号"]).startswith("RECV-")
              and recv["entry"]["深度复核状态"] == "已受理", recv.get("message"))
        receipt_no = recv["entry"]["受理号"]

        # 幂等：重复受理返回同一受理号
        _, recv2 = call("POST", f"/api/handoff/artifacts/{artifact_id}/confirmation", {
            "双签现场证据": "剖面核对 STRA-419 现场双签确认单",
            "双签人员": "技师H、盘点员"})
        check("重复受理幂等返回同一受理号", recv2["entry"]["受理号"] == receipt_no)

        # B3 受理不改变遗物状态，最后一次实物交接仍未办理
        _, art_now = call("GET", f"/api/artifact_register/{artifact_id}")
        check("受理后遗物仍为待登记（实物交接未办理）", art_now["status"] == "待登记", str(art_now["status"]))
        _, handoffs = call("GET", f"/api/handoff/artifacts/{artifact_id}/available-handoffs")
        check("受理后可继续入库归档交接", handoffs["available_actions"] == ["入库归档"], str(handoffs))

        # B4 正式入库前撤回该层深度复核（只冻结层厚部分）
        _, wd = call("POST", "/api/handoff/strata/STRA-419/depth-review/withdraw",
                     {"记录人": "地层组", "备注说明": "层厚未核清"})
        check("深度复核撤回登记成功", wd["ok"]
              and wd["entry"]["深度复核状态"] == "深度复核已撤回", wd.get("message"))

        # B5 旧发现记录与双签现场归属仍可查
        _, ledger = call("GET", "/api/context_basis?size=200")
        receipts = [r for r in ledger["items"] if r.get("遗物编号") == "ARTI-419"]
        check("双签现场归属仍可查", any(r["双签现场证据"] for r in receipts), str(ledger["total"]))
        _, old_stratum = call("GET", f"/api/stratum_record/{stratum_id}")
        check("旧地层发现记录与层厚字段未被改写",
              old_stratum["层厚数据"] == "42cm" and old_stratum["土层描述"] == "核验文化层，黑褐色",
              str(old_stratum))

        # B6 撤回后原业务入口入库被拦截
        _, blocked = call("POST", f"/api/artifact_register/{artifact_id}/actions",
                          {"action": "入库归档"})
        check("撤回期间入库被原入口拦截", blocked["ok"] is False
              and "深度复核已撤回" in blocked["message"], blocked.get("message"))
        _, handoffs2 = call("GET", f"/api/handoff/artifacts/{artifact_id}/available-handoffs")
        check("撤回后可办交接变为重开归属",
              handoffs2["depth_review_blocked"] is True
              and handoffs2["available_actions"] == ["重开原归属（深度复核）"], str(handoffs2))

        # B7 重开归属：测量证据归负责校订的人
        status, no_reviewer = call("POST", f"/api/handoff/artifacts/{artifact_id}/attribution/reopen",
                                   {"重测负责人": ""}, expect_status=400)
        check("重开必须指定重测负责人", status == 400 and "重测负责人" in no_reviewer["detail"], str(no_reviewer))
        _, reopen = call("POST", f"/api/handoff/artifacts/{artifact_id}/attribution/reopen",
                         {"重测负责人": "校订员Q", "备注说明": "地层修订重测"})
        check("原归属已重开并返回适用依据", reopen["ok"]
              and reopen["entry"]["依据层位"] == "STRA-419"
              and reopen["entry"]["重测负责人"] == "校订员Q", reopen.get("message"))

        # B8 重开后走原业务入口完成最后一次实物交接
        _, confirm = call("POST", f"/api/artifact_register/{artifact_id}/actions",
                          {"action": "确认遗物"})
        check("重开后原入口确认遗物成功", confirm["ok"] and confirm["entry"]["status"] == "已登记",
              confirm.get("message"))
        _, stored = call("POST", f"/api/artifact_register/{artifact_id}/actions",
                         {"action": "入库归档"})
        check("重开后原入口入库归档成功", stored["ok"] and stored["entry"]["status"] == "已入库",
              stored.get("message"))
        _, handoffs3 = call("GET", f"/api/handoff/artifacts/{artifact_id}/available-handoffs")
        check("入库后无剩余交接动作", handoffs3["available_actions"] == [], str(handoffs3))

        # B9 台账不开放通用登记，只能走交接台入口
        _, generic = call("POST", "/api/context_basis", {"values": {"受理号": "RECV-X"}})
        check("台账通用登记被拒", generic["ok"] is False and "交接台" in generic["message"], str(generic))

        # B10 撤回 -> 重开 -> 再撤回 -> 再重开 的完整循环，最新台账始终生效
        _, wd2 = call("POST", "/api/handoff/strata/STRA-419/depth-review/withdraw",
                      {"记录人": "地层组", "备注说明": "复测后层厚仍存疑"})
        check("二次撤回登记成功", wd2["entry"]["深度复核状态"] == "深度复核已撤回", wd2.get("message"))
        _, blocked2 = call("POST", f"/api/artifact_register/{artifact_id}/actions",
                           {"action": "入库归档"})
        check("二次撤回后入库再次被拦截", blocked2["ok"] is False
              and "深度复核已撤回" in blocked2["message"], blocked2.get("message"))
        _, reopen2 = call("POST", f"/api/handoff/artifacts/{artifact_id}/attribution/reopen",
                          {"重测负责人": "校订员R"})
        check("二次重开归到新校订人", reopen2["entry"]["重测负责人"] == "校订员R", reopen2.get("message"))
        _, stored2 = call("POST", f"/api/artifact_register/{artifact_id}/actions",
                          {"action": "入库归档"})
        check("二次重开后可再次入库", stored2["ok"] and stored2["entry"]["status"] == "已入库",
              stored2.get("message"))
        _, ledger2 = call("GET", "/api/context_basis?size=200")
        stratum_ledger = [r for r in ledger2["items"]
                          if r.get("业务类型") == "层位深度复核" and r.get("出土层位") == "STRA-419"]
        check("历次撤回/重开台账均留痕", len(stratum_ledger) >= 2
              and all(r.get("记录人") for r in stratum_ledger), str(len(stratum_ledger)))

        # B11 完整循环后重新受理仍幂等，受理号与双签归属不变
        _, recv3 = call("POST", f"/api/handoff/artifacts/{artifact_id}/confirmation", {
            "双签现场证据": "剖面核对 STRA-419 现场双签确认单",
            "双签人员": "技师H、盘点员"})
        check("循环后重新受理仍返回原受理号", recv3["entry"]["受理号"] == receipt_no
              and recv3["entry"]["双签现场证据"] == "剖面核对 STRA-419 现场双签确认单",
              f"{recv3['entry']['受理号']} vs {receipt_no}")
        _, ledger3 = call("GET", "/api/context_basis?业务类型=遗物现场确认&size=200")
        art_receipts = [r for r in ledger3["items"] if r.get("遗物编号") == "ARTI-419"]
        check("一件遗物仅一份现场确认受理单", len(art_receipts) == 1, str(len(art_receipts)))

        # ---------------- C. 矛盾记录校验 ----------------
        section("C. 探方/层位/复核资格矛盾的遗物确认被拒")
        call("POST", "/api/trench_layout", {"values": {
            "探方编号": "TREN-0420", "所属遗址": "SITE-0003", "边长尺寸": "5×5m",
            "探方坐标": "E2,N1", "发掘层位": "第1层", "布设人": "技师H",
            "布设日期": "2026-12-02", "备注说明": "矛盾核验探方"}})
        call("POST", "/api/stratum_record", {"values": {
            "所属探方": "TREN-0420", "层位编号": "STRA-420", "土层描述": "待复核层",
            "包含物特征": "炭屑", "土质土色": "灰色", "层厚数据": "20cm",
            "记录人": "技师H", "备注说明": "停在待记录，不具复核资格"}})
        call("POST", "/api/artifact_register", {"values": {
            "遗物编号": "ARTI-420A", "出土地点": "TREN-0420", "出土层位": "STRA-420",
            "遗物类型": "石器", "器物名称": "矛盾石片", "完整程度": "残破",
            "登记人": "技师H", "备注说明": "层位未达复核资格"}})
        _, arts = call("GET", "/api/artifact_register?遗物编号=ARTI-420A&size=10")
        art420 = arts["items"][0]["id"]
        _, no_qual = call("POST", f"/api/artifact_register/{art420}/actions",
                          {"action": "确认遗物"})
        check("复核资格不足时确认被拒", no_qual["ok"] is False
              and "复核资格" in no_qual["message"], no_qual.get("message"))

        # 探方与层位归属互相矛盾（层号存在但属于别的探方）：此时 STRA-419 仅属 TREN-0419
        call("POST", "/api/artifact_register", {"values": {
            "遗物编号": "ARTI-420B", "出土地点": "TREN-0420", "出土层位": "STRA-419",
            "遗物类型": "骨器", "器物名称": "矛盾骨锥", "完整程度": "完整",
            "登记人": "技师H", "备注说明": "探方与层位来源互相矛盾"}})
        _, arts = call("GET", "/api/artifact_register?遗物编号=ARTI-420B&size=10")
        art420b = arts["items"][0]["id"]
        _, conflict = call("POST", f"/api/artifact_register/{art420b}/actions",
                           {"action": "确认遗物"})
        check("探方与层位归属矛盾时确认被拒", conflict["ok"] is False
              and "矛盾" in conflict["message"], conflict.get("message"))
        status, recv_bad = call("POST", f"/api/handoff/artifacts/{art420b}/confirmation",
                                {"双签现场证据": "x", "双签人员": "a、b"}, expect_status=400)
        check("矛盾记录不能被交接台受理", status == 400 and "矛盾" in recv_bad["detail"], str(recv_bad))

        # ---------------- D. 同号层隔离与缺档 ----------------
        section("D. 无关同号层不串用、原层不存在走缺档")
        # 在另一探方再造同号层 STRA-419（与 TREN-0419 同号），不改变上面已办结论
        call("POST", "/api/stratum_record", {"values": {
            "所属探方": "TREN-0420", "层位编号": "STRA-419", "土层描述": "另一探方同号层",
            "包含物特征": "无", "土质土色": "黄色", "层厚数据": "9cm",
            "记录人": "技师H", "备注说明": "同号层隔离核验"}})
        _, same_rows = call("GET", "/api/stratum_record?层位编号=STRA-419&size=10")
        check("同号层存在于两个探方", same_rows["total"] == 2, str(same_rows["total"]))
        # ARTI-419 的解析依据仍只指向 TREN-0419 的那一层，查询/确认不受同号层影响
        _, basis_view = call("GET", f"/api/handoff/artifacts/{artifact_id}/available-handoffs")
        check("同号层不改变已办查询的依据探方",
              basis_view["basis"]["所属探方"] == "TREN-0419", str(basis_view.get("basis")))
        _, profile_419 = call("GET", "/api/stratum-profile?trench_code=TREN-0419")
        check("剖面按探方隔离同号层",
              len(profile_419["profile"]) == 1
              and profile_419["profile"][0]["trench"] == "TREN-0419", str(profile_419))
        # 同号层补报后，该记录解析到本探方同号层（待记录），仍不能确认——
        # 同号层补报不会把跨探方的矛盾记录"修正"为可确认。
        _, conflict2 = call("POST", f"/api/artifact_register/{art420b}/actions",
                            {"action": "确认遗物"})
        check("同号层补报后矛盾/无资格记录仍不能确认", conflict2["ok"] is False
              and ("矛盾" in conflict2["message"] or "复核资格" in conflict2["message"]),
              conflict2.get("message"))

        # 原层不存在：确认动作返回既有缺档口径
        call("POST", "/api/artifact_register", {"values": {
            "遗物编号": "ARTI-404", "出土地点": "TREN-0420", "出土层位": "STRA-NOPE",
            "遗物类型": "木器", "器物名称": "缺档木器", "完整程度": "完整",
            "登记人": "技师H", "备注说明": "层位不存在"}})
        _, arts = call("GET", "/api/artifact_register?遗物编号=ARTI-404&size=10")
        art404 = arts["items"][0]["id"]
        _, miss_act = call("POST", f"/api/artifact_register/{art404}/actions",
                           {"action": "确认遗物"})
        check("原层不存在时确认返回既有缺档口径", miss_act["ok"] is False
              and "上游stratum_record中不存在关联记录" in miss_act["message"], miss_act.get("message"))
        status, miss_wd = call("POST", "/api/handoff/strata/STRA-NOPE/depth-review/withdraw",
                               {"记录人": "地层组"}, expect_status=400)
        check("撤回不存在层位走缺档提示", status == 400 and "不存在" in miss_wd["detail"], str(miss_wd))

        print(f"\n合计：PASS={PASS} FAIL={FAIL}")
        return 1 if FAIL else 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())
