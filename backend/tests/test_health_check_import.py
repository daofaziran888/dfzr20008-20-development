"""院外体检报告收件、核对、回写与追溯的业务测试。"""
from __future__ import annotations

import pytest


def _import(client, files, **extra):
    payload = {"files": files, "导入人": "健康管理师-王", **extra}
    resp = client.post("/api/health-check-import/import", json=payload)
    assert resp.status_code == 200
    return resp.json()


def _receipt_by_file(result, filename):
    return next(r for r in result["receipts"] if r["文件名"] == filename)


class TestOwnership:
    def test_receipts_created_per_file(self, client, seed_store):
        result = _import(client, [
            {"文件名": "刘建国-体检.pdf", "预约编号": "APPT-2025-0007", "档案编号": "HEAL-0003",
             "老人姓名": "刘建国", "项目列表": [{"项目": "血糖", "结果": "7.2"}]},
        ])
        assert result["ok"] is True
        receipt = result["receipts"][0]
        assert receipt["收件状态"] == "已收件"
        assert receipt["健康档案ID"] == 3
        assert receipt["预约ID"] == 7

    def test_same_name_cannot_replace_archive_no(self, client, seed_store):
        # 两个张德明（ELDE-0001 / ELDE-0011），只写姓名不能收件。
        result = _import(client, [
            {"文件名": "同名-体检.pdf", "老人姓名": "张德明",
             "项目列表": [{"项目": "血压", "结果": "140/90"}]},
        ])
        receipt = result["receipts"][0]
        assert receipt["收件状态"] == "待复核"
        assert "姓名" in "".join(receipt["问题"])
        assert receipt["健康档案ID"] is None

    def test_archive_no_identifies_late_same_name_report(self, client, seed_store):
        result = _import(client, [
            {"文件名": "张德明-11.pdf", "档案编号": "HEAL-0011", "老人姓名": "张德明",
             "项目列表": [{"项目": "尿酸", "结果": "430"}]},
        ])
        receipt = result["receipts"][0]
        assert receipt["收件状态"] == "已收件"
        assert receipt["健康档案ID"] == 11
        assert receipt["预约ID"] == 8

    def test_mismatched_name_and_archive_goes_to_review(self, client, seed_store):
        result = _import(client, [
            {"文件名": "错名.pdf", "档案编号": "HEAL-0011", "老人姓名": "张德明X",
             "项目列表": [{"项目": "尿酸", "结果": "430"}]},
        ])
        assert result["receipts"][0]["收件状态"] == "待复核"

    def test_unscheduled_check_rejected(self, client, seed_store):
        rows = seed_store.rows("health_check")
        rows[0]["预约状态"] = "未安排"
        rows[0]["status"] = "草稿"
        result = _import(client, [
            {"文件名": "未约.pdf", "预约编号": "APPT-2025-0001", "档案编号": "HEAL-0001",
             "项目列表": [{"项目": "血脂", "结果": "2.1"}]},
        ])
        receipt = result["receipts"][0]
        assert receipt["收件状态"] == "已拒绝"


