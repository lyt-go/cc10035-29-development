<template>
  <section class="page correction-page">
    <header class="page-head">
      <div>
        <h2>更正处置</h2>
        <p class="page-desc">
          用成组检定读数提交分项更正：逐条比较原值与检定员填报的替代值，
          只有被确认的行才会让对应降采样窗口重新出值。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" type="button" data-testid="reload-correction" @click="reloadAll">
          刷新
        </button>
      </div>
    </header>

    <p v-if="errorMessage" class="error-text" data-testid="correction-error">{{ errorMessage }}</p>
    <p v-if="noticeMessage" class="notice-text" data-testid="correction-notice">{{ noticeMessage }}</p>

    <section class="readings-panel">
      <h3 class="correction-title">原值查询（设备 / 测点 / 采样身份）</h3>
      <form class="filter-bar" @submit.prevent="loadReadings">
        <label class="filter-item">
          <span>设备编号</span>
          <input v-model="readingFilters.device_id" data-testid="reading-filter-device" />
        </label>
        <label class="filter-item">
          <span>测点编号</span>
          <input v-model="readingFilters.point_id" data-testid="reading-filter-point" />
        </label>
        <label class="filter-item">
          <span>采样分钟</span>
          <input
            v-model="readingFilters.minute"
            placeholder="2026-11-27T10:00"
            data-testid="reading-filter-minute"
          />
        </label>
        <button class="btn" type="submit" data-testid="reading-query">查询原值</button>
      </form>
      <table class="data-table">
        <thead>
          <tr>
            <th>读数编号</th>
            <th>设备</th>
            <th>测点</th>
            <th>采样身份</th>
            <th>采样位置</th>
            <th>采样分钟</th>
            <th>原值</th>
            <th>当前值</th>
            <th>状态</th>
            <th>替代值 / 加入批次</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="reading in readings"
            :key="reading.reading_id"
            :data-testid="`reading-${reading.reading_id}`"
          >
            <td>{{ reading.reading_id }}</td>
            <td>{{ reading.device_id }}</td>
            <td>{{ reading.point_id }}</td>
            <td>{{ reading.sampling_identity }}</td>
            <td>{{ reading.sample_position }}</td>
            <td>{{ reading.minute }}</td>
            <td>{{ reading.raw_value }}</td>
            <td>{{ reading.value }}</td>
            <td>{{ reading.status }}</td>
            <td class="reading-actions">
              <input
                v-model.number="newAlternates[reading.reading_id]"
                class="alt-input"
                type="number"
                step="any"
                :data-testid="`reading-alt-${reading.reading_id}`"
              />
              <button
                class="link"
                type="button"
                :data-testid="`reading-add-${reading.reading_id}`"
                :disabled="!activeBatchId || !reading.accepted"
                @click="addReadingToBatch(reading)"
              >
                加入当前批次
              </button>
            </td>
          </tr>
          <tr v-if="!readings.length">
            <td colspan="10" class="empty-state">没有匹配的原值记录</td>
          </tr>
        </tbody>
      </table>
    </section>

    <div class="correction-layout">
      <aside class="correction-side">
        <h3 class="correction-title">更正批次</h3>
        <button
          v-for="batch in batches"
          :key="batch.batch_id"
          type="button"
          class="batch-card"
          :class="{ active: batch.batch_id === activeBatchId }"
          :data-testid="`batch-${batch.batch_id}`"
          @click="selectBatch(batch.batch_id)"
        >
          <strong>{{ batch.batch_id }}</strong>
          <span>{{ batch.title }}</span>
          <span class="batch-meta">
            {{ batch.status }} · {{ batch.item_count }} 行
            <template v-if="batch.receipt_id"> · {{ batch.receipt_id }}</template>
          </span>
        </button>
        <p v-if="!batches.length" class="empty-state">暂无更正批次</p>
      </aside>

      <div v-if="detail" class="correction-main" :data-testid="`detail-${detail.batch_id}`">
        <div class="correction-summary">
          <article class="stat-card">
            <span class="stat-label">批次状态</span>
            <strong class="stat-value">{{ detail.status }}</strong>
          </article>
          <article class="stat-card">
            <span class="stat-label">已生效</span>
            <strong class="stat-value" data-testid="summary-successful">{{ detail.summary.successful }}</strong>
          </article>
          <article class="stat-card">
            <span class="stat-label">需复核</span>
            <strong class="stat-value" data-testid="summary-pending">{{ detail.summary.pending_review }}</strong>
          </article>
          <article class="stat-card">
            <span class="stat-label">回单</span>
            <strong class="stat-value" data-testid="summary-receipt">{{ detail.receipt_id ?? '未开立' }}</strong>
          </article>
        </div>

        <h3 class="correction-title">分项读数对比</h3>
        <table class="data-table correction-table">
          <thead>
            <tr>
              <th>确认</th>
              <th>测点</th>
              <th>采样身份 / 位置</th>
              <th>采样分钟</th>
              <th>原值</th>
              <th>检定替代值</th>
              <th>窗口</th>
              <th>行状态</th>
              <th>处理说明</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="item in detail.items"
              :key="item.item_id"
              :data-testid="`item-${item.item_id}`"
              :data-status="item.status"
            >
              <td>
                <input
                  v-model="confirmed[item.item_id]"
                  type="checkbox"
                  :data-testid="`item-confirm-${item.item_id}`"
                  :disabled="item.status === '已生效'"
                />
              </td>
              <td>{{ item.point_id ?? '—' }}</td>
              <td>
                <div>{{ item.sampling_identity ?? '—' }}</div>
                <small class="muted">{{ item.sample_position ?? '' }}</small>
              </td>
              <td>{{ item.minute ?? '—' }}</td>
              <td :data-testid="`item-original-${item.item_id}`">{{ item.original_value ?? '—' }}</td>
              <td>
                <input
                  v-model.number="alternates[item.item_id]"
                  class="alt-input"
                  type="number"
                  step="any"
                  :data-testid="`item-alternate-${item.item_id}`"
                  :disabled="item.status === '已生效'"
                />
              </td>
              <td>
                <div>{{ item.window_id ?? '—' }}</div>
                <small v-if="item.window_result_before !== null" class="muted">
                  {{ item.window_result_before }} → {{ item.window_result_after }}
                </small>
              </td>
              <td>
                <span class="pill" :class="pillClass(item.status)">{{ item.status }}</span>
              </td>
              <td class="cell-note">
                <div>{{ item.message ?? '待提交' }}</div>
                <div v-if="item.conflict" class="conflict-box" :data-testid="`item-conflict-${item.item_id}`">
                  实际接受原值：<strong>{{ item.conflict.accepted_value }}</strong>
                  <template v-if="item.conflict.new_reading">
                    ；需复核的新读数：{{ item.conflict.new_reading.reading_id }}
                    = {{ item.conflict.new_reading.value }}
                  </template>
                  <template v-else-if="item.conflict.review_reading_id">
                    ；需复核的新读数：{{ item.conflict.review_reading_id }}
                  </template>
                  <div class="conflict-actions">
                    <button
                      class="link"
                      type="button"
                      :data-testid="`keep-current-${item.item_id}`"
                      @click="reviewConflict(item, 'keep_current')"
                    >
                      保留当前原值
                    </button>
                    <button
                      class="link"
                      type="button"
                      :data-testid="`accept-new-${item.item_id}`"
                      @click="reviewConflict(item, 'accept_new')"
                    >
                      采用新读数
                    </button>
                  </div>
                </div>
                <div
                  v-if="item.status === '需复核' || item.status === '失败'"
                  class="repoint-box"
                >
                  <span class="muted">单独补正到读数</span>
                  <input
                    v-model="repoints[item.item_id]"
                    class="repoint-input"
                    :placeholder="item.reading_id ?? '读数编号'"
                    :data-testid="`repoint-${item.item_id}`"
                  />
                  <button
                    class="link"
                    type="button"
                    :data-testid="`repoint-submit-${item.item_id}`"
                    :disabled="submitting"
                    @click="submitSingle(item)"
                  >
                    提交补正
                  </button>
                </div>
              </td>
            </tr>
            <tr v-if="!detail.items.length">
              <td colspan="9" class="empty-state">该批次还没有更正行</td>
            </tr>
          </tbody>
        </table>

        <div class="page-actions correction-actions">
          <button
            class="btn primary"
            type="button"
            data-testid="submit-correction"
            :disabled="submitting || !hasConfirmedItems"
            @click="submitConfirmed"
          >
            {{ submitting ? '提交中…' : '提交已确认行' }}
          </button>
          <span class="muted">
            已勾选 {{ confirmedCount }} 行；未勾选的行不会触发窗口重算，可稍后单独补正。
          </span>
        </div>

        <h3 class="correction-title">降采样窗口</h3>
        <table class="data-table">
          <thead>
            <tr>
              <th>窗口</th>
              <th>测点</th>
              <th>窗口范围</th>
              <th>参与读数</th>
              <th>窗均值</th>
              <th>版本</th>
              <th>本次重算</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="window in detail.windows"
              :key="window.window_id"
              :data-testid="`window-${window.window_id}`"
              :data-recompute-state="window.recompute_state"
            >
              <td>{{ window.window_id }}</td>
              <td>{{ window.point_id }}</td>
              <td>{{ window.start }} ~ {{ window.end }}</td>
              <td>{{ window.values.map((v) => `${v.value}${v.accepted ? '' : '(未采用)'}`).join(', ') }}</td>
              <td :data-testid="`window-result-${window.window_id}`">{{ window.result ?? '—' }}</td>
              <td>{{ window.revision }}</td>
              <td>{{ window.recompute_state }}</td>
            </tr>
          </tbody>
        </table>

        <template v-if="detail.receipt">
          <h3 class="correction-title">回单 {{ detail.receipt.receipt_id }}</h3>
          <p class="muted" :data-testid="`receipt-${detail.receipt.receipt_id}`">
            {{ detail.receipt.status }} · 成功 {{ detail.receipt.summary.successful }} 行 ·
            待处理 {{ detail.receipt.summary.pending }} 行 ·
            最近更新 {{ detail.receipt.updated_at }}
          </p>
          <table class="data-table">
            <thead>
              <tr>
                <th>行</th>
                <th>测点</th>
                <th>原值</th>
                <th>替代值</th>
                <th>生效值</th>
                <th>窗口结果</th>
                <th>状态</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="row in detail.receipt.items"
                :key="row.item_id"
                :data-testid="`receipt-row-${row.item_id}`"
                :data-status="row.status"
              >
                <td>{{ row.item_id }}</td>
                <td>{{ row.point_id }}</td>
                <td>{{ row.original_value }}</td>
                <td>{{ row.replacement_value }}</td>
                <td>{{ row.result_value ?? '—' }}</td>
                <td>
                  {{ row.window_result_before ?? '—' }} → {{ row.window_result_after ?? '—' }}
                </td>
                <td>{{ row.status }}</td>
              </tr>
            </tbody>
          </table>
        </template>
      </div>
    </div>

    <section class="trace-panel">
      <h3 class="correction-title">值去向追踪</h3>
      <form class="filter-bar" @submit.prevent="runTrace">
        <label class="filter-item">
          <span>测点编号</span>
          <input v-model="traceForm.point_id" data-testid="trace-point" />
        </label>
        <label class="filter-item">
          <span>值</span>
          <input v-model="traceForm.value" data-testid="trace-value" />
        </label>
        <button class="btn" type="submit" data-testid="trace-submit">追踪</button>
      </form>
      <div v-if="trace" data-testid="trace-result">
        <p v-if="!trace.found">没有找到该值的记录</p>
        <template v-else>
          <p>
            实际接受值：<strong data-testid="trace-accepted">{{ trace.accepted_value ?? '—' }}</strong>
            （{{ trace.accepted_reading_id ?? '无' }}）
          </p>
          <table class="data-table">
            <thead>
              <tr><th>时间</th><th>类型</th><th>读数</th><th>值</th><th>动作 / 状态</th><th>说明</th></tr>
            </thead>
            <tbody>
              <tr v-for="(event, index) in trace.events" :key="index" data-testid="trace-event">
                <td>{{ event.at ?? '—' }}</td>
                <td>{{ event.type }}</td>
                <td>{{ event.reading_id ?? '—' }}</td>
                <td>{{ event.value ?? event.accepted_value ?? '—' }}</td>
                <td>{{ event.action ?? event.status ?? '—' }}</td>
                <td class="cell-note">{{ event.note ?? '' }}</td>
              </tr>
            </tbody>
          </table>
        </template>
      </div>
    </section>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'

