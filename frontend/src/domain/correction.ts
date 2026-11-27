/** 更正处置的数据契约：与后端 `/api/correction` 返回结构保持一致。 */

export type Reading = {
  reading_id: string
  device_id: string
  point_id: string
  sampling_identity: string
  sample_position: string
  minute: string
  sampled_at: string
  value: number
  raw_value: number
  current_value: number
  value_source: string
  status: string
  accepted: boolean
  superseded_by: string | null
  supersedes: string | string[] | null
  window_id: string
  revision: number
  history: { value?: number; action?: string; at?: string; note?: string }[]
}

export type CorrectionItem = {
  item_id: string
  batch_id: string
  reading_id: string | null
  device_id: string | null
  point_id: string | null
  sampling_identity: string | null
  sample_position: string | null
  minute: string | null
  window_id: string | null
  original_value: number | null
  alternate_value: number | null
  confirmed: boolean
  status: string
  code: string | null
  message: string | null
  result_value: number | null
  accepted_value: number | null
  accepted_reading_id: string | null
  applied_at: string | null
  attempts: number
  window_result_before: number | null
  window_result_after: number | null
  conflict: CorrectionConflict | null
  reading: Reading | null
}

export type CorrectionConflict = {
  accepted_value: number | null
  accepted_reading_id: string | null
  new_reading?: Reading | null
  review_reading_id?: string
  reason?: string
}

export type WindowValue = {
  window_id: string
  device_id: string
  point_id: string
  start: string
  end: string
  granularity: string
  agg_function: string
  result: number | null
  revision: number
  values: { reading_id: string; value: number; accepted: boolean; status: string }[]
  reading_ids: string[]
  recompute_history: {
    batch_id?: string | null
    reading_id?: string | null
    before?: number | null
    after?: number | null
    at?: string
    note?: string
  }[]
  affected_item_ids?: string[]
  recompute_state?: string
  will_recompute?: boolean
}

export type ReceiptRow = {
  item_id: string
  reading_id: string | null
  device_id: string | null
  point_id: string | null
  sampling_identity: string | null
  original_value: number | null
  replacement_value: number | null
  result_value: number | null
  accepted_value: number | null
  accepted_reading_id: string | null
  status: string
  code: string | null
  message: string | null
  applied_at: string | null
  window_id: string | null
  window_result_before: number | null
  window_result_after: number | null
  current_reading_value: number | null
}

export type Receipt = {
  receipt_id: string
  batch_id: string
  issued_at: string
  updated_at: string
  status: string
  items: ReceiptRow[]
  successful_items: ReceiptRow[]
  pending_items: ReceiptRow[]
  summary: { successful: number; pending: number; total: number }
}

export type BatchSummary = {
  batch_id: string
  title: string
  status: string
  review_required: boolean
  receipt_id: string | null
  item_count: number
  counts: Record<string, number>
  created_at: string
  submitted_at: string | null
}

export type BatchDetail = {
  batch_id: string
  title: string
  status: string
  review_required: boolean
  created_at: string
  submitted_at: string | null
  last_submitted_at: string | null
  receipt_id: string | null
  receipt: Receipt | null
  items: CorrectionItem[]
  windows: WindowValue[]
  summary: {
    total: number
    counts: Record<string, number>
    successful: number
    pending_review: number
    failed: number
    unsubmitted: number
  }
  audit: { action: string; at: string; note?: string }[]
}

export type SubmitResult = {
  ok: boolean
  message: string
  batch: BatchDetail
  results: {
    ok: boolean
    item_id: string
    reading_id: string | null
    status: string
    code?: string
    idempotent?: boolean
    skipped?: boolean
    accepted_value?: number | null
    accepted_reading_id?: string | null
    new_reading?: Reading | null
    window_result_before?: number | null
    window_result_after?: number | null
    message?: string
  }[]
  receipt: Receipt
  receipt_id: string
  review_required: boolean
  conflict_count: number
  idempotent: boolean
}

export type TraceEvent = {
  type: string
  at?: string
  reading_id?: string
  value?: number | null
  action?: string | null
  status?: string
  accepted?: boolean
  batch_id?: string
  item_id?: string
  note?: string
  accepted_value?: number | null
  superseded_by?: string | null
}

export type TraceResult = {
  found: boolean
  point_id?: string
  device_id?: string
  sample_position?: string
  accepted_value?: number | null
  accepted_reading_id?: string | null
  accepted_reading?: Reading | null
  events: TraceEvent[]
  readings: Reading[]
  correction_items: {
    batch_id: string
    receipt_id: string | null
    item_id: string
    reading_id: string
    original_value: number | null
    alternate_value: number | null
    status: string
    result_value: number | null
    accepted_value: number | null
    message: string | null
  }[]
  windows: WindowValue[]
  message?: string
}