class TestVersioning:
    def test_correction_same_batch_supersedes_original(self, client, seed_store):
        result = _import(client, [
            {"文件名": "原报告.pdf", "预约编号": "APPT-2025-0007", "档案编号": "HEAL-0003",
             "报告类型": "体检报告", "项目列表": [{"项目": "血糖", "结果": "7.2"}]},
            {"文件名": "更正.pdf", "预约编号": "APPT-2025-0007", "档案编号": "HEAL-0003",
             "报告类型": "机构更正报告", "更正回执": "原报告.pdf",
             "项目列表": [{"项目": "血糖", "结果": "6.4"}]},
        ])
        original = _receipt_by_file(result, "原报告.pdf")
        correction = _receipt_by_file(result, "更正.pdf")
        assert original["收件状态"] == "已收件"
        assert correction["收件状态"] == "已收件"
        assert correction["更正目标回执"] == original["回执编号"]

        # 同一项目只有一个有效结果，且是更正后的值。
        valid = [r for r in seed_store.rows("health_check_result")
                 if r["预约ID"] == 7 and r["项目"] == "血糖" and r["有效"]]
        assert len(valid) == 1
        assert valid[0]["结果"] == "6.4"
        assert valid[0]["原始值"] == "7.2"

    def test_conflicting_non_correction_needs_review(self, client, seed_store):
        _import(client, [
            {"文件名": "A.pdf", "预约编号": "APPT-2025-0007", "档案编号": "HEAL-0003",
             "项目列表": [{"项目": "血压", "结果": "160/95"}]},
        ])
        second = _import(client, [
            {"文件名": "B.pdf", "预约编号": "APPT-2025-0007", "档案编号": "HEAL-0003",
             "项目列表": [{"项目": "血压", "结果": "150/88"}]},
        ])
        receipt = second["receipts"][0]
        assert any(item.get("待复核") for item in receipt["项目列表"])
        assert second["pending_review"] >= 1

    def test_resubmitted_file_is_duplicate(self, client, seed_store):
        file = {"文件名": "同文件.pdf", "预约编号": "APPT-2025-0007", "档案编号": "HEAL-0003",
                "文件指纹": "fp-001", "项目列表": [{"项目": "血糖", "结果": "7.2"}]}
        first = _import(client, [file])
        assert first["receipts"][0]["收件状态"] == "已收件"
        second = _import(client, [file])
        dup = second["receipts"][0]
        assert dup["收件状态"] == "重复投递"
        assert dup["重复于回执"] == first["receipts"][0]["回执编号"]
        rows = [r for r in seed_store.rows("health_check_result") if r["预约ID"] == 7]
        assert len(rows) == 1

    def test_same_value_reports_do_not_add_versions(self, client, seed_store):
        _import(client, [
            {"文件名": "A.pdf", "预约编号": "APPT-2025-0007", "档案编号": "HEAL-0003",
             "项目列表": [{"项目": "血糖", "结果": "7.2"}]},
            {"文件名": "B.pdf", "预约编号": "APPT-2025-0007", "档案编号": "HEAL-0003",
             "项目列表": [{"项目": "血糖", "结果": "7.2"}]},
        ])
        rows = [r for r in seed_store.rows("health_check_result")
                if r["预约ID"] == 7 and r["项目"] == "血糖"]
        assert len(rows) == 1


class TestWriteBack:
    def test_confirm_then_write_then_idempotent(self, client, seed_store):
        result = _import(client, [
            {"文件名": "报告.pdf", "预约编号": "APPT-2025-0007", "档案编号": "HEAL-0003",
             "项目列表": [{"项目": "血糖", "结果": "6.9"}]},
        ])
        rid = result["receipts"][0]["id"]

        # 未确认前不能回写
        resp = client.post(f"/api/health-check-import/receipts/{rid}/writeback", json={})
        assert resp.json()["ok"] is False

        confirm = client.post(f"/api/health-check-import/receipts/{rid}/confirm", json={})
        assert confirm.json()["ok"] is True
        assert confirm.json()["receipt"]["确认状态"] == "已确认"

        first = client.post(f"/api/health-check-import/receipts/{rid}/writeback", json={})
        assert first.json()["ok"] is True
        assert first.json()["already_written"] is False

        hf = client.get("/api/health_file/3").json()
        assert "回执 " + result["receipts"][0]["回执编号"] in hf["备注说明"]
        assert hf["关联体检导入回执"] == [result["receipts"][0]["回执编号"]]

        second = client.post(f"/api/health-check-import/receipts/{rid}/writeback", json={})
        assert second.json()["ok"] is True
        assert second.json()["already_written"] is True
        hf2 = client.get("/api/health_file/3").json()
        assert hf2["备注说明"].count(result["receipts"][0]["回执编号"]) == 1

    def test_batch_confirm_covers_first_report_and_correction(self, client, seed_store):
        result = _import(client, [
            {"文件名": "首份.pdf", "预约编号": "APPT-2025-0007", "档案编号": "HEAL-0003",
             "项目列表": [{"项目": "血糖", "结果": "7.2"}]},
            {"文件名": "更正.pdf", "预约编号": "APPT-2025-0007", "档案编号": "HEAL-0003",
             "报告类型": "机构更正报告", "更正回执": "首份.pdf",
             "项目列表": [{"项目": "血糖", "结果": "6.4"}]},
        ])
        batch_id = result["batch_id"]
        confirmed = client.post(f"/api/health-check-import/batches/{batch_id}/confirm", json={})
        assert confirmed.json()["ok"] is True
        assert len(confirmed.json()["results"]) == 2

        original = _receipt_by_file(result, "首份.pdf")
        # 原报告已被更正替换，回写时没有当前有效项目。
        write = client.post(
            f"/api/health-check-import/receipts/{original['id']}/writeback", json={})
        assert write.json()["ok"] is False

        correction = _receipt_by_file(result, "更正.pdf")
        write2 = client.post(
            f"/api/health-check-import/receipts/{correction['id']}/writeback", json={})
        assert write2.json()["ok"] is True
        hf = client.get("/api/health_file/3").json()
        assert "6.4" in hf["备注说明"]
        assert "7.2" not in hf["备注说明"]

    def test_trace_old_receipt_finds_correction(self, client, seed_store):
        result = _import(client, [
            {"文件名": "首份.pdf", "预约编号": "APPT-2025-0007", "档案编号": "HEAL-0003",
             "项目列表": [{"项目": "血糖", "结果": "7.2"}]},
        ])
        rid = result["receipts"][0]["id"]
        client.post(f"/api/health-check-import/receipts/{rid}/confirm", json={})
        assert client.post(
            f"/api/health-check-import/receipts/{rid}/writeback", json={}).json()["ok"]

        correction = _import(client, [
            {"文件名": "更正.pdf", "预约编号": "APPT-2025-0007", "档案编号": "HEAL-0003",
             "报告类型": "机构更正报告", "更正回执": result["receipts"][0]["回执编号"],
             "项目列表": [{"项目": "血糖", "结果": "6.4"}]},
        ])
        trace = client.get(f"/api/health-check-import/receipts/{rid}/trace").json()
        assert trace["original_values"][0]["结果"] == "7.2"
        assert trace["current_effective"][0]["结果"] == "6.4"
        assert any(c.get("回执编号") == correction["receipts"][0]["回执编号"]
                   for c in trace["corrections"])
        assert trace["writebacks"][0]["状态"] == "已写回"


