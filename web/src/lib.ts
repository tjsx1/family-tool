import { useCallback, useEffect, useState } from 'react'

export type Kind = 'purchase' | 'credit' | 'fee' | 'payment' | 'income' | 'transfer'
export type Source = 'card' | 'bank'
export type Category = { id: number; name: string; budget_rp: number | null }
export type Interval = 'monthly' | 'quarterly' | 'fourmonthly' | 'semiannual' | 'yearly' | 'once'
export type RecurringIn = {
  kind: 'income' | 'expense'; name: string; person: string; amount_rp: number; interval: Interval
  due_month: number; start_month: string; end_month: string | null; category_id: number | null
  match_text: string; note: string; is_sub: boolean | number; doc_id?: number | null; match_amount?: boolean | number
  pensum?: number | null; allowance_rp?: number; extra_rp?: number; extra_month?: number; car?: string; loan_rp?: number; loan_interest?: boolean | number
}
export type Recurring = RecurringIn & { id: number; monthly_rp: number; doc_url: string | null; steps: { from_month: string; pensum: number }[]; loan?: { paid_rp: number; open_rp: number; count: number; ends: string | null } | null }
export type Suggestion = RecurringIn & { key: string; count: number; last: string; reason: string }
export type Preset = Omit<RecurringIn, 'amount_rp'> & { amount_rp: number | null }
export type PlanMonth = { month: string; income_rp: number; regular_rp: number; fixed_rp: number; special: { name: string; amount_rp: number; interval: Interval }[]
  incomes: { name: string; person: string; pensum: number | null; amount_rp: number; extra: boolean }[]; monthly: { name: string; amount_rp: number; sub: boolean }[]
  result_rp: number; start_rp: number | null; end_rp: number | null; bill_rp: number; later_rp: number }
export type ForecastData = { fixed_rp: number; income_rp: number; variable_avg_rp: number | null; based_on: number; income_exact: boolean
  variable_month_rp: number | null; card_limit_rp: number | null; card_before_rp: number | null
  months: PlanMonth[] }
export type Totals = {
  income_paid_rp: number; fixed_paid_rp: number; result_rp: number
  month: string; income_rp: number; fixed_rp: number; variable_rp: number; left_rp: number
  tx_count: number; covered_count: number
}
export type CatRow = { id: number | null; name: string; budget_rp: number | null; fixed_rp: number; variable_rp: number; spent_rp: number }
export type Summary = Totals & { categories: CatRow[]; trend: Totals[]; due: { name: string; amount_rp: number; paid: boolean }[]; unbilled_rp: number
  cards: { id: number; name: string; limit_rp: number; spent_rp: number | null; until: string | null }[] }
export type CardLimit = { id: number; name: string; limit_rp: number; from_month: string }
export type Tx = {
  id: number; date: string; description: string; amount_rp: number; kind: Kind
  category_id: number | null; account: string | null; source: Source | null; open_bill?: boolean; provisional?: number; fixed_name: string | null
}
export type ImportInfo = {
  id: number; filename: string; account: string; source: Source; status: 'processing' | 'review' | 'done' | 'error'
  error: string | null; progress: string; tx_count: number; first_date: string | null; last_date: string | null
}
export type DraftRow = {
  date: string; description: string; amount_rp: number; kind: Kind; issue: string | null
  duplicate: 'sure' | 'maybe' | null; duplicate_of?: string; category_id: number | null
}
export type Draft = ImportInfo & { rows: DraftRow[]; warnings: string[]; check: { ok: boolean | null; sum_rp: number; line: string | null } | null }

export type Subscription = {
  merchant_key: string; name: string; interval: Interval; person: string; status: 'open' | 'active' | 'cancelled' | 'ignored'
  ends_on: string | null; description: string; count: number; amount_rp: number; monthly_rp: number; previous_rp: number | null
  year_rp: number; first: string | null; last: string | null; next_due: string | null; lapsed: boolean; running: boolean
  late_count: number; late_rp: number; is_sub: boolean
}
export type Subs = { items: Subscription[]; monthly_rp: number; until: string | null }
export type Merchant = { merchant_key: string; count: number; last: string }

export const KINDS: Record<Kind, string> = { purchase: 'Einkauf', credit: 'Gutschrift', fee: 'Gebühr', payment: 'Kartenzahlung', income: 'Einkommen', transfer: 'Übertrag' }
/** Nur diese Arten zählen als Ausgabe und haben eine Kategorie. */
export const isSpending = (k: Kind) => k === 'purchase' || k === 'credit' || k === 'fee'
export const SOURCES: Record<Source, string> = { card: 'Kreditkarte', bank: 'Bankkonto' }
export const INTERVALS: Record<Interval, string> = {
  monthly: 'monatlich', quarterly: 'vierteljährlich', fourmonthly: 'alle 4 Monate', semiannual: 'halbjährlich', yearly: 'jährlich', once: 'einmalig',
}

