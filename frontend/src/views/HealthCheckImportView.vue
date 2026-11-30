<template>
  <section class="page" data-module="health_check_import">
    <header class="page-head">
      <div>
        <h2>院外报告收件</h2>
        <p class="page-desc">
          健康管理师批量导入院外体检报告，按档案编号和预约身份核对归属；确认后的内容才按体检导入回执回写健康档案。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" data-testid="load-sample" type="button" @click="loadSample">
          填入示例报告
        </button>
        <button class="btn" data-testid="confirm-batch" type="button" :disabled="lastBatchId === null" @click="confirmBatch">
          本批次一并确认
        </button>
        <button class="btn primary" data-testid="import-reports" type="button" :disabled="importing" @click="submitImport">
          {{ importing ? '导入中…' : '导入报告' }}
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p v-if="batchMessage" class="notice" data-testid="batch-message">{{ batchMessage }}</p>
    <p v-if="errorMessage" class="error-text" data-testid="import-error">{{ errorMessage }}</p>

    <section class="panel">
      <h3 class="panel-title">待导入文件（每份文件一张回执）</h3>
      <label class="filter-item wide">
        <span>报告 JSON（数组或 {"{"}"files"： [...]{"}"}）</span>
        <textarea v-model="rawInput" class="textarea" data-testid="import-input" rows="8" />
      </label>
      <div class="inline-fields">
        <label class="filter-item">
          <span>导入人</span>
          <input v-model="importer" data-testid="import-importer" />
        </label>
        <label class="filter-item check">
          <input v-model="autoConfirm" data-testid="import-auto-confirm" type="checkbox" />
          <span>收件后直接确认并回写（仅用于归属和版本都明确的报告）</span>
        </label>
      </div>
    </section>

    <section class="panel">
      <h3 class="panel-title">体检导入回执</h3>
      <table class="data-table">
        <thead>
          <tr>
            <th>回执编号</th>
            <th>文件名</th>
            <th>报告类型</th>
            <th>预约</th>
            <th>档案</th>
            <th>收件状态</th>
            <th>确认状态</th>
            <th>回写状态</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <template v-for="receipt in receipts" :key="receipt.id">
            <tr :data-testid="`receipt-${receipt.id}`" :data-status="receipt.收件状态">
              <td>{{ receipt.回执编号 }}</td>
              <td>
                {{ receipt.文件名 }}
                <div v-if="receipt.重复于回执" class="hint">重投于 {{ receipt.重复于回执 }}</div>
                <div v-if="receipt.更正目标回执" class="hint">更正 {{ receipt.更正目标回执 }}</div>
              </td>
              <td>{{ receipt.报告类型 }}</td>
              <td>{{ receipt.预约编号 || '—' }}</td>
              <td>{{ receipt.档案编号 || '—' }}</td>
              <td>{{ receipt.收件状态 }}</td>
              <td>{{ receipt.确认状态 }}</td>
              <td>{{ receipt.回写状态 }}</td>
              <td class="row-actions">
                <button
                  v-if="receipt.收件状态 === '已收件' && receipt.确认状态 === '待确认'"
                  class="link"
                  :data-testid="`confirm-${receipt.id}`"
                  type="button"
                  @click="confirmOne(receipt)"
                >
                  确认回执
                </button>
                <button
                  v-if="receipt.收件状态 === '已收件' && ['已确认', '部分确认'].includes(receipt.确认状态)"
                  class="link"
                  :data-testid="`writeback-${receipt.id}`"
                  type="button"
                  @click="writeBackOne(receipt)"
                >
                  回写档案
                </button>
                <button
                  class="link"
                  :data-testid="`trace-${receipt.id}`"
                  type="button"
                  @click="showTrace(receipt)"
                >
                  追溯
                </button>
                <button
                  v-if="receipt.收件状态 === '待复核'"
                  class="link"
                  :data-testid="`review-${receipt.id}`"
                  type="button"
                  @click="focusReceipt(receipt)"
                >
                  去核对
                </button>
                <button
                  v-if="receipt.回写状态 === '回写中断'"
                  class="link"
                  :data-testid="`reconcile-${receipt.id}`"
                  type="button"
                  @click="showReconcile(receipt)"
                >
                  先查回写
                </button>
              </td>
            </tr>
            <tr v-if="receipt.问题.length" :data-testid="`receipt-issue-${receipt.id}`">
              <td colspan="9" class="issue-cell">
                <ul class="issue-list">
                  <li v-for="issue in receipt.问题" :key="issue">{{ issue }}</li>
                </ul>
              </td>
            </tr>
            <tr v-if="expandedId === receipt.id" :data-testid="`receipt-items-${receipt.id}`">
              <td colspan="9" class="items-cell">
                <table class="data-table inner">
                  <thead>
                    <tr><th>项目</th><th>结果</th><th>版本</th><th>有效</th><th>待复核</th><th>说明</th></tr>
                  </thead>
                  <tbody>
                    <tr v-for="item in receipt.项目列表" :key="item.项目">
                      <td>{{ item.项目 }}</td>
                      <td>{{ item.结果 }}</td>
                      <td>{{ item.结果版本 ?? '—' }}</td>
                      <td>{{ item.有效 ? '是' : '否' }}</td>
                      <td>{{ item.待复核 ? '是' : '否' }}</td>
                      <td>{{ item.说明 || '—' }}</td>
                    </tr>
                  </tbody>
                </table>
              </td>
            </tr>
          </template>
          <tr v-if="!receipts.length">
            <td colspan="9" class="empty-state">暂无回执，先导入院外报告</td>
          </tr>
        </tbody>
      </table>
    </section>

    <section class="panel">
      <h3 class="panel-title">待健康管理师核对</h3>
      <table class="data-table">
        <thead>
          <tr><th>回执编号</th><th>文件名</th><th>预约</th><th>项目</th><th>原因</th><th>操作</th></tr>
        </thead>
        <tbody>
          <tr v-for="item in pendingReviews" :key="item.id" :data-testid="`pending-${item.id}`">
            <td>{{ item.回执编号 }}</td>
            <td>{{ item.文件名 }}</td>
            <td>{{ item.预约编号 || '—' }}</td>
            <td>{{ item.项目 || '—' }}</td>
            <td>{{ item.原因 }}</td>
            <td>
              <button class="link" type="button" @click="openResolve(item)">指定归属/版本</button>
            </td>
          </tr>
          <tr v-if="!pendingReviews.length">
            <td colspan="6" class="empty-state">没有待复核内容</td>
          </tr>
        </tbody>
      </table>
    </section>

    <section v-if="resolveTarget" class="panel" data-testid="resolve-panel">
      <h3 class="panel-title">核对回执 {{ resolveTarget.回执编号 }}</h3>
      <div class="inline-fields">
        <label class="filter-item">
          <span>档案编号</span>
          <input v-model="resolveForm.档案编号" :placeholder="resolveTarget.档案编号 || 'HEAL-0011'" />
        </label>
        <label class="filter-item">
          <span>预约编号</span>
          <input v-model="resolveForm.预约编号" :placeholder="resolveTarget.预约编号 || 'APPT-2025-0008'" />
        </label>
        <label v-if="resolveTarget.项目" class="filter-item">
          <span>核对项目</span>
          <input v-model="resolveForm.项目" />
        </label>
        <button class="btn primary" type="button" @click="submitResolve">保存核对结果</button>
      </div>
    </section>

    <section v-if="traceData" class="panel" data-testid="trace-panel">
      <h3 class="panel-title">回执追溯</h3>
      <p class="hint">原值：{{ JSON.stringify(traceData.original_values) }}</p>
      <p class="hint">后续更正：{{ JSON.stringify(traceData.corrections) }}</p>
      <p class="hint">当前有效：{{ JSON.stringify(traceData.current_effective) }}</p>
      <p class="hint">回写记录：{{ JSON.stringify(traceData.writebacks) }}</p>
    </section>

    <section v-if="reconcileData" class="panel" data-testid="reconcile-panel">
      <h3 class="panel-title">回写中断核对</h3>
      <p class="hint">{{ reconcileData.提示 }}</p>
      <p class="hint">原回执收件结果：{{ JSON.stringify(reconcileData.原回执收件结果) }}</p>
      <p class="hint">当前有效结果：{{ JSON.stringify(reconcileData.当前有效结果) }}</p>
      <p class="hint">当前有效回写：{{ JSON.stringify(reconcileData.当前有效回写) }}</p>
      <button class="btn" type="button" @click="submitSupplement">按补件重新提交</button>
    </section>

    <footer class="page-foot">
      <span>共 {{ receipts.length }} 张回执</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import {
  confirmImportBatch,
  confirmReceipt,
  importReports,
  listPendingReviews,
  listReceipts,
  reconcileReceipt,
  resolveReceiptReview,
  supplementReceipt,
  traceReceipt,
  writeBackReceipt,
} from '@/api/backend-service'
import type { ImportReceipt, PendingReview } from '@/domain/health_check_import'
import { SAMPLE_REPORTS, samplePayload } from '@/domain/health_check_import'
const receipts = ref<ImportReceipt[]>([])
const pendingReviews = ref<PendingReview[]>([])
const rawInput = ref(JSON.stringify(samplePayload(), null, 2))
const importer = ref('健康管理师-王')
const autoConfirm = ref(false)
const importing = ref(false)
const errorMessage = ref('')
const batchMessage = ref('')
const lastBatchId = ref<number | null>(null)
const expandedId = ref<number | null>(null)
const resolveTarget = ref<PendingReview | null>(null)
const resolveForm = ref<Record<string, string>>({})
const traceData = ref<Record<string, unknown> | null>(null)
const reconcileData = ref<Record<string, unknown> | null>(null)