class TestInterruptedWriteBack:
    def test_interrupt_then_reconcile_then_supplement(self, client, seed_store):
        result = _import(client, [
            {"文件名": "首份.pdf", "预约编号": "APPT-2025-0007", "档案编号": "HEAL-0003",
             "项目列表": [{"项目": "血糖", "结果": "7.2"}]},
        ])
        rid = result["receipts"][0]["id"]
        client.post(f"/api/health-check-import/receipts/{rid}/confirm", json={})
        interrupted = client.post(
            f"/api/health-check-import/receipts/{rid}/writeback", json={"模拟中断": True})
        assert interrupted.json()["ok"] is False
        assert interrupted.json()["interrupted"] is True

        # 健康档案未被写脏
        hf = client.get("/api/health_file/3").json()
        assert result["receipts"][0]["回执编号"] not in hf.get("备注说明", "")

        status = client.get(f"/api/health-check-import/receipts/{rid}/writeback").json()
        assert status["回写状态"] == "回写中断"
        assert status["current_results"][0]["结果"] == "7.2"

        reconcile = client.get(f"/api/health-check-import/receipts/{rid}/reconcile").json()
        assert reconcile["旧回执"]["回执编号"] == result["receipts"][0]["回执编号"]
        assert reconcile["can_supplement"] is True

        supplement = client.post(
            f"/api/health-check-import/receipts/{rid}/supplement",
            json={"已核对原回执": True,
                  "项目列表": [{"项目": "血糖", "结果": "6.8"}]})
        assert supplement.json()["ok"] is True
        supp = supplement.json()["补件回执"][0]
        assert supp["收件状态"] == "已收件"
        assert supp["补件于回执"] == result["receipts"][0]["回执编号"]

        client.post(f"/api/health-check-import/receipts/{supp['id']}/confirm", json={})
        written = client.post(
            f"/api/health-check-import/receipts/{supp['id']}/writeback", json={})
        assert written.json()["ok"] is True
        hf2 = client.get("/api/health_file/3").json()
        assert "6.8" in hf2["备注说明"]

    def test_completed_writeback_cannot_be_supplemented(self, client, seed_store):
        result = _import(client, [
            {"文件名": "首份.pdf", "预约编号": "APPT-2025-0007", "档案编号": "HEAL-0003",
             "项目列表": [{"项目": "血糖", "结果": "7.2"}]},
        ])
        rid = result["receipts"][0]["id"]
        client.post(f"/api/health-check-import/receipts/{rid}/confirm", json={})
        client.post(f"/api/health-check-import/receipts/{rid}/writeback", json={})
        resp = client.post(
            f"/api/health-check-import/receipts/{rid}/supplement",
            json={"项目列表": [{"项目": "血糖", "结果": "6.8"}]})
        assert resp.json()["ok"] is False