import {
  addBatchItem,
  getBatch,
  listBatches,
  listReadings,
  reviewReading,
  submitBatch,
  traceValue,
} from '@/api/correction'
import type {
  BatchDetail,
  BatchSummary,
  CorrectionItem,
  Reading,
  SubmitResult,
  TraceResult,
} from '@/domain/correction'

const batches = ref<BatchSummary[]>([])
const activeBatchId = ref('')
const detail = ref<BatchDetail | null>(null)
const confirmed = reactive<Record<string, boolean>>({})
const alternates = reactive<Record<string, number>>({})
const repoints = reactive<Record<string, string>>({})
const readings = ref<Reading[]>([])
const newAlternates = reactive<Record<string, number>>({})
const readingFilters = reactive({ device_id: '', point_id: '', minute: '' })
const submitting = ref(false)
const errorMessage = ref('')
const noticeMessage = ref('')
const submitResult = ref<SubmitResult | null>(null)
const trace = ref<TraceResult | null>(null)
const route = useRoute()
const pointFilter = typeof route.query.point === 'string' ? route.query.point : ''
const traceForm = reactive({ point_id: pointFilter || 'P3', value: pointFilter ? '' : '46' })

const confirmedCount = computed(
  () => Object.values(confirmed).filter(Boolean).length,
)
const hasConfirmedItems = computed(() =>
  (detail.value?.items ?? []).some(
    (item) => confirmed[item.item_id] && item.status !== '已生效',
  ),
)

