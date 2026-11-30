import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'
import type {
  ImportBatch,
  ImportReceipt,
  ImportResult,
  PendingReview,
} from '@/domain/health_check_import'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}?${query}`)
  if (!response.ok) throw new Error('业务数据读取失败')
  return await response.json()
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action }),
  })
  return await response.json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}

// ---------------------------------------------------------------------------
// 院外体检报告收件
// ---------------------------------------------------------------------------

export async function importReports(payload: Record<string, unknown>): Promise<ImportResult> {
  const response = await request('/api/health-check-import/import', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  if (!response.ok) throw new Error('院外报告导入失败')
  return await response.json()
}

export async function listReceipts(params: Record<string, string> = {}): Promise<{
  ok: boolean
  items: ImportReceipt[]
  total: number
}> {
  const query = new URLSearchParams(params).toString()
  const response = await request(`/api/health-check-import/receipts?${query}`)
  if (!response.ok) throw new Error('回执读取失败')
  return await response.json()
}

export async function listImportBatches(): Promise<{
  ok: boolean
  items: ImportBatch[]
  total: number
}> {
  const response = await request('/api/health-check-import/batches')
  if (!response.ok) throw new Error('导入批次读取失败')
  return await response.json()
}

export async function listPendingReviews(): Promise<{
  ok: boolean
  items: PendingReview[]
  total: number
}> {
  const response = await request('/api/health-check-import/pending-reviews')
  if (!response.ok) throw new Error('待复核清单读取失败')
  return await response.json()
}

export async function confirmReceipt(id: number): Promise<ActionResult & {
  receipt?: ImportReceipt
  pending_review?: number
}> {
  const response = await request(`/api/health-check-import/receipts/${id}/confirm`, {
    method: 'POST',
    body: JSON.stringify({ 操作人: '健康管理师-王' }),
  })
  return await response.json()
}

export async function confirmImportBatch(id: number): Promise<ActionResult & {
  results?: unknown[]
}> {
  const response = await request(`/api/health-check-import/batches/${id}/confirm`, {
    method: 'POST',
    body: JSON.stringify({ 操作人: '健康管理师-王' }),
  })
  return await response.json()
}

export async function writeBackReceipt(id: number): Promise<ActionResult & {
  already_written?: boolean
}> {
  const response = await request(`/api/health-check-import/receipts/${id}/writeback`, {
    method: 'POST',
    body: JSON.stringify({ 操作人: '健康管理师-王' }),
  })
  return await response.json()
}

export async function resolveReceiptReview(
  id: number,
  values: Record<string, unknown>,
): Promise<ActionResult & { receipt?: ImportReceipt }> {
  const response = await request(`/api/health-check-import/receipts/${id}/review`, {
    method: 'POST',
    body: JSON.stringify(values),
  })
  return await response.json()
}

export async function traceReceipt(id: number): Promise<Record<string, unknown> & {
  original_values?: Record<string, unknown>[]
  corrections?: Record<string, unknown>[]
  current_effective?: Record<string, unknown>[]
  writebacks?: Record<string, unknown>[]
}> {
  const response = await request(`/api/health-check-import/receipts/${id}/trace`)
  if (!response.ok) throw new Error('回执追溯失败')
  return await response.json()
}

export async function reconcileReceipt(id: number): Promise<Record<string, unknown>> {
  const response = await request(`/api/health-check-import/receipts/${id}/reconcile`)
  if (!response.ok) throw new Error('回写核对失败')
  return await response.json()
}

export async function supplementReceipt(
  id: number,
  payload: Record<string, unknown>,
): Promise<ImportResult & { 补件回执?: ImportReceipt[] }> {
  const response = await request(`/api/health-check-import/receipts/${id}/supplement`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  if (!response.ok) throw new Error('补件提交失败')
  return await response.json()
}