const stats = ref([
  { label: '收件回执', value: 0 },
  { label: '待确认', value: 0 },
  { label: '待复核', value: 0 },
  { label: '已写回', value: 0 },
])

function refreshStats() {
  stats.value = [
    { label: '收件回执', value: receipts.value.filter((row) => row.收件状态 === '已收件').length },
    { label: '待确认', value: receipts.value.filter((row) => row.确认状态 === '待确认').length },
    { label: '待复核', value: pendingReviews.value.length },
    { label: '已写回', value: receipts.value.filter((row) => row.回写状态 === '已写回').length },
  ]
}

function loadSample() {
  rawInput.value = JSON.stringify(samplePayload(SAMPLE_REPORTS), null, 2)
}

async function submitImport() {
  importing.value = true
  errorMessage.value = ''
  batchMessage.value = ''
  try {
    const parsed = JSON.parse(rawInput.value)
    const payload = Array.isArray(parsed)
      ? { files: parsed, 导入人: importer.value }
      : { ...parsed, 导入人: importer.value, 自动确认: autoConfirm.value }
    const result = await importReports(payload)
    if (!result.ok) throw new Error(result.message)
    batchMessage.value = result.message
    lastBatchId.value = result.batch_id ?? null
    if (autoConfirm.value) {
      await reload()
    } else {
      receipts.value = result.receipts
      await reloadReviews()
      refreshStats()
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导入失败'
  } finally {
    importing.value = false
  }
}

async function reload() {
  const payload = await listReceipts({})
  receipts.value = payload.items
  await reloadReviews()
  refreshStats()
}

async function reloadReviews() {
  const payload = await listPendingReviews()
  pendingReviews.value = payload.items
  refreshStats()
}

function focusReceipt(receipt: ImportReceipt) {
  expandedId.value = receipt.id
  resolveTarget.value = pendingReviews.value.find((item) => item.回执ID === receipt.id) ?? null
  resolveForm.value = {
    档案编号: receipt.档案编号 ?? '',
    预约编号: receipt.预约编号 ?? '',
    项目: '',
  }
}

function openResolve(item: PendingReview) {
  resolveTarget.value = item
  resolveForm.value = { 档案编号: '', 预约编号: '', 项目: item.项目 }
}

async function submitResolve() {
  if (!resolveTarget.value) return
  errorMessage.value = ''
  try {
    const values: Record<string, string> = {}
    if (resolveForm.value.档案编号) values.档案编号 = resolveForm.value.档案编号
    if (resolveForm.value.预约编号) values.预约编号 = resolveForm.value.预约编号
    if (resolveForm.value.项目) values.项目 = resolveForm.value.项目
    const result = await resolveReceiptReview(resolveTarget.value.回执ID, values)
    if (!result.ok) throw new Error(result.message)
    batchMessage.value = result.message
    resolveTarget.value = null
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '核对失败'
  }
}

async function confirmOne(receipt: ImportReceipt) {
  await run(() => confirmReceipt(receipt.id))
}

async function confirmBatch() {
  if (lastBatchId.value === null) return
  await run(() => confirmImportBatch(lastBatchId.value as number))
}

async function writeBackOne(receipt: ImportReceipt) {
  await run(() => writeBackReceipt(receipt.id))
}

async function run(action: () => Promise<{ ok: boolean; message: string }>) {
  errorMessage.value = ''
  try {
    const result = await action()
    if (!result.ok) throw new Error(result.message)
    batchMessage.value = result.message
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
    await reload()
  }
}

async function showTrace(receipt: ImportReceipt) {
  traceData.value = await traceReceipt(receipt.id)
}

async function showReconcile(receipt: ImportReceipt) {
  reconcileData.value = await reconcileReceipt(receipt.id)
}

async function submitSupplement() {
  if (!reconcileData.value) return
  const receiptId = Number(reconcileData.value.receipt_id)
  const sample = SAMPLE_REPORTS.find((item) => item.报告类型 === '机构更正报告')
  await run(() => supplementReceipt(receiptId, {
    已核对原回执: true,
    操作人: importer.value,
    项目列表: sample?.项目列表 ?? [],
  }))
}

onMounted(async () => {
  try {
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '回执读取失败'
  }
})
</script>