function pillClass(status: string) {
  return {
    'pill-ok': status === '已生效',
    'pill-warn': status === '需复核',
    'pill-bad': status === '失败',
  }
}

function syncEditors() {
  if (!detail.value) return
  for (const item of detail.value.items) {
    if (!(item.item_id in confirmed)) {
      confirmed[item.item_id] = item.status !== '已生效' && item.confirmed
    }
    if (!(item.item_id in alternates)) {
      alternates[item.item_id] = item.alternate_value ?? item.original_value ?? 0
    }
  }
}

async function loadReadings() {
  errorMessage.value = ''
  try {
    const filters: Record<string, string> = {}
    for (const [key, value] of Object.entries(readingFilters)) {
      if (String(value).trim()) filters[key] = String(value).trim()
    }
    readings.value = await listReadings(filters)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '原值读取失败'
  }
}

async function addReadingToBatch(reading: Reading) {
  if (!activeBatchId.value) {
    errorMessage.value = '请先选择一个更正批次'
    return
  }
  errorMessage.value = ''
  noticeMessage.value = ''
  try {
    const alternate = newAlternates[reading.reading_id]
    if (alternate === undefined || Number.isNaN(alternate)) {
      errorMessage.value = '请先填写检定员填报的替代值'
      return
    }
    const result = await addBatchItem(activeBatchId.value, {
      reading_id: reading.reading_id,
      alternate_value: alternate,
    })
    if (!result.ok) throw new Error(result.message)
    noticeMessage.value = result.message
    await refreshDetail()
    await loadReadings()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '加入更正批次失败'
  }
}