class TestReviewQueue:
    def test_pending_reviews_lists_unowned_and_ambiguous(self, client, seed_store):
        _import(client, [
            {"文件名": "同名.pdf", "老人姓名": "张德明",
             "项目列表": [{"项目": "血压", "结果": "140/90"}]},
        ])
        pending = client.get("/api/health-check-import/pending-reviews").json()
        assert pending["total"] >= 1
        assert any("姓名" in item["原因"] for item in pending["items"])

    def test_resolve_ownership_then_accept(self, client, seed_store):
        result = _import(client, [
            {"文件名": "同名.pdf", "老人姓名": "张德明",
             "项目列表": [{"项目": "血压", "结果": "140/90"}]},
        ])
        rid = result["receipts"][0]["id"]
        resolved = client.post(
            f"/api/health-check-import/receipts/{rid}/review",
            json={"档案编号": "HEAL-0011"}).json()
        assert resolved["ok"] is True
        assert resolved["receipt"]["收件状态"] == "已收件"
        assert resolved["receipt"]["健康档案ID"] == 11
        assert resolved["receipt"]["预约ID"] == 8

    def test_unique_name_alone_still_not_accepted(self, client, seed_store):
        # 刘建国只有一个同名老人，但姓名仍然不能代替档案编号/预约身份。
        result = _import(client, [
            {"文件名": "刘建国-无档案号.pdf", "老人姓名": "刘建国",
             "项目列表": [{"项目": "血糖", "结果": "7.2"}]},
        ])
        receipt = result["receipts"][0]
        assert receipt["收件状态"] == "待复核"
        assert receipt["健康档案ID"] is None

    def test_duplicate_receipt_cannot_be_confirmed_or_written(self, client, seed_store):
        file = {"文件名": "dup.pdf", "预约编号": "APPT-2025-0007", "档案编号": "HEAL-0003",
                "文件指纹": "fp-dup", "项目列表": [{"项目": "血糖", "结果": "7.2"}]}
        first = _import(client, [file])
        first_id = first["receipts"][0]["id"]
        client.post(f"/api/health-check-import/receipts/{first_id}/confirm", json={})
        client.post(f"/api/health-check-import/receipts/{first_id}/writeback", json={})

        dup = _import(client, [file])["receipts"][0]
        confirm = client.post(
            f"/api/health-check-import/receipts/{dup['id']}/confirm", json={}).json()
        assert confirm["ok"] is False
        write = client.post(
            f"/api/health-check-import/receipts/{dup['id']}/writeback", json={}).json()
        assert write["ok"] is False

        hf = client.get("/api/health_file/3").json()
        assert hf["备注说明"].count(first["receipts"][0]["回执编号"]) == 1

    def test_late_correction_still_references_written_receipt(self, client, seed_store):
        first = _import(client, [
            {"文件名": "首份.pdf", "预约编号": "APPT-2025-0007", "档案编号": "HEAL-0003",
             "项目列表": [{"项目": "血糖", "结果": "7.2"}]},
        ])
        rid = first["receipts"][0]["id"]
        client.post(f"/api/health-check-import/receipts/{rid}/confirm", json={})
        client.post(f"/api/health-check-import/receipts/{rid}/writeback", json={})

        correction = _import(client, [
            {"文件名": "更正.pdf", "预约编号": "APPT-2025-0007", "档案编号": "HEAL-0003",
             "报告类型": "机构更正报告", "更正回执": first["receipts"][0]["回执编号"],
             "项目列表": [{"项目": "血糖", "结果": "6.1"}]},
        ])["receipts"][0]
        assert correction["更正目标回执"] == first["receipts"][0]["回执编号"]

        client.post(f"/api/health-check-import/receipts/{correction['id']}/confirm", json={})
        written = client.post(
            f"/api/health-check-import/receipts/{correction['id']}/writeback", json={}).json()
        assert written["ok"] is True
        trace = client.get(f"/api/health-check-import/receipts/{rid}/trace").json()
        assert trace["original_values"][0]["结果"] == "7.2"
        assert trace["current_effective"][0]["结果"] == "6.1"
