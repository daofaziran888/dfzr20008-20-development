"""定期体检院外报告收件领域服务。

收件、核对、版本管理和回写都围绕「体检导入回执」展开：

* 一份报告文件对应一张回执，回执里保留原始项目、归属校验结果和更正链；
* 归属只认预约编号/档案编号，姓名只用于交叉核对，绝不作为唯一依据；
* 同一预约、同一项目只保留一个当前有效结果，重投同一文件只登记重复回执；
* 健康档案只按已确认回执中当前有效的内容回写，回写动作幂等；
* 无法确定归属或有效版本的内容进入待复核，由健康管理师继续处理。

数据仍保存在内存仓库里，测试或服务重启后由种子数据重新初始化。
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any

from app.store import store

# 内部表不放进 SEED_ROWS，避免改变对外可见的 18 个业务模块数量。
BATCH_TABLE = "health_check_import_batch"
RECEIPT_TABLE = "health_check_import_receipt"
RESULT_TABLE = "health_check_result"
WRITEBACK_TABLE = "health_check_writeback"

REPORT_TYPES = {"体检报告", "考核项目结果", "机构更正报告"}
CORRECTION_TYPES = {"机构更正报告"}
ACCEPTED = "已收件"
PENDING_REVIEW = "待复核"
REJECTED = "已拒绝"
DUPLICATE = "重复投递"

CONFIRM_PENDING = "待确认"
CONFIRM_DONE = "已确认"
CONFIRM_PARTIAL = "部分确认"

WRITE_NONE = "未回写"
WRITE_INTERRUPTED = "回写中断"
WRITE_DONE = "已写回"


# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------

def _now() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")


def _next_id(table: str) -> int:
    return max((int(row.get("id", 0)) for row in store.rows(table)), default=0) + 1


def _pick(data: dict[str, Any], *keys: str, default: Any = None) -> Any:
    """按顺序读取第一个存在且非空的字段，兼容中英文和不同调用方命名。"""
    for key in keys:
        if key in data and data[key] is not None and str(data[key]).strip() != "":
            return data[key]
    return default


def _text(data: dict[str, Any], *keys: str, default: str = "") -> str:
    value = _pick(data, *keys, default=default)
    return str(value).strip() if value is not None else default


def _as_int(value: Any) -> int | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _normalise_report_type(value: str) -> str:
    raw = (value or "").strip()
    lowered = raw.casefold()
    if raw in REPORT_TYPES:
        return raw
    if any(key in raw for key in ("更正", "修正", "补充报告")) or "correct" in lowered:
        return "机构更正报告"
    if any(key in raw for key in ("考核", "评估", "assess")) or "assess" in lowered:
        return "考核项目结果"
    if any(key in raw for key in ("体检", "检查", "report", "check")):
        return "体检报告"
    return "体检报告"


def _normalise_items(raw_items: Any) -> list[dict[str, str]]:
    """把 [{项目,结果}] 或 ["血压:150/90"] 统一成项目列表。"""
    if not raw_items:
        return []
    if isinstance(raw_items, dict):
        raw_items = [
            {"项目": key, "结果": value}
            for key, value in raw_items.items()
        ]
    if not isinstance(raw_items, list):
        raw_items = [raw_items]

    items: list[dict[str, str]] = []
    for raw in raw_items:
        if isinstance(raw, str):
            name, _, value = raw.partition(":")
            if not value:
                name, _, value = raw.partition("：")
            item = {"项目": name.strip(), "结果": value.strip()}
        elif isinstance(raw, dict):
            item = {
                "项目": _text(raw, "项目", "项目名称", "name", "item", "project"),
                "结果": _text(raw, "结果", "结果值", "value", "result", "finding"),
                "单位": _text(raw, "单位", "unit"),
                "参考范围": _text(raw, "参考范围", "参考值", "reference", "range"),
            }
        else:
            continue
        if item.get("项目"):
            items.append(item)
    return items


def _stable_fingerprint(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _file_fingerprint(file: dict[str, Any], items: list[dict[str, str]],
                      report_type: str) -> str:
    explicit = _text(file, "文件指纹", "指纹", "fingerprint", "checksum", "hash")
    if explicit:
        return explicit
    content = _pick(file, "内容", "文件内容", "content", "raw")
    if content is not None:
        return hashlib.sha256(str(content).encode("utf-8")).hexdigest()
    return _stable_fingerprint({
        "报告类型": report_type,
        "预约编号": _text(file, "预约编号", "预约号", "appointment_no", "appointment"),
        "预约ID": _pick(file, "预约ID", "appointment_id"),
        "档案编号": _text(file, "档案编号", "健康档案编号", "archive_no", "file_no"),
        "体检机构": _text(file, "体检机构", "机构", "institution", "agency"),
        "报告日期": _text(file, "报告日期", "体检日期", "report_date", "date"),
        "更正目标": _text(file, "更正回执", "更正目标", "corrects", "corrects_receipt"),
        "项目": items,
    })


def _batch_no(batch_id: int) -> str:
    return f"HCIB-{batch_id:04d}"


def _receipt_no(receipt_id: int) -> str:
    return f"HCIM-{receipt_id:04d}"


def _same_value(left: Any, right: Any) -> bool:
    def norm(value: Any) -> str:
        return str(value or "").replace(" ", "").replace("，", ",").strip().casefold()

    return norm(left) == norm(right)


# ---------------------------------------------------------------------------
# 归属解析：预约编号/档案编号优先，姓名只做交叉核对
# ---------------------------------------------------------------------------

def _scheduled_status(check: dict[str, Any]) -> bool:
    """只有已安排的体检才能收件。"""
    if str(check.get("status", "")) == "已撤回":
        return False
    appointment_state = str(check.get("预约状态", "")).strip()
    if appointment_state:
        return appointment_state in {"已安排", "已完成", "已确认"}
    # 旧数据没有预约状态时，用状态和关联关系兜底；草稿视为尚未安排。
    return str(check.get("status", "")) not in {"草稿", "已撤回"}


def _find_health_file(archive_no: str) -> list[dict[str, Any]]:
    if not archive_no:
        return []
    return [
        hf for hf in store.rows("health_file")
        if archive_no in {
            str(hf.get("登记编号", "")).strip(),
            str(hf.get("档案编号", "")).strip(),
        }
    ]


def _scheduled_checks_for_file(health_file_id: int) -> list[dict[str, Any]]:
    return [
        check for check in store.rows("health_check")
        if _as_int(check.get("关联健康档案ID")) == health_file_id
        and _scheduled_status(check)
    ]


def _resolve_ownership(file: dict[str, Any]) -> dict[str, Any]:
    """返回归属解析结果，包含 appointment / health_file / elder 或待复核原因。"""
    appointment_id = _as_int(_pick(file, "预约ID", "体检ID", "check_id", "appointment_id"))
    appointment_no = _text(file, "预约编号", "预约号", "appointment_no", "appointment")
    archive_no = _text(file, "档案编号", "健康档案编号", "archive_no", "file_no")
    elder_name = _text(file, "老人姓名", "姓名", "elder_name", "name")

    checks = list(store.rows("health_check"))
    check: dict[str, Any] | None = None
    appointment_seen = False
    if appointment_id is not None:
        check = next((row for row in checks if _as_int(row.get("id")) == appointment_id), None)
        if check is None:
            return {"ok": False, "reason": f"预约 {appointment_id} 不存在，无法确定归属"}
    elif appointment_no:
        matches = [
            row for row in checks
            if appointment_no in {
                str(row.get("预约编号", "")).strip(),
                str(row.get("登记编号", "")).strip(),
            }
        ]
        if len(matches) > 1:
            return {"ok": False, "reason": f"预约编号 {appointment_no} 命中多条体检，需人工核对"}
        if len(matches) == 1:
            check = matches[0]
        else:
            # 预约编号也可能来自本次导入自己生成的预约回执，继续按档案编号核对。
            appointment_seen = True

    hf_matches = _find_health_file(archive_no) if archive_no else []
    health_file: dict[str, Any] | None = None
    if archive_no:
        if len(hf_matches) > 1:
            return {"ok": False, "reason": f"档案编号 {archive_no} 命中多份健康档案，需人工核对"}
        if not hf_matches:
            # 也兼容机构把老人登记编号当作档案编号送件。
            elder_matches = [
                elder for elder in store.rows("elder")
                if archive_no == str(elder.get("登记编号", "")).strip()
            ]
            if len(elder_matches) == 1:
                hf_matches = [
                    hf for hf in store.rows("health_file")
                    if _as_int(hf.get("关联老人ID")) == _as_int(elder_matches[0].get("id"))
                ]
            if len(hf_matches) != 1:
                return {"ok": False, "reason": f"档案编号 {archive_no} 无法匹配健康档案"}
        health_file = hf_matches[0]

    if check is None:
        if appointment_seen:
            return {
                "ok": False,
                "reason": f"预约编号 {appointment_no} 未匹配到已安排的体检，不能仅凭档案编号替代预约身份",
            }
        if health_file is None:
            # 姓名不足以收件，即使全库只有一个同名老人也不行。
            reason = "缺少档案编号和预约身份，不能仅凭姓名确定归属"
            if elder_name:
                reason = f"报告仅有姓名「{elder_name}」，缺少档案编号和预约身份，不能仅凭姓名收件"
            return {"ok": False, "reason": reason}
        scheduled = _scheduled_checks_for_file(_as_int(health_file.get("id")) or 0)
        if len(scheduled) == 1:
            check = scheduled[0]
        elif len(scheduled) > 1:
            return {"ok": False, "reason": "该档案存在多个已安排体检，缺少预约编号，需人工核对"}
        else:
            return {"ok": False, "reason": "该健康档案没有已安排的体检，暂不能收件"}

    if not _scheduled_status(check):
        return {
            "ok": False,
            "reason": f"体检 {check.get('预约编号') or check.get('登记编号') or check.get('id')} 尚未安排，不能收件",
            "appointment": check,
            "rejected": True,
        }

    check_hf_id = _as_int(check.get("关联健康档案ID"))
    if health_file is None:
        if check_hf_id is not None:
            health_file = store.find("health_file", check_hf_id)
        if health_file is None:
            return {"ok": False, "reason": "预约缺少关联健康档案，无法确定归属"}

    if check_hf_id is not None and _as_int(health_file.get("id")) != check_hf_id:
        return {
            "ok": False,
            "reason": "档案编号与预约关联的健康档案不一致，需人工核对",
            "appointment": check,
            "conflict": True,
        }

    elder_id = _as_int(check.get("关联老人ID")) or _as_int(health_file.get("关联老人ID"))
    elder = store.find("elder", elder_id) if elder_id is not None else None
    if elder is None:
        return {"ok": False, "reason": "预约缺少关联老人，无法确定归属", "appointment": check}

    if elder_name and elder_name != str(elder.get("姓名", "")).strip():
        # 同名老人只是名称相同，不能拿姓名替代档案/预约；名称不一致同样需要复核。
        return {
            "ok": False,
            "reason": (
                f"报告姓名「{elder_name}」与档案「{health_file.get('登记编号', '')}」"
                f"关联老人「{elder.get('姓名', '')}」不一致，需人工核对"
            ),
            "appointment": check,
            "conflict": True,
        }

    return {
        "ok": True,
        "appointment": check,
        "health_file": health_file,
        "elder": elder,
    }


# ---------------------------------------------------------------------------
# 导入批次
# ---------------------------------------------------------------------------

def import_reports(payload: dict[str, Any]) -> dict[str, Any]:
    """批量接收院外报告。每一份文件独立生成回执，坏的不会拖累好的。"""
    if isinstance(payload, list):
        payload = {"files": payload}
    if not isinstance(payload, dict):
        return {"ok": False, "message": "导入内容必须是文件列表或带 files 的对象"}

    raw_files = _pick(payload, "files", "reports", "报告列表", "文件列表", "items", default=[])
    if isinstance(raw_files, dict):
        raw_files = [raw_files]
    if not isinstance(raw_files, list) or not raw_files:
        return {"ok": False, "message": "请至少提供一份待收件的体检报告"}

    importer = _text(payload, "导入人", "操作人", "健康管理师", "importer", "operator", default="健康管理师")
    source = _text(payload, "来源", "source", default="院外报告")
    auto_confirm = bool(_pick(payload, "自动确认", "auto_confirm", default=False))

    batches = store.rows(BATCH_TABLE)
    batch_id = _next_id(BATCH_TABLE)
    batch_no = _batch_no(batch_id)
    batch = {
        "id": batch_id,
        "批次编号": batch_no,
        "来源": source,
        "导入人": importer,
        "文件数": len(raw_files),
        "收件数": 0,
        "待复核数": 0,
        "已拒绝数": 0,
        "重复投递数": 0,
        "创建时间": _now(),
        "status": "已导入",
        "pending": True,
        "abnormal": False,
    }
    batches.append(batch)

    receipts_table = store.rows(RECEIPT_TABLE)
    seen_fingerprints = {
        str(row.get("文件指纹", "")): row
        for row in receipts_table
        if str(row.get("收件状态", "")) in {ACCEPTED, PENDING_REVIEW, CONFIRM_DONE, CONFIRM_PARTIAL}
    }

    created: list[dict[str, Any]] = []
    # 第一阶段：解析归属，先建回执。这样更正报告即使排在原报告前面也能找到目标。
    for index, raw_file in enumerate(raw_files, start=1):
        if not isinstance(raw_file, dict):
            raw_file = {"内容": str(raw_file)}
        items = _normalise_items(_pick(raw_file, "项目列表", "项目结果", "items", "results", "明细"))
        report_type = _normalise_report_type(
            _text(raw_file, "报告类型", "类型", "report_type", "type"))
        filename = _text(raw_file, "文件名", "报告文件", "filename", "file_name",
                         default=f"报告-{index}.pdf")
        fingerprint = _file_fingerprint(raw_file, items, report_type)

        receipt_id = _next_id(RECEIPT_TABLE)
        receipt: dict[str, Any] = {
            "id": receipt_id,
            "回执编号": _receipt_no(receipt_id),
            "批次ID": batch_id,
            "批次编号": batch_no,
            "序号": index,
            "文件名": filename,
            "文件指纹": fingerprint,
            "报告类型": report_type,
            "收件状态": ACCEPTED,
            "确认状态": CONFIRM_PENDING,
            "回写状态": WRITE_NONE,
            "导入人": importer,
            "导入时间": _now(),
            "报告日期": _text(raw_file, "报告日期", "体检日期", "report_date", "date"),
            "体检机构": _text(raw_file, "体检机构", "机构", "institution", "agency"),
            "老人姓名": _text(raw_file, "老人姓名", "姓名", "elder_name", "name"),
            "预约ID": None,
            "预约编号": "",
            "健康档案ID": None,
            "档案编号": "",
            "关联老人ID": None,
            "项目列表": [],
            "问题": [],
            "更正目标回执": "",
            "重复于回执": "",
            "补件于回执": "",
            "回写结果": None,
            "status": ACCEPTED,
            "pending": True,
            "abnormal": False,
        }
        receipt["项目列表"] = [
            {**item, "结果版本": None, "有效": False, "待复核": False, "说明": ""}
            for item in items
        ]

        prior = seen_fingerprints.get(fingerprint)
        if prior is not None:
            receipt["收件状态"] = DUPLICATE
            receipt["status"] = DUPLICATE
            receipt["确认状态"] = "无需确认"
            receipt["回写状态"] = "无需回写"
            receipt["重复于回执"] = prior.get("回执编号", "")
            receipt["问题"].append(
                f"与回执 {prior.get('回执编号', '')} 文件指纹相同，按重投登记，不追加结果和回写")
            receipt["pending"] = False
            receipt["abnormal"] = True
            receipts_table.append(receipt)
            created.append(receipt)
            batch["重复投递数"] += 1
            continue

        seen_fingerprints[fingerprint] = receipt

        # 补件或更正可能显式引用旧回执。
        target_hint = _text(raw_file, "更正回执", "更正目标", "原回执", "corrects",
                            "corrects_receipt", "corrects_receipt_no")
        receipt["更正目标回执"] = target_hint
        receipt["_raw_file"] = raw_file
        receipt["_target_hint"] = target_hint

        resolved = _resolve_ownership(raw_file)
        if not resolved.get("ok"):
            check = resolved.get("appointment") or {}
            if check:
                receipt["预约ID"] = check.get("id")
                receipt["预约编号"] = str(check.get("预约编号") or check.get("登记编号") or "")
                receipt["健康档案ID"] = check.get("关联健康档案ID")
                receipt["关联老人ID"] = check.get("关联老人ID")
            reason = str(resolved.get("reason", "归属无法确定"))
            if resolved.get("rejected"):
                receipt["收件状态"] = REJECTED
                receipt["status"] = REJECTED
                receipt["abnormal"] = True
                receipt["pending"] = False
                batch["已拒绝数"] += 1
            else:
                receipt["收件状态"] = PENDING_REVIEW
                receipt["status"] = PENDING_REVIEW
                receipt["pending"] = True
                receipt["abnormal"] = True
                batch["待复核数"] += 1
            receipt["问题"].append(reason)
            receipts_table.append(receipt)
            created.append(receipt)
            continue

        check = resolved["appointment"]
        health_file = resolved["health_file"]
        elder = resolved["elder"]
        receipt.update({
            "预约ID": check.get("id"),
            "预约编号": str(check.get("预约编号") or check.get("登记编号") or ""),
            "健康档案ID": health_file.get("id"),
            "档案编号": str(health_file.get("登记编号") or health_file.get("档案编号") or ""),
            "关联老人ID": elder.get("id"),
            "老人姓名": str(elder.get("姓名") or receipt["老人姓名"]),
        })
        receipt["pending"] = True
        receipt["abnormal"] = False
        batch["收件数"] += 1
        receipts_table.append(receipt)
        created.append(receipt)

    # 第二阶段：先落正常报告结果，再落更正，保证同批次里更正总能覆盖原报告。
    base_receipts = [row for row in created if str(row.get("收件状态")) == ACCEPTED
                     and str(row.get("报告类型")) not in CORRECTION_TYPES]
    correction_receipts = [row for row in created if str(row.get("收件状态")) == ACCEPTED
                           and str(row.get("报告类型")) in CORRECTION_TYPES]

    for receipt in base_receipts:
        _apply_base_receipt(receipt, source)

    for receipt in correction_receipts:
        _apply_correction_receipt(receipt, source)

    # 去掉内部临时字段，避免回执里出现调用方送来的原始对象。
    for receipt in created:
        receipt.pop("_raw_file", None)
        receipt.pop("_target_hint", None)
        if receipt.get("收件状态") == ACCEPTED:
            receipt["确认状态"] = CONFIRM_DONE if auto_confirm else CONFIRM_PENDING
            receipt["status"] = receipt["确认状态"]
            receipt["pending"] = (
                not auto_confirm
                or any(item.get("待复核") for item in receipt.get("项目列表", []))
            )
        elif receipt.get("收件状态") == DUPLICATE:
            receipt["确认状态"] = "无需确认"
            receipt["回写状态"] = "无需回写"
            receipt["status"] = DUPLICATE
        elif receipt.get("收件状态") == REJECTED:
            receipt["确认状态"] = "不适用"
            receipt["回写状态"] = "不适用"
            receipt["status"] = REJECTED
    if auto_confirm:
        for receipt in created:
            if receipt.get("收件状态") == ACCEPTED:
                _write_back(receipt, {"操作人": importer}, force=False)

    batch["待复核数"] += _count_review_receipts(created)
    batch["pending"] = batch["待复核数"] > 0 or any(
        row.get("确认状态") == CONFIRM_PENDING for row in created
    )
    batch["abnormal"] = batch["待复核数"] > 0 or batch["已拒绝数"] > 0

    return {
        "ok": True,
        "message": (
            f"本批次收件 {len(created)} 份：收件 {batch['收件数']}，"
            f"待复核 {batch['待复核数']}，已拒绝 {batch['已拒绝数']}，"
            f"重复投递 {batch['重复投递数']}"
        ),
        "batch": _public_batch(batch),
        "batch_id": batch_id,
        "批次编号": batch_no,
        "receipts": [_public_receipt(row) for row in created],
        "回执": [_public_receipt(row) for row in created],
        "accepted": batch["收件数"],
        "pending_review": batch["待复核数"],
        "rejected": batch["已拒绝数"],
        "duplicates": batch["重复投递数"],
    }


def _count_review_receipts(receipts: list[dict[str, Any]]) -> int:
    return sum(
        1 for receipt in receipts
        if receipt.get("收件状态") == ACCEPTED
        and any(item.get("待复核") for item in receipt.get("项目列表", []))
    )


def _next_version(appointment_id: int, project: str) -> int:
    rows = [
        row for row in store.rows(RESULT_TABLE)
        if _as_int(row.get("预约ID")) == appointment_id
        and str(row.get("项目", "")) == project
    ]
    return max((int(row.get("版本", 0)) for row in rows), default=0) + 1


def _valid_results(appointment_id: int, project: str) -> list[dict[str, Any]]:
    return [
        row for row in store.rows(RESULT_TABLE)
        if _as_int(row.get("预约ID")) == appointment_id
        and str(row.get("项目", "")) == project
        and row.get("有效") is True
    ]


def _new_result(receipt: dict[str, Any], item: dict[str, Any],
                *, valid: bool, original: dict[str, Any] | None = None,
                source: str = "") -> dict[str, Any]:
    row = {
        "id": _next_id(RESULT_TABLE),
        "预约ID": receipt.get("预约ID"),
        "预约编号": receipt.get("预约编号", ""),
        "健康档案ID": receipt.get("健康档案ID"),
        "关联老人ID": receipt.get("关联老人ID"),
        "项目": item.get("项目", ""),
        "结果": item.get("结果", ""),
        "单位": item.get("单位", ""),
        "参考范围": item.get("参考范围", ""),
        "版本": _next_version(int(receipt.get("预约ID") or 0), str(item.get("项目", ""))),
        "有效": valid,
        "回执ID": receipt.get("id"),
        "回执编号": receipt.get("回执编号", ""),
        "报告类型": receipt.get("报告类型", ""),
        "来源": source,
        "原始值": original.get("结果") if original else None,
        "原回执ID": original.get("回执ID") if original else None,
        "原回执编号": original.get("回执编号") if original else None,
        "被更正为": None,
        "复核状态": "" if valid else PENDING_REVIEW,
        "创建时间": _now(),
    }
    store.rows(RESULT_TABLE).append(row)
    return row


def _apply_base_receipt(receipt: dict[str, Any], source: str) -> None:
    appointment_id = int(receipt.get("预约ID") or 0)
    for item in receipt.get("项目列表", []):
        project = str(item.get("项目", "")).strip()
        if not project:
            item["待复核"] = True
            item["说明"] = "项目名称为空"
            _append_issue(receipt, "存在项目名称为空的结果，需人工核对")
            continue
        valid_rows = _valid_results(appointment_id, project)
        if not valid_rows:
            row = _new_result(receipt, item, valid=True, source=source)
            item["结果版本"] = row["版本"]
            item["有效"] = True
            continue

        current = valid_rows[0]
        if _same_value(current.get("结果"), item.get("结果")):
            # 同一值重投/重复报告：不生成第二个有效结果，也不追加回写。
            item["结果版本"] = current.get("版本")
            item["有效"] = True
            item["说明"] = "与当前有效结果一致，未追加重复结果"
            continue

        # 非更正报告给出不同结果，无法判断哪个有效，交给健康管理师。
        row = _new_result(receipt, item, valid=False, original=current, source=source)
        item["结果版本"] = row["版本"]
        item["有效"] = False
        item["待复核"] = True
        item["说明"] = (
            f"同一项目已存在有效结果「{current.get('结果')}」，"
            f"本报告为「{item.get('结果')}」，有效版本待核对"
        )
        _append_issue(
            receipt,
            f"项目「{project}」存在不同结果，需健康管理师确认当前有效版本",
        )


def _find_target_receipt(receipt: dict[str, Any],
                         hint: str) -> dict[str, Any] | None:
    if not hint:
        return None
    receipts = store.rows(RECEIPT_TABLE)
    for row in receipts:
        if row is receipt:
            continue
        if hint in {
            str(row.get("回执编号", "")),
            str(row.get("文件名", "")),
            str(row.get("文件指纹", "")),
        }:
            return row
    return None


def _apply_correction_receipt(receipt: dict[str, Any], source: str) -> None:
    appointment_id = int(receipt.get("预约ID") or 0)
    hint = str(receipt.get("更正目标回执") or "")
    target_receipt = _find_target_receipt(receipt, hint)
    if target_receipt is not None:
        receipt["更正目标回执"] = str(target_receipt.get("回执编号", ""))
    elif hint:
        receipt["问题"].append(f"未找到更正目标「{hint}」，按该预约当前有效结果处理")

    for item in receipt.get("项目列表", []):
        project = str(item.get("项目", "")).strip()
        if not project:
            item["待复核"] = True
            item["说明"] = "项目名称为空"
            continue
        valid_rows = _valid_results(appointment_id, project)
        target_result: dict[str, Any] | None = None
        if target_receipt is not None:
            target_result = next(
                (
                    row for row in reversed(store.rows(RESULT_TABLE))
                    if row.get("回执ID") == target_receipt.get("id")
                    and str(row.get("项目", "")) == project
                ),
                None,
            )
        current = valid_rows[0] if valid_rows else target_result
        if current is None:
            # 找不到原结果时仍保留更正内容，但必须由健康管理师核对后才能生效。
            row = _new_result(receipt, item, valid=False, source=source)
            item["结果版本"] = row["版本"]
            item["有效"] = False
            item["待复核"] = True
            item["说明"] = "更正是针对原结果发起的，但未找到原结果，需人工核对"
            _append_issue(receipt, f"项目「{project}」的更正缺少原结果，需人工核对")
            continue

        if _same_value(current.get("结果"), item.get("结果")):
            item["结果版本"] = current.get("版本")
            item["有效"] = bool(current.get("有效"))
            item["说明"] = "更正内容与原值一致，未产生新版本"
            continue

        for old in valid_rows:
            old["有效"] = False
            old["被更正为"] = receipt.get("回执编号", "")
            old["更正时间"] = _now()
        row = _new_result(receipt, item, valid=True, original=current, source=source)
        item["结果版本"] = row["版本"]
        item["有效"] = True
        item["说明"] = f"已更正原值「{current.get('结果')}」"


def _append_issue(receipt: dict[str, Any], issue: str) -> None:
    issues = receipt.setdefault("问题", [])
    if issue not in issues:
        issues.append(issue)
    if receipt.get("收件状态") == ACCEPTED:
        receipt["abnormal"] = True
        receipt["pending"] = True


# ---------------------------------------------------------------------------
# 查询
# ---------------------------------------------------------------------------

def _public_batch(batch: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in batch.items()}


def _public_receipt(receipt: dict[str, Any]) -> dict[str, Any]:
    row = {key: value for key, value in receipt.items() if not key.startswith("_")}
    row["items"] = row.get("项目列表", [])
    return row


def list_receipts(*, batch_id: int | None = None, appointment_id: int | None = None,
                  status: str | None = None, health_file_id: int | None = None,
                  limit: int = 200) -> dict[str, Any]:
    rows = list(store.rows(RECEIPT_TABLE))
    if batch_id is not None:
        rows = [row for row in rows if _as_int(row.get("批次ID")) == batch_id]
    if appointment_id is not None:
        rows = [row for row in rows if _as_int(row.get("预约ID")) == appointment_id]
    if health_file_id is not None:
        rows = [row for row in rows if _as_int(row.get("健康档案ID")) == health_file_id]
    if status:
        rows = [
            row for row in rows
            if status in {
                str(row.get("收件状态", "")),
                str(row.get("确认状态", "")),
                str(row.get("回写状态", "")),
            }
        ]
    rows = sorted(rows, key=lambda row: int(row.get("id", 0)))
    return {
        "ok": True,
        "items": [_public_receipt(row) for row in rows[:limit]],
        "total": len(rows),
    }


def get_receipt(receipt_id: int) -> dict[str, Any] | None:
    receipt = store.find(RECEIPT_TABLE, receipt_id)
    if receipt is None:
        return None
    return _public_receipt(receipt)


def get_batch(batch_id: int) -> dict[str, Any] | None:
    batch = store.find(BATCH_TABLE, batch_id)
    if batch is None:
        return None
    receipts = [
        _public_receipt(row) for row in store.rows(RECEIPT_TABLE)
        if _as_int(row.get("批次ID")) == batch_id
    ]
    return {"ok": True, "batch": _public_batch(batch), "receipts": receipts}


def list_batches() -> dict[str, Any]:
    rows = sorted(store.rows(BATCH_TABLE), key=lambda row: int(row.get("id", 0)), reverse=True)
    return {"ok": True, "items": [_public_batch(row) for row in rows], "total": len(rows)}


# ---------------------------------------------------------------------------
# 核对、确认与待复核
# ---------------------------------------------------------------------------

def pending_reviews(*, appointment_id: int | None = None,
                    health_file_id: int | None = None) -> dict[str, Any]:
    """列出所有需要健康管理师继续核对的内容：归属、版本、缺原结果等。"""
    items: list[dict[str, Any]] = []
    for receipt in store.rows(RECEIPT_TABLE):
        if appointment_id is not None and _as_int(receipt.get("预约ID")) != appointment_id:
            continue
        if health_file_id is not None and _as_int(receipt.get("健康档案ID")) != health_file_id:
            continue
        status = str(receipt.get("收件状态", ""))
        if status == PENDING_REVIEW:
            items.append({
                "id": f"{receipt.get('id')}:ownership",
                "回执ID": receipt.get("id"),
                "回执编号": receipt.get("回执编号"),
                "批次编号": receipt.get("批次编号"),
                "文件名": receipt.get("文件名"),
                "预约ID": receipt.get("预约ID"),
                "预约编号": receipt.get("预约编号"),
                "项目": "",
                "原因": "；".join(receipt.get("问题", [])) or "归属无法确定",
                "类型": "归属核对",
                "状态": PENDING_REVIEW,
            })
        if status != ACCEPTED:
            continue
        for item in receipt.get("项目列表", []):
            if not item.get("待复核"):
                continue
            items.append({
                "id": f"{receipt.get('id')}:{item.get('项目')}",
                "回执ID": receipt.get("id"),
                "回执编号": receipt.get("回执编号"),
                "批次编号": receipt.get("批次编号"),
                "文件名": receipt.get("文件名"),
                "预约ID": receipt.get("预约ID"),
                "预约编号": receipt.get("预约编号"),
                "项目": item.get("项目"),
                "结果": item.get("结果"),
                "原因": item.get("说明") or "有效版本待核对",
                "类型": "结果版本核对",
                "状态": PENDING_REVIEW,
            })
    return {"ok": True, "items": items, "total": len(items)}


def resolve_review(receipt_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    """健康管理师处理待复核：重新核对归属，或指定某项目采用本回执结果。"""
    receipt = store.find(RECEIPT_TABLE, receipt_id)
    if receipt is None:
        return {"ok": False, "message": f"体检导入回执 {receipt_id} 不存在"}

    if receipt.get("收件状态") == PENDING_REVIEW:
        merged = {
            "预约ID": _pick(payload, "预约ID", "appointment_id",
                            default=receipt.get("预约ID")),
            "预约编号": _pick(payload, "预约编号", "appointment_no",
                            default=receipt.get("预约编号")),
            "档案编号": _pick(payload, "档案编号", "archive_no",
                            default=receipt.get("档案编号")),
            "老人姓名": _pick(payload, "老人姓名", "姓名", "elder_name",
                            default=receipt.get("老人姓名")),
        }
        resolved = _resolve_ownership(merged)
        if not resolved.get("ok"):
            return {"ok": False, "message": f"归属仍无法确定：{resolved.get('reason')}"}
        check = resolved["appointment"]
        health_file = resolved["health_file"]
        elder = resolved["elder"]
        receipt.update({
            "预约ID": check.get("id"),
            "预约编号": str(check.get("预约编号") or check.get("登记编号") or ""),
            "健康档案ID": health_file.get("id"),
            "档案编号": str(health_file.get("登记编号") or ""),
            "关联老人ID": elder.get("id"),
            "老人姓名": str(elder.get("姓名") or ""),
            "收件状态": ACCEPTED,
            "status": ACCEPTED,
            "问题": [],
            "abnormal": False,
            "pending": True,
        })
        _apply_base_receipt(receipt, "人工核对")
        return {"ok": True, "message": f"回执 {receipt.get('回执编号')} 已完成归属核对并收件",
                "receipt": _public_receipt(receipt)}

    appointment_id = int(receipt.get("预约ID") or 0)
    project = _text(payload, "项目", "project")
    decision = _text(payload, "决定", "decision", default="采用")
    matched = [
        item for item in receipt.get("项目列表", [])
        if item.get("待复核") and (not project or item.get("项目") == project)
    ]
    if not matched:
        # 也允许直接对同一预约下的当前有效结果做人工改判。
        valid_rows = [
            row for row in store.rows(RESULT_TABLE)
            if _as_int(row.get("预约ID")) == appointment_id
            and row.get("有效") is True
            and (not project or str(row.get("项目", "")) == project)
        ]
        if not valid_rows:
            return {"ok": False, "message": "该回执没有匹配的待复核项目"}
        if decision not in {"驳回", "不采用", "reject"}:
            for row in valid_rows:
                row["复核状态"] = "健康管理师复核确认"
                row["复核人"] = _text(payload, "操作人", "核对人", default="健康管理师")
            return {
                "ok": True,
                "message": "当前有效结果已复核确认",
                "receipt": _public_receipt(receipt),
            }
        for row in valid_rows:
            row["有效"] = False
            row["复核状态"] = "健康管理师驳回"
        return {
            "ok": True,
            "message": "已驳回当前有效结果，请提交机构更正报告补正",
            "receipt": _public_receipt(receipt),
        }
    if decision in {"驳回", "不采用", "reject"}:
        for item in matched:
            item["待复核"] = False
            item["有效"] = False
            item["说明"] = "健康管理师驳回，不采用该结果"
        return {"ok": True, "message": "已驳回待复核结果", "receipt": _public_receipt(receipt)}

    for item in matched:
        project_name = str(item.get("项目", ""))
        # 采用本回执的值：作废其它有效版本，并让本结果成为当前有效版本。
        for current in _valid_results(appointment_id, project_name):
            if current.get("回执ID") != receipt.get("id"):
                current["有效"] = False
                current["被更正为"] = receipt.get("回执编号", "")
        row = next(
            (
                result for result in store.rows(RESULT_TABLE)
                if result.get("回执ID") == receipt.get("id")
                and str(result.get("项目", "")) == project_name
            ),
            None,
        )
        if row is None:
            row = _new_result(receipt, item, valid=True, source="人工核对")
        else:
            row["有效"] = True
            row["复核状态"] = ""
        item["待复核"] = False
        item["有效"] = True
        item["结果版本"] = row.get("版本")
        item["说明"] = "健康管理师已核对并采用本结果"
    receipt["问题"] = [issue for issue in receipt.get("问题", []) if "有效版本" not in issue]
    receipt["abnormal"] = False
    receipt["pending"] = receipt.get("确认状态") == CONFIRM_PENDING
    return {"ok": True, "message": "待复核结果已确认", "receipt": _public_receipt(receipt)}


# ---------------------------------------------------------------------------
# 确认
# ---------------------------------------------------------------------------

def confirm_receipt(receipt_id: int, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = payload or {}
    receipt = store.find(RECEIPT_TABLE, receipt_id)
    if receipt is None:
        return {"ok": False, "message": f"体检导入回执 {receipt_id} 不存在"}
    status = str(receipt.get("收件状态", ""))
    if status != ACCEPTED:
        labels = {PENDING_REVIEW: "待复核", REJECTED: "已拒绝", DUPLICATE: "重复投递"}
        return {"ok": False,
                "message": f"回执 {receipt.get('回执编号')} 当前为{labels.get(status, status)}，不能确认"}
    if receipt.get("确认状态") == CONFIRM_DONE:
        return {"ok": True, "message": "回执已确认，无需重复确认",
                "receipt": _public_receipt(receipt), "already_confirmed": True}

    operator = _text(payload, "操作人", "核对人", "operator", default="健康管理师")
    unresolved = [item for item in receipt.get("项目列表", []) if item.get("待复核")]
    if unresolved:
        # 明确部分确认：清楚的项目照常确认，模糊项目继续留在待复核。
        receipt["确认状态"] = CONFIRM_PARTIAL
    else:
        receipt["确认状态"] = CONFIRM_DONE
    receipt["确认人"] = operator
    receipt["确认时间"] = _now()
    receipt["status"] = receipt["确认状态"]
    receipt["pending"] = bool(unresolved)
    return {
        "ok": True,
        "message": (
            f"回执 {receipt.get('回执编号')} 已确认，"
            f"{len(unresolved)} 个项目仍需核对" if unresolved
            else f"回执 {receipt.get('回执编号')} 已确认"
        ),
        "receipt": _public_receipt(receipt),
        "pending_review": len(unresolved),
    }


def confirm_batch(batch_id: int, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """同一预约的首份报告和更正可以一起办首份确认。"""
    batch = store.find(BATCH_TABLE, batch_id)
    if batch is None:
        return {"ok": False, "message": f"导入批次 {batch_id} 不存在"}
    results = []
    for receipt in list(store.rows(RECEIPT_TABLE)):
        if _as_int(receipt.get("批次ID")) != batch_id:
            continue
        if receipt.get("收件状态") != ACCEPTED:
            continue
        results.append(confirm_receipt(int(receipt.get("id")), payload))
    ok = all(item.get("ok") for item in results) if results else False
    return {
        "ok": ok,
        "message": f"批次 {batch.get('批次编号')} 共确认 {sum(1 for item in results if item.get('ok'))} 张回执",
        "results": results,
        "receipts": [_public_receipt(row) for row in store.rows(RECEIPT_TABLE)
                     if _as_int(row.get("批次ID")) == batch_id],
    }


# ---------------------------------------------------------------------------
# 回写
# ---------------------------------------------------------------------------

def _receipt_current_items(receipt: dict[str, Any]) -> list[dict[str, Any]]:
    """只取本回执产生、且当前仍然有效的结果。"""
    result_rows = [
        row for row in store.rows(RESULT_TABLE)
        if row.get("回执ID") == receipt.get("id")
    ]
    current: list[dict[str, Any]] = []
    for item in receipt.get("项目列表", []):
        project = str(item.get("项目", ""))
        row = next((r for r in result_rows if str(r.get("项目", "")) == project), None)
        if row is not None and row.get("有效") is True:
            current.append({**item, "结果": row.get("结果"), "版本": row.get("版本")})
    return current


def _write_back(receipt: dict[str, Any], payload: dict[str, Any],
                *, force: bool = True) -> dict[str, Any]:
    receipt_id = int(receipt.get("id") or 0)
    if receipt.get("收件状态") != ACCEPTED:
        return {"ok": False, "message": "只有已收件的回执才能回写"}
    if receipt.get("确认状态") not in {CONFIRM_DONE, CONFIRM_PARTIAL}:
        return {"ok": False, "message": "请先由健康管理师核对并确认回执后再回写"}

    previous = next(
        (
            row for row in reversed(store.rows(WRITEBACK_TABLE))
            if _as_int(row.get("回执ID")) == receipt_id and row.get("状态") == WRITE_DONE
        ),
        None,
    )
    if previous is not None:
        receipt["回写状态"] = WRITE_DONE
        receipt["回写结果"] = _public_writeback(previous)
        return {
            "ok": True,
            "message": f"回执 {receipt.get('回执编号')} 已完成回写，本次未重复追加",
            "already_written": True,
            "writeback": _public_writeback(previous),
            "receipt": _public_receipt(receipt),
        }

    items = _receipt_current_items(receipt)
    if not items:
        return {
            "ok": False,
            "message": "本回执没有当前有效结果（可能已被更正或仍在待复核），未回写健康档案",
            "pending_review": len([item for item in receipt.get("项目列表", []) if item.get("待复核")]),
        }

    if bool(payload.get("simulate_interrupt")) or bool(payload.get("模拟中断")):
        row = {
            "id": _next_id(WRITEBACK_TABLE),
            "回执ID": receipt_id,
            "回执编号": receipt.get("回执编号"),
            "健康档案ID": receipt.get("健康档案ID"),
            "状态": WRITE_INTERRUPTED,
            "项目": items,
            "原值": {item["项目"]: item.get("结果") for item in items},
            "写回内容": "",
            "操作人": _text(payload, "操作人", "operator", default="健康管理师"),
            "时间": _now(),
            "备注": "回写请求中断，健康档案未变更；请先查收回执结果再补件",
        }
        store.rows(WRITEBACK_TABLE).append(row)
        receipt["回写状态"] = WRITE_INTERRUPTED
        receipt["回写结果"] = _public_writeback(row)
        return {
            "ok": False,
            "message": "回写请求中断，健康档案未变更；请先查询回执的收件结果，再提交补件",
            "interrupted": True,
            "writeback": _public_writeback(row),
            "receipt": _public_receipt(receipt),
        }

    health_file = store.find("health_file", int(receipt.get("健康档案ID") or 0))
    if health_file is None:
        row = {
            "id": _next_id(WRITEBACK_TABLE),
            "回执ID": receipt_id,
            "回执编号": receipt.get("回执编号"),
            "健康档案ID": receipt.get("健康档案ID"),
            "状态": WRITE_INTERRUPTED,
            "项目": items,
            "原值": {},
            "写回内容": "",
            "操作人": _text(payload, "操作人", "operator", default="健康管理师"),
            "时间": _now(),
            "备注": "关联健康档案不存在，回写中断",
        }
        store.rows(WRITEBACK_TABLE).append(row)
        receipt["回写状态"] = WRITE_INTERRUPTED
        receipt["回写结果"] = _public_writeback(row)
        return {"ok": False, "message": "关联健康档案不存在，回写中断",
                "interrupted": True, "writeback": _public_writeback(row)}

    summary = "；".join(
        f"{item['项目']}={item.get('结果')}" for item in items
    )
    old_note = str(health_file.get("备注说明", ""))
    stamp = (
        f"体检导入（回执 {receipt.get('回执编号')}，预约 {receipt.get('预约编号')}，"
        f"报告 {receipt.get('报告类型')}）：{summary}"
    )
    if stamp not in old_note:
        health_file["备注说明"] = f"{old_note} | {stamp}" if old_note else stamp

    linked = health_file.get("关联体检导入回执")
    if not isinstance(linked, list):
        linked = []
    if receipt.get("回执编号") not in linked:
        linked.append(receipt.get("回执编号"))
    health_file["关联体检导入回执"] = linked
    health_file.setdefault("体检导入回写", []).append({
        "回执编号": receipt.get("回执编号"),
        "预约编号": receipt.get("预约编号"),
        "项目": {item["项目"]: item.get("结果") for item in items},
        "时间": _now(),
    })
    for item in items:
        if "血压" in str(item.get("项目", "")):
            old_bp = str(health_file.get("血压记录", ""))
            health_file["血压记录"] = f"{old_bp} | 体检导入{item.get('结果')}".strip(" |")

    row = {
        "id": _next_id(WRITEBACK_TABLE),
        "回执ID": receipt_id,
        "回执编号": receipt.get("回执编号"),
        "健康档案ID": health_file.get("id"),
        "状态": WRITE_DONE,
        "项目": items,
        "原值": {item["项目"]: item.get("原始值") for item in items},
        "写回内容": summary,
        "操作人": _text(payload, "操作人", "operator", default="健康管理师"),
        "时间": _now(),
        "备注": "",
    }
    store.rows(WRITEBACK_TABLE).append(row)
    receipt["回写状态"] = WRITE_DONE
    receipt["回写结果"] = _public_writeback(row)
    receipt["pending"] = receipt.get("确认状态") == CONFIRM_PARTIAL
    receipt["abnormal"] = receipt["pending"]

    return {
        "ok": True,
        "message": f"回执 {receipt.get('回执编号')} 已回写健康档案",
        "already_written": False,
        "health_file_id": health_file.get("id"),
        "written_items": items,
        "writeback": _public_writeback(row),
        "receipt": _public_receipt(receipt),
        "pending_review": len([item for item in receipt.get("项目列表", []) if item.get("待复核")]),
    }


def _public_writeback(row: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in row.items() if not key.startswith("_")}


def write_back(receipt_id: int, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = payload or {}
    receipt = store.find(RECEIPT_TABLE, receipt_id)
    if receipt is None:
        return {"ok": False, "message": f"体检导入回执 {receipt_id} 不存在"}
    return _write_back(receipt, payload)


def write_back_status(receipt_id: int) -> dict[str, Any] | None:
    receipt = store.find(RECEIPT_TABLE, receipt_id)
    if receipt is None:
        return None
    rows = [
        row for row in store.rows(WRITEBACK_TABLE)
        if _as_int(row.get("回执ID")) == receipt_id
    ]
    latest = rows[-1] if rows else None
    appointment_id = _as_int(receipt.get("预约ID"))
    current = []
    if appointment_id is not None:
        current = [
            {key: value for key, value in row.items()}
            for row in store.rows(RESULT_TABLE)
            if _as_int(row.get("预约ID")) == appointment_id and row.get("有效") is True
        ]
    return {
        "ok": True,
        "receipt_id": receipt_id,
        "回执编号": receipt.get("回执编号"),
        "收件状态": receipt.get("收件状态"),
        "确认状态": receipt.get("确认状态"),
        "回写状态": receipt.get("回写状态"),
        "writeback": _public_writeback(latest) if latest else None,
        "current_results": current,
        "pending_review": [
            item for item in pending_reviews(appointment_id=appointment_id)["items"]
        ],
    }


# ---------------------------------------------------------------------------
# 追溯与补件
# ---------------------------------------------------------------------------

def trace_receipt(receipt_id: int) -> dict[str, Any] | None:
    receipt = store.find(RECEIPT_TABLE, receipt_id)
    if receipt is None:
        return None
    appointment_id = _as_int(receipt.get("预约ID"))
    results = [
        row for row in store.rows(RESULT_TABLE)
        if row.get("回执ID") == receipt_id
    ]
    original_values = [
        {
            "项目": row.get("项目"),
            "原值": row.get("原始值") if row.get("原始值") is not None else row.get("结果"),
            "结果": row.get("结果"),
            "版本": row.get("版本"),
            "有效": row.get("有效"),
        }
        for row in results
    ]
    # 后续更正：既包括直接引用本回执的，也包括同项目更新版本的。
    corrections: list[dict[str, Any]] = []
    receipt_no = str(receipt.get("回执编号", ""))
    for row in store.rows(RECEIPT_TABLE):
        if row.get("id") == receipt_id:
            continue
        if str(row.get("更正目标回执", "")) == receipt_no:
            corrections.append(_public_receipt(row))
    projects = {str(row.get("项目", "")) for row in results}
    for row in store.rows(RESULT_TABLE):
        if _as_int(row.get("预约ID")) != appointment_id:
            continue
        if str(row.get("项目", "")) not in projects:
            continue
        if row.get("回执ID") == receipt_id:
            continue
        corrections.append({
            "来源": "结果版本",
            "回执ID": row.get("回执ID"),
            "回执编号": row.get("回执编号"),
            "项目": row.get("项目"),
            "结果": row.get("结果"),
            "版本": row.get("版本"),
            "有效": row.get("有效"),
            "原值": row.get("原始值"),
        })
    current_effective = [
        {key: value for key, value in row.items()}
        for row in store.rows(RESULT_TABLE)
        if _as_int(row.get("预约ID")) == appointment_id and row.get("有效") is True
    ]
    writebacks = [
        _public_writeback(row) for row in store.rows(WRITEBACK_TABLE)
        if _as_int(row.get("回执ID")) == receipt_id
    ]
    return {
        "ok": True,
        "receipt": _public_receipt(receipt),
        "original_values": original_values,
        "原始值": original_values,
        "corrections": corrections,
        "后续更正": corrections,
        "current_effective": current_effective,
        "当前有效结果": current_effective,
        "writebacks": writebacks,
        "回写记录": writebacks,
        "pending_review": pending_reviews(appointment_id=appointment_id)["items"],
    }


def reconcile(receipt_id: int) -> dict[str, Any] | None:
    """回写中断后的核对视图：原回执、待复核资料、当前有效回写。"""
    receipt = store.find(RECEIPT_TABLE, receipt_id)
    if receipt is None:
        return None
    status = write_back_status(receipt_id)
    if status is None:
        return None
    trace = trace_receipt(receipt_id)
    appointment_id = _as_int(receipt.get("预约ID"))
    latest_done = None
    if appointment_id is not None:
        done = [
            row for row in store.rows(WRITEBACK_TABLE)
            if row.get("状态") == WRITE_DONE
            and any(
                _as_int(result.get("预约ID")) == appointment_id
                and result.get("回执ID") == row.get("回执ID")
                for result in store.rows(RESULT_TABLE)
            )
        ]
        latest_done = _public_writeback(done[-1]) if done else None
    return {
        "ok": True,
        "receipt_id": receipt_id,
        "回执编号": receipt.get("回执编号"),
        "旧回执": trace["receipt"],
        "原回执收件结果": {
            "收件状态": receipt.get("收件状态"),
            "确认状态": receipt.get("确认状态"),
            "回写状态": receipt.get("回写状态"),
            "writeback": status.get("writeback"),
        },
        "原始值": trace["original_values"],
        "待复核资料": trace["pending_review"],
        "当前有效结果": trace["current_effective"],
        "当前有效回写": latest_done,
        "can_supplement": receipt.get("回写状态") in {WRITE_INTERRUPTED, WRITE_NONE},
        "提示": (
            "旧回写已中断，请核对原回执、待复核资料和当前有效回写后再提交补件"
            if receipt.get("回写状态") == WRITE_INTERRUPTED
            else "旧回执尚未回写，可核对后提交补件"
        ),
    }


def supplement(receipt_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    """旧回写中断后的补件：生成新回执，并让补件结果成为当前有效版本。"""
    old = store.find(RECEIPT_TABLE, receipt_id)
    if old is None:
        return {"ok": False, "message": f"体检导入回执 {receipt_id} 不存在"}
    checked = bool(_pick(payload, "已核对原回执", "checked_original", default=False))
    if old.get("回写状态") == WRITE_DONE and not checked:
        return {
            "ok": False,
            "message": "旧回执已完成回写，不能按中断补件处理；如内容有误请提交机构更正报告",
            "writeback_status": old.get("回写状态"),
        }
    if old.get("回写状态") not in {WRITE_INTERRUPTED, WRITE_NONE}:
        return {"ok": False, "message": "旧回执当前不能补件"}

    files = _pick(payload, "files", "reports", "报告列表", "文件列表", "items")
    if files is None:
        files = [{**payload, "文件名": _text(
            payload, "文件名", "报告文件", default=f"补件-{old.get('回执编号', '')}.pdf")}]
    if isinstance(files, dict):
        files = [files]
    for file in files:
        if not isinstance(file, dict):
            continue
        file.setdefault("预约ID", old.get("预约ID"))
        file.setdefault("档案编号", old.get("档案编号"))
        file.setdefault("老人姓名", old.get("老人姓名"))
        file.setdefault("报告类型", "机构更正报告")
        file.setdefault("更正回执", old.get("回执编号"))
        file["补件"] = True
    result = import_reports({
        "files": files,
        "导入人": _text(payload, "操作人", "导入人", default="健康管理师"),
        "来源": "回写中断补件",
    })
    if not result.get("ok"):
        return result
    new_receipts = [
        row for row in result.get("receipts", [])
        if row.get("收件状态") == ACCEPTED and row.get("报告类型") in CORRECTION_TYPES
    ]
    for row in new_receipts:
        stored = store.find(RECEIPT_TABLE, int(row["id"]))
        if stored is not None:
            stored["补件于回执"] = old.get("回执编号")
            stored["更正目标回执"] = old.get("回执编号")
            row.update({
                "补件于回执": old.get("回执编号"),
                "更正目标回执": old.get("回执编号"),
            })
    return {
        **result,
        "message": (
            f"已登记补件 {len(new_receipts)} 份；原回执 {old.get('回执编号')} 的"
            f"收件结果、待复核资料和当前有效回写已一并核对"
        ),
        "原回执": _public_receipt(old),
        "补件回执": new_receipts,
        "待复核资料": pending_reviews(
            appointment_id=_as_int(old.get("预约ID")))["items"],
        "当前有效结果": [
            row for row in store.rows(RESULT_TABLE)
            if _as_int(row.get("预约ID")) == _as_int(old.get("预约ID"))
            and row.get("有效") is True
        ],
    }
