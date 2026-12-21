export type Band = 'low' | 'medium' | 'high'
export type Risk = { id: string; name: string; risk_score: number; risk_band: Band; risk_reasons: string[]; owed: number; overdue: number }
export type Week = { from: string; to: string; low: number; expected: number }
export type Dashboard = {
  business: string; today: string; outstanding: number
  aging: Record<'not_due' | '0-7' | '8-30' | '30+', number>
  metrics: { collected_7d: number; days_to_pay: number | null; paid_within_7d: number | null; promises_kept: number | null; questions_7d: number }
  risk: Risk[]; forecast: Week[]; promises: { amount: number; promised_on: string; code: string; name: string }[]
}
export type Installment = { seq: number; amount: number; balance: number; due_date: string }
export type Invoice = {
  id: string; code: string; amount: number; balance: number; due_date: string; status: 'open' | 'paid' | 'void'; description: string | null; source: string
  disputed_at: string | null; dispute_reason: string | null; customer_id: string; customer: string; promised_on: string | null; installments: Installment[]
}
export type Json = Record<string, unknown>
export type Action = {
  id: number; run_id: string; event: string; prompt_version: string; tool: string; input: Json; output: Json; approval_id: string | null
  created_at: string; payment_event_id?: string | null; code: string | null; can_undo?: boolean; customer?: string | null; customer_id?: string | null
}
export type Message = { id: string; direction: 'in' | 'out'; channel: string; text: string; intent: string | null; kind: string | null; status: string; status_reason: string | null; created_at: string }
export type Customer = {
  id: string; name: string; contact_name: string | null; phone: string | null; email: string | null; language: string; risk_score: number; risk_band: Band
  risk_reasons: string[]; opted_out: boolean; on_telegram: boolean; invite?: string
}
export type CustomerDetail = Customer & { credit: number; aliases: { kind: string; value: string; source: string }[]; timeline: Action[]; messages: Message[] }
export type Candidate = { customer: string; code: string; score: number; reasons: string[] }
export type Inbox = {
  approvals: { id: string; kind: string; payload: Json; created_at: string; customer: string | null }[]
  reviews: { id: string; candidates: Candidate[]; amount: number; payer_name: string | null; payer_account_last4: string | null; occurred_at: string }[]
}
export type Policy = {
  max_installments: number; min_first_percent: number; max_term_days: number; max_promise_days: number
  own_accounts: { name?: string; last4?: string }[]; finco_enabled: boolean
}

const KEY = 'birr.token'
export const token = {
  get: () => localStorage.getItem(KEY) ?? '',
  set: (t: string) => localStorage.setItem(KEY, t),
  clear: () => localStorage.removeItem(KEY),
}
export class Unauthorized extends Error {}

export async function call<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  const r = await fetch(path, {
    method,
    headers: { Authorization: `Bearer ${token.get()}`, ...(body === undefined ? {} : { 'Content-Type': 'application/json' }) },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (r.status === 401) throw new Unauthorized('Please sign in')
  if (!r.ok) {
    const detail = (await r.json().catch(() => null))?.detail
    throw new Error(typeof detail === 'string' ? detail : `The server answered ${r.status}`)
  }
  return r.json()
}

/** Santim to birr text, in whole numbers all the way: 123450 → "1,234.50". */
export function birr(santim: number): string {
  const whole = Math.trunc(santim / 100).toLocaleString('en-US')
  const rest = Math.abs(santim % 100)
  return rest ? `${whole}.${String(rest).padStart(2, '0')}` : whole
}
/** "1,234.5" → 123450, or null. */
export function santim(text: string): number | null {
  const m = /^(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?$/.exec(text.trim())
  return m ? Number(m[1].replace(/,/g, '')) * 100 + Number((m[2] ?? '').padEnd(2, '0')) : null
}
const ZONE = 'Africa/Addis_Ababa'
/** A calendar date ("2026-12-21") has no time zone; read it as such. */
export const day = (d: string) => new Date(`${d}T00:00:00Z`).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', timeZone: 'UTC' })
export const moment = (t: string) => new Date(t).toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', timeZone: ZONE })