export async function api<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  const form = body instanceof FormData
  let r: Response
  try {
    r = await fetch(`/api/${path}`, {
      method, body: form ? body : body === undefined ? undefined : JSON.stringify(body),
      headers: body === undefined || form ? {} : { 'content-type': 'application/json' },
    })
  } catch {
    throw new Error('Server nicht erreichbar')
  }
  const data = await r.json().catch(() => null)
  if (!r.ok) {
    const d = data?.detail
    throw new Error(typeof d === 'string' ? d : Array.isArray(d) ? d.map((x) => x.msg.replace('Value error, ', '')).join(', ') : `Fehler ${r.status}`)
  }
  return data as T
}

/** Lädt bei jedem Pfadwechsel; Antworten eines überholten Pfads werden verworfen. */
export function useApi<T>(path: string) {
  const [state, setState] = useState<{ path: string; data?: T; error?: string }>({ path })
  const [tick, setTick] = useState(0)
  useEffect(() => {
    let alive = true
    api<T>(path).then(
      (data) => alive && setState({ path, data }),
      (e: Error) => alive && setState((s) => ({ path, data: s.path === path ? s.data : undefined, error: e.message })),
    )
    return () => { alive = false }
  }, [path, tick])
  const reload = useCallback(() => setTick((t) => t + 1), [])
  const fresh = state.path === path
  return { data: fresh ? state.data : undefined, error: fresh ? state.error : undefined, reload }
}

const full = new Intl.NumberFormat('de-CH', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
const whole = new Intl.NumberFormat('de-CH', { maximumFractionDigits: 0 })
export const chf = (rp: number) => full.format(rp / 100)
export const chf0 = (rp: number) => whole.format(Math.round(rp / 100) || 0)

/** "1'234.50" → 123450; null wenn keine Zahl. */
export function parseChf(s: string): number | null {
  const t = s.replace(/['’\s]|CHF/gi, '').replace(',', '.')
  return /^-?\d+(\.\d{1,2})?$/.test(t) ? Math.round(parseFloat(t) * 100) : null
}

export const MONTHS = ['Januar', 'Februar', 'März', 'April', 'Mai', 'Juni', 'Juli', 'August', 'September', 'Oktober', 'November', 'Dezember']
export const thisMonth = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}` }
export const monthName = (m: string) => `${MONTHS[+m.slice(5) - 1]} ${m.slice(0, 4)}`
export function addMonths(m: string, n: number) {
  const t = +m.slice(0, 4) * 12 + +m.slice(5) - 1 + n
  return `${Math.floor(t / 12)}-${String((t % 12) + 1).padStart(2, '0')}`
}
/** Bankbuchung: Gegenpartei und Zahlungsgrund statt Referenznummern und IBAN. */
export function bankText(d: string) {
  const reason = /Zahlungsgrund: ([^;]{3,80})/.exec(d)?.[1]
  return { name: d.split(';')[0], reason: reason && !/^(QRR|\+41|[\d ]+$)/.test(reason) ? reason : '' }
}
export const day = (iso: string) => `${iso.slice(8)}.${iso.slice(5, 7)}.${iso.slice(0, 4)}`

/** Wer dieses Gerät benutzt, gewählt im Chat. */
export const WHO = 'family-person'

const agent = navigator.userAgent
/** Läuft die Seite in unserer Android-App? */
export const IN_APP = agent.includes('FamilyToolApp')
export const APP_VERSION = Number(agent.match(/FamilyToolApp\/(\d+)/)?.[1] ?? 0)
export const ANDROID = agent.includes('Android') && !IN_APP

/** Wer hier wohnt und was eingeschaltet ist. Einmal beim Start geholt (household.py). */
export type Home = {
  person: string; login: string; adults: string[]; named: boolean; children: string[]; modules: string[]; commune: string; commune_rates: Record<string, string>; logins: Record<string, string>
  oil: { tank: number; latitude: number; longitude: number; since: string; year_before: number; supplier: string }
  chat: boolean; docs: boolean; power: boolean; app: boolean; setup: { steps: { key: string; auto: boolean; done: boolean; status: string }[]; done: number; total: number; closed: boolean }
}
let current: Home | null = null
export const home = () => current!
export async function loadHome() {
  current = await api<Home>('me')
  if (!current.adults.includes(localStorage.getItem(WHO) ?? '')) localStorage.setItem(WHO, current.person)
}
export const people = () => (current ? [...current.adults, ...current.children] : [])
/** Wie household.short: «Lohnkonto Alex» gehört Alexander, solange es eindeutig ist. */
export function shortName(name: string) {
  const low = name.toLowerCase()
  return current?.adults.some((o) => o !== name && o.toLowerCase().slice(0, 4) === low.slice(0, 4)) ? low : low.slice(0, 4)
}
