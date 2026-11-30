"""定期体检院外报告收件接口：导入、核对、确认、回写和追溯。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, HTTPException, Query

from app.services import health_check_import as service

router = APIRouter(prefix="/api/health-check-import", tags=["院外报告收件"])


def _require_receipt(receipt_id: int) -> dict[str, Any]:
    receipt = service.get_receipt(receipt_id)
    if receipt is None:
        raise HTTPException(status_code=404, detail=f"体检导入回执 {receipt_id} 不存在")
    return receipt


@router.post("/import")
def import_reports(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """批量导入院外体检报告，为每份文件生成一张体检导入回执。"""
    return service.import_reports(payload)


@router.get("/batches")
def list_batches() -> dict[str, Any]:
    """导入批次列表。"""
    return service.list_batches()


@router.get("/batches/{batch_id}")
def get_batch(batch_id: int) -> dict[str, Any]:
    """批次明细：包含该批次全部回执。"""
    batch = service.get_batch(batch_id)
    if batch is None:
        raise HTTPException(status_code=404, detail=f"导入批次 {batch_id} 不存在")
    return batch


@router.get("/receipts")
def list_receipts(
    batch_id: int | None = Query(default=None),
    appointment_id: int | None = Query(default=None),
    health_file_id: int | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
) -> dict[str, Any]:
    """回执列表，可按批次、预约、健康档案或状态筛选。"""
    return service.list_receipts(
        batch_id=batch_id,
        appointment_id=appointment_id,
        health_file_id=health_file_id,
        status=status,
        limit=limit,
    )


@router.get("/receipts/{receipt_id}")
def get_receipt(receipt_id: int) -> dict[str, Any]:
    """单张回执的收件、确认、回写状态和项目结果。"""
    return _require_receipt(receipt_id)


@router.get("/receipts/{receipt_id}/trace")
def trace_receipt(receipt_id: int) -> dict[str, Any]:
    """追溯已完成回写的旧报告：原值、后续更正和当前有效结果。"""
    trace = service.trace_receipt(receipt_id)
    if trace is None:
        raise HTTPException(status_code=404, detail=f"体检导入回执 {receipt_id} 不存在")
    return trace


@router.get("/receipts/{receipt_id}/writeback")
def writeback_status(receipt_id: int) -> dict[str, Any]:
    """查询回写结果，用于旧回写中断后先确认收件结果。"""
    status = service.write_back_status(receipt_id)
    if status is None:
        raise HTTPException(status_code=404, detail=f"体检导入回执 {receipt_id} 不存在")
    return status


@router.get("/receipts/{receipt_id}/reconcile")
def reconcile(receipt_id: int) -> dict[str, Any]:
    """补件前核对：原回执、待复核资料、当前有效回写。"""
    result = service.reconcile(receipt_id)
    if result is None:
        raise HTTPException(status_code=404, detail=f"体检导入回执 {receipt_id} 不存在")
    return result


@router.post("/receipts/{receipt_id}/review")
def resolve_review(receipt_id: int,
                   payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """健康管理师处理待复核：补充归属信息，或指定采用某个待定结果。"""
    _require_receipt(receipt_id)
    return service.resolve_review(receipt_id, payload)


@router.post("/receipts/{receipt_id}/confirm")
def confirm_receipt(receipt_id: int,
                    payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """核对回执并确认，确认后的内容才按回执回写健康档案。"""
    _require_receipt(receipt_id)
    return service.confirm_receipt(receipt_id, payload)


@router.post("/batches/{batch_id}/confirm")
def confirm_batch(batch_id: int,
                  payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """同一预约的首份报告和更正一并完成确认。"""
    batch = service.get_batch(batch_id)
    if batch is None:
        raise HTTPException(status_code=404, detail=f"导入批次 {batch_id} 不存在")
    return service.confirm_batch(batch_id, payload)


@router.post("/receipts/{receipt_id}/writeback")
def write_back(receipt_id: int,
               payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """按已确认回执中当前有效的内容回写健康档案（幂等，重投不重复回写）。"""
    _require_receipt(receipt_id)
    return service.write_back(receipt_id, payload)


@router.post("/receipts/{receipt_id}/supplement")
def supplement(receipt_id: int,
               payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """旧回写中断后的补件：先核对原回执、待复核资料和当前有效回写，再登记补件。"""
    _require_receipt(receipt_id)
    return service.supplement(receipt_id, payload)


@router.get("/pending-reviews")
def pending_reviews(
    appointment_id: int | None = Query(default=None),
    health_file_id: int | None = Query(default=None),
) -> dict[str, Any]:
    """所有需要健康管理师继续核对的项目：归属不清、有效版本不明等。"""
    return service.pending_reviews(
        appointment_id=appointment_id, health_file_id=health_file_id)
