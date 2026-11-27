import { request } from './client'
import type {
  BatchDetail,
  BatchSummary,
  CorrectionItem,
  Reading,
  SubmitResult,
  TraceResult,
  WindowValue,
} from '@/domain/correction'

async function json<T>(response: Response, fallback: string): Promise<T> {
  if (!response.ok) {
    let detail = fallback
    try {
      const payload = await response.json()
      if (payload?.detail) detail = String(payload.detail)
    } catch {
      /* 保留兜底文案 */
    }
    throw new Error(detail)
  }
  return (await response.json()) as T
}

export async function listBatches(): Promise<BatchSummary[]> {
  const payload = await json<{ data: BatchSummary[] }>(
    await request('/api/correction/batches'),
    '更正批次读取失败',
  )
  return payload.data
}

export async function getBatch(batchId: string): Promise<BatchDetail> {
  return await json<BatchDetail>(
    await request(`/api/correction/batches/${encodeURIComponent(batchId)}`),
    '更正处置详情读取失败',
  )
}

export async function listReadings(params: Record<string, string> = {}): Promise<Reading[]> {
  const query = new URLSearchParams(params).toString()
  const payload = await json<{ data: Reading[] }>(
    await request(`/api/correction/readings?${query}`),
    '检定读数读取失败',
  )
  return payload.data
}

export async function listWindows(params: Record<string, string> = {}): Promise<WindowValue[]> {
  const query = new URLSearchParams(params).toString()
  const payload = await json<{ data: WindowValue[] }>(
    await request(`/api/correction/windows?${query}`),
    '降采样窗口读取失败',
  )
  return payload.data
}

export async function addBatchItem(
  batchId: string,
  item: { reading_id?: string; sampling_identity?: string; alternate_value: number },
): Promise<{ ok: boolean; message: string; batch?: BatchDetail; item?: CorrectionItem }> {
  return await json(
    await request(`/api/correction/batches/${encodeURIComponent(batchId)}/items`, {
      method: 'POST',
      body: JSON.stringify(item),
    }),
    '更正行加入失败',
  )
}

export async function submitBatch(
  batchId: string,
  items: {
    item_id: string
    alternate_value?: number
    confirmed?: boolean
    reading_id?: string
  }[],
): Promise<SubmitResult> {
  return await json(
    await request(`/api/correction/batches/${encodeURIComponent(batchId)}/submit`, {
      method: 'POST',
      body: JSON.stringify({ items }),
    }),
    '更正提交失败',
  )
}

export async function traceValue(params: Record<string, string>): Promise<TraceResult> {
  const query = new URLSearchParams(params).toString()
  return await json<TraceResult>(
    await request(`/api/correction/trace?${query}`),
    '值去向追踪失败',
  )
}

export async function reviewReading(
  readingId: string,
  decision: 'accept_new' | 'keep_current',
): Promise<{ ok: boolean; message: string; accepted_value?: number | null }> {
  return await json(
    await request(`/api/correction/readings/${encodeURIComponent(readingId)}/review`, {
      method: 'POST',
      body: JSON.stringify({ decision }),
    }),
    '复核操作失败',
  )
}