async function selectBatch(batchId: string) {
  activeBatchId.value = batchId
  errorMessage.value = ''
  try {
    detail.value = await getBatch(batchId)
    syncEditors()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '更正详情读取失败'
  }
}

async function reloadAll() {
  errorMessage.value = ''
  try {
    batches.value = await listBatches()
    if (!activeBatchId.value && batches.value.length) {
      activeBatchId.value = batches.value[0].batch_id
    }
    if (activeBatchId.value) {
      detail.value = await getBatch(activeBatchId.value)
      syncEditors()
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '更正批次读取失败'
  }
}

async function refreshDetail(result?: SubmitResult) {
  if (result) {
    detail.value = result.batch
    noticeMessage.value = result.message
  } else if (activeBatchId.value) {
    detail.value = await getBatch(activeBatchId.value)
  }
  batches.value = await listBatches()
  syncEditors()
}

async function submitConfirmed() {
  if (!detail.value) return
  submitting.value = true
  errorMessage.value = ''
  noticeMessage.value = ''
  try {
    const selected = detail.value.items
      .filter((item) => confirmed[item.item_id] && item.status !== '已生效')
      .map((item) => ({
        item_id: item.item_id,
        alternate_value: Number(alternates[item.item_id]),
        confirmed: true,
      }))
    if (!selected.length) {
      noticeMessage.value = '没有勾选需要提交的更正行'
      return
    }
    submitResult.value = await submitBatch(detail.value.batch_id, selected)
    await refreshDetail(submitResult.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '更正提交失败'
  } finally {
    submitting.value = false
  }
}

async function submitSingle(item: CorrectionItem) {
  if (!detail.value) return
  submitting.value = true
  errorMessage.value = ''
  noticeMessage.value = ''
  try {
    const payload: {
      item_id: string
      alternate_value: number
      confirmed: boolean
      reading_id?: string
    } = {
      item_id: item.item_id,
      alternate_value: Number(alternates[item.item_id]),
      confirmed: true,
    }
    const repointed = (repoints[item.item_id] ?? '').trim()
    if (repointed && repointed !== item.reading_id) {
      payload.reading_id = repointed
    }
    submitResult.value = await submitBatch(detail.value.batch_id, [payload])
    await refreshDetail(submitResult.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '单行补正失败'
  } finally {
    submitting.value = false
  }
}

async function reviewConflict(item: CorrectionItem, decision: 'accept_new' | 'keep_current') {
  const conflict = item.conflict
  const readingId = conflict?.review_reading_id ?? conflict?.new_reading?.reading_id
  if (!readingId || !detail.value) return
  submitting.value = true
  errorMessage.value = ''
  noticeMessage.value = ''
  try {
    const result = await reviewReading(readingId, decision)
    if (!result.ok) throw new Error(result.message)
    noticeMessage.value = result.message
    await refreshDetail()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '复核操作失败'
  } finally {
    submitting.value = false
  }
}

async function runTrace() {
  errorMessage.value = ''
  try {
    trace.value = await traceValue({
      point_id: traceForm.point_id,
      value: traceForm.value,
    })
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '值去向追踪失败'
  }
}

onMounted(async () => {
  await reloadAll()
  if (typeof route.query.point === 'string' && route.query.point) {
    // 从时序测点“查原值/更正”进入时，直接定位该测点
    readingFilters.point_id = route.query.point
    traceForm.point_id = route.query.point
    traceForm.value = ''
  }
  await loadReadings()
})
</script>

<style scoped>
.correction-layout { display: grid; grid-template-columns: 260px 1fr; gap: 16px; align-items: start; }
.correction-side { display: flex; flex-direction: column; gap: 8px; }
.correction-main { min-width: 0; }
.correction-title { font-size: 14px; margin: 16px 0 8px; }
.correction-summary { display: flex; gap: 12px; flex-wrap: wrap; }
.correction-actions { margin: 10px 0 0; justify-content: flex-start; align-items: center; }
.batch-card { text-align: left; border: 1px solid var(--border); background: #fff; border-radius: 8px; padding: 10px; display: flex; flex-direction: column; gap: 2px; cursor: pointer; }
.batch-card.active { border-color: var(--brand); box-shadow: 0 0 0 1px var(--brand) inset; }
.batch-meta, .muted { color: var(--muted); font-size: 12px; }
.alt-input { width: 84px; border: 1px solid var(--border); border-radius: 6px; padding: 4px 6px; }
.cell-note { max-width: 320px; font-size: 12px; }
.pill { display: inline-block; border-radius: 999px; padding: 2px 8px; font-size: 12px; background: #eef2f7; }
.pill-ok { background: #e6f6ec; color: #16794a; }
.pill-warn { background: #fff4e0; color: #9a5b00; }
.pill-bad { background: #fdecec; color: #b42318; }
.conflict-box { margin-top: 4px; padding: 6px 8px; border-left: 3px solid #f0a020; background: #fff8eb; }
.conflict-actions { display: flex; gap: 12px; margin-top: 4px; }
.repoint-box { display: flex; gap: 8px; align-items: center; margin-top: 6px; }
.repoint-input { width: 150px; border: 1px solid var(--border); border-radius: 6px; padding: 4px 6px; }
.readings-panel { margin: 4px 0 20px; }
.reading-actions { display: flex; gap: 8px; align-items: center; }
.notice-text { color: #16794a; font-size: 13px; }
.trace-panel { margin-top: 24px; }
</style>
