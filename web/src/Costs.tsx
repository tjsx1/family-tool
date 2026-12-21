import { useEffect, useState, type FormEvent, type ReactNode } from 'react'
import { catLook, Chip, subLook } from './icons'
import { Form } from './RecurringForm'
import { Contracts } from './Contracts'
import { Forecast } from './Forecast'
import { Cars } from './Cars'
import { Loans } from './Loans'
import { Power } from './Power'
import { api, chf, day, INTERVALS, monthName, thisMonth, useApi, type Category, type Interval, type Merchant, type Recurring, type Subs, type Subscription } from './lib'

const RHYTHMS = Object.entries(INTERVALS).filter(([k]) => k !== 'once' && k !== 'fourmonthly')
type Mode = 'cancel' | 'edit'

type Filter = 'alle' | 'abo' | 'fix' | 'police'

const Mark = ({ sub, onClick }: { sub: boolean; onClick: () => void }) => (
  <button className={sub ? 'mark abo' : 'mark fix'} title="Klicken zum Umschalten" onClick={onClick}>{sub ? '🔄 Abo' : '📌 Fixkosten'}</button>
)

/** Fixkosten (erfasst) und Abos (aus Kartenbuchungen erkannt) in einer Liste. */
export function Costs({ categories, fixed, isOn, tick, onChanged }: { categories: Category[]; fixed: Recurring[]; isOn: (r: Recurring) => boolean; tick: number; onChanged: () => void }) {
  const { data, error, reload } = useApi<Subs>('subscriptions')
  const [form, setForm] = useState<{ key: string; mode: Mode } | null>(null)
  const [adding, setAdding] = useState(false)
  const [picking, setPicking] = useState(false)
  const [msg, setMsg] = useState('')
  const [filter, setFilter] = useState<Filter>('alle')
  const [editFix, setEditFix] = useState<{ id: number | null; mode: Mode } | null>(null)
  useEffect(() => { if (tick) reload() }, [tick, reload])

  const save = async (s: Subscription, patch: Partial<Subscription>) => {
    const { merchant_key, name, interval, status, ends_on, person, is_sub } = { ...s, ...patch }
    try {
      await api('subscriptions', 'PUT', { merchant_key, name, interval, status: status === 'open' ? 'active' : status, ends_on, person, is_sub })
      setForm(null); setMsg('')
    } catch (e) { setMsg((e as Error).message) }
    reload()
  }
  const saveFix = async (r: Recurring, patch: Partial<Recurring>) => {
    try { await api(`recurring/${r.id}`, 'PUT', { ...r, ...patch }); setMsg('') } catch (e) { setMsg((e as Error).message) }
    setEditFix(null); onChanged()
  }
  if (!data) return error ? <p className="error" role="alert">{error}</p> : <p className="muted">Lädt …</p>

  const shown = data.items.filter((i) => i.status !== 'ignored')
  const running = shown.filter((i) => i.running), ignored = data.items.filter((i) => i.status === 'ignored')
  const maybe = shown.filter((i) => !i.running && i.status === 'open'), ended = shown.filter((i) => !i.running && i.status === 'cancelled')
  const late = shown.filter((i) => i.late_count > 0)

  const isPolicy = (r: Recurring) => categories.find((c) => c.id === r.category_id)?.name === 'Versicherungen'
  const show = (sub: boolean) => filter === 'alle' || (filter === 'abo') === sub
  const fixOn = fixed.filter(isOn), fixOff = fixed.filter((r) => !isOn(r))
  const total = (sub: boolean) => fixOn.filter((r) => !!r.is_sub === sub).reduce((a, r) => a + r.monthly_rp, 0) + running.filter((s) => s.is_sub === sub).reduce((a, s) => a + s.monthly_rp, 0)
  const list = (subs: Subscription[], fixes: Recurring[]): ReactNode[] => [
    ...subs.filter((s) => show(s.is_sub)).map((s) => [s.monthly_rp, row(s)] as const), ...fixes.filter((r) => filter === 'police' ? isPolicy(r) : show(!!r.is_sub)).map((r) => [r.monthly_rp, fixRow(r)] as const),
  ].sort((a, b) => b[0] - a[0]).map((x) => x[1])

  const fixRow = (r: Recurring) => {
    const cat = categories.find((c) => c.id === r.category_id)?.name
    const mode = editFix?.id === r.id ? editFix.mode : null
    const toggle = (m: Mode) => setEditFix(mode === m ? null : { id: r.id, mode: m })
    return (
      <li key={`f${r.id}`} className="sub">
        <div className="subhead"><Chip look={catLook(cat)} />
          <div><b>{r.doc_url ? <a href={r.doc_url} target="_blank" rel="noreferrer">{r.name}</a> : r.name}</b><small>{[r.person, r.interval === 'once' ? `einmalig im ${monthName(r.start_month)}` : INTERVALS[r.interval], cat, r.start_month > thisMonth() && `ab ${monthName(r.start_month)}`, r.end_month && `bis ${monthName(r.end_month)}`, r.note].filter(Boolean).join(' · ')}</small></div>
          <div className="num"><b>{chf(r.amount_rp)}</b>{!['once', 'monthly'].includes(r.interval) && <small>{chf(r.monthly_rp)} pro Monat</small>}</div></div>
        <div className="subactions"><Mark sub={!!r.is_sub} onClick={() => void saveFix(r, { is_sub: !r.is_sub })} />
          {r.end_month ? <button onClick={() => void saveFix(r, { end_month: null })}>✅ Läuft weiter</button> : r.interval !== 'once' && <button onClick={() => toggle('cancel')}>🛑 Gekündigt</button>}
          {r.doc_url ? <a className="btn" href={r.doc_url} target="_blank" rel="noreferrer">📄 Ansehen</a> : isPolicy(r) && <button onClick={() => setPicking(true)}>📎 Police fehlt</button>}
          <button onClick={() => toggle('edit')}>✏️ Bearbeiten</button></div>
        {mode === 'edit' && <Form edit={{ kind: 'expense', item: r }} categories={categories} onDone={() => { setEditFix(null); onChanged() }} onCancel={() => setEditFix(null)} />}
        {mode === 'cancel' && <form className="grid form" onSubmit={(e) => { e.preventDefault(); void saveFix(r, { end_month: String(new FormData(e.currentTarget).get('end')) }) }}>
          <label>Letzter Monat<input type="month" name="end" required pattern="20\d\d-\d\d" min={r.start_month} defaultValue={thisMonth()} /></label>
          <div className="actions"><button className="primary">Speichern</button><button type="button" onClick={() => setEditFix(null)}>Abbrechen</button></div></form>}
      </li>
    )
  }

  const row = (s: Subscription) => {
    const mode = form?.key === s.merchant_key ? form.mode : null
    const toggle = (m: Mode) => setForm(mode === m ? null : { key: s.merchant_key, mode: m })
    return (
      <li key={s.merchant_key} className="sub">
        <div className="subhead">
          <Chip look={subLook(`${s.name} ${s.description}`)} />
          <div>
            <b>{s.name}</b>{s.status === 'open' && s.running && <span className="badge">✨ neu erkannt</span>}
            <small>{[s.person, INTERVALS[s.interval], s.description].filter(Boolean).join(' · ')}</small>
            <small>{[s.last && `zuletzt ${day(s.last)}`, s.running && s.status !== 'cancelled' && s.next_due && `nächste ca. ${day(s.next_due)}`,
              s.ends_on && `${s.running ? 'gekündigt, läuft nicht mehr ab' : 'läuft nicht mehr seit'} ${day(s.ends_on)}`,
              s.previous_rp !== null && `vorletzte Belastung ${chf(s.previous_rp)}`].filter(Boolean).join(' · ')}</small>
            {s.late_count > 0 && <small className="over">⚠ Nach dem Ende noch {s.late_count}× belastet, total CHF {chf(s.late_rp)}</small>}
          </div>
          <div className="num"><b>{chf(s.amount_rp)}</b>{s.interval !== 'monthly' && <small>{chf(s.monthly_rp)} pro Monat</small>}<small>12 Monate: {chf(s.year_rp)}</small></div>
        </div>
        <div className="subactions">
          <Mark sub={s.is_sub} onClick={() => void save(s, { is_sub: !s.is_sub })} />
          {s.status === 'open' && <button onClick={() => void save(s, { status: 'active' })}>✅ Läuft noch</button>}
          {s.status === 'cancelled'
            ? <><button onClick={() => toggle('cancel')}>Datum ändern</button><button onClick={() => void save(s, { status: 'active', ends_on: null })}>Läuft doch noch</button></>
            : <button onClick={() => toggle('cancel')}>🛑 Gekündigt</button>}
          <button onClick={() => toggle('edit')}>✏️ Bearbeiten</button>
          <button onClick={() => void save(s, { status: 'ignored', ends_on: null })}>🙈 Kein Abo</button>
        </div>
        {mode && <RowForm key={mode} s={s} mode={mode} onSave={(p) => void save(s, p)} onCancel={() => setForm(null)} />}
      </li>
    )
  }

  return (
    <>
      <div className="tiles two">
        <div className="tile main violet"><span>💸 Fixkosten & Abos pro Monat</span><b>CHF {chf(total(true) + total(false))}</b></div>
        <div className="tile t-var"><span>🔄 davon Abos</span><b>{chf(total(true))}</b></div>
        <div className="tile t-fix"><span>📌 davon Fixkosten</span><b>{chf(total(false))}</b></div>
      </div>
      {msg && <p className="error" role="alert">{msg}</p>}
      {late.length > 0 && <p className="notice warn">⚠ Trotz Kündigung belastet: {late.map((s) => s.name).join(', ')}</p>}
      {!data.until && <p className="notice">Noch keine Buchungen vorhanden. Prüfe unter <a href="#import">Import</a> deine Abrechnung und übernimm sie ins Budget, dann erscheinen die Abos hier.</p>}
      <Forecast tick={tick} />
      <Loans items={fixOn} />
      <Cars items={fixOn} />
      <Power />
      {picking && <Contracts categories={categories} onDone={onChanged} onClose={() => setPicking(false)} />}
      <section className="card">
        <div className="title"><h2>✅ Laufend</h2><div className="bar"><button className="primary" onClick={() => setPicking(true)}>📄 Aus Paperless</button><button onClick={() => setEditFix({ id: null, mode: 'edit' })}>Von Hand erfassen</button></div></div>
        {editFix?.id === null && <Form edit={{ kind: 'expense' }} categories={categories} onDone={() => { setEditFix(null); onChanged() }} onCancel={() => setEditFix(null)} />}
        <div className="bar" role="group" aria-label="Anzeigen">{([['alle', 'Alle'], ['abo', '🔄 Abos'], ['fix', '📌 Fixkosten'], ['police', '🛡️ Versicherungen']] as const).map(([k, l]) => <button key={k} className={filter === k ? 'primary' : ''} aria-pressed={filter === k} onClick={() => setFilter(k)}>{l}</button>)}</div>
        {filter === 'police' && <p><b>CHF {chf(fixOn.filter(isPolicy).reduce((a, r) => a + r.monthly_rp, 0) * 12)} pro Jahr</b> für {fixOn.filter(isPolicy).length} erfasste Versicherungen</p>}
        <ul className="plain">{list(filter === 'police' ? [] : running, fixOn)}</ul>
      </section>
      {maybe.length > 0 && <section className="card"><h2>🤔 Vermutlich beendet</h2><p className="muted small">Seit der erwarteten Belastung kam nichts mehr. Bestätige mit «Gekündigt», das Datum ist schon vorgeschlagen.</p><ul className="plain">{maybe.map(row)}</ul></section>}
      {ended.length + fixOff.length > 0 && <section className="card"><h2>🛑 Nicht aktiv</h2><ul className="plain">{list(ended, fixOff)}</ul></section>}
      {data.until && (
        <section className="card">
          <div className="title"><h2>🔍 Fehlt ein Abo?</h2>{!adding && <button onClick={() => setAdding(true)}>Abo hinzufügen</button>}</div>
          <p className="muted small">Erkannt wird, was regelmässig über die Karte läuft. Stand der Buchungen: {day(data.until)}.</p>
          {adding && <AddForm known={data.items} onCancel={() => setAdding(false)} onSave={(s) => { setAdding(false); void save(s, { status: 'active' }) }} />}
        </section>
      )}
      {ignored.length > 0 && <details><summary>Als «Kein Abo» markiert ({ignored.length})</summary><ul className="plain">{ignored.map((s) => (
        <li key={s.merchant_key}><span>{s.name}</span><button onClick={() => void save(s, { status: 'active' })}>Ist doch ein Abo</button></li>))}</ul></details>}
    </>
  )
}

function RowForm({ s, mode, onSave, onCancel }: { s: Subscription; mode: Mode; onSave: (p: Partial<Subscription>) => void; onCancel: () => void }) {
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const f = new FormData(e.currentTarget), v = (k: string) => String(f.get(k) ?? '').trim()
    onSave(mode === 'cancel' ? { status: 'cancelled', ends_on: v('ends') } : { name: v('name'), person: v('person'), interval: v('interval') as Interval })
  }
  return (
    <form className="grid form" onSubmit={submit}>
      {mode === 'cancel'
        ? <label>Läuft nicht mehr ab<input type="date" name="ends" required autoFocus defaultValue={s.ends_on ?? s.next_due ?? ''} /><small>Vorschlag: Ende der zuletzt bezahlten Periode.</small></label>
        : <>
          <label>Name<input name="name" required maxLength={100} autoFocus defaultValue={s.name} /></label>
          <label>Person (optional)<input name="person" maxLength={60} defaultValue={s.person} /></label>
          <label>Rhythmus<select name="interval" defaultValue={s.interval}>{RHYTHMS.map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
        </>}
      <div className="actions"><button className="primary">Speichern</button><button type="button" onClick={onCancel}>Abbrechen</button></div>
    </form>
  )
}

function AddForm({ known, onSave, onCancel }: { known: Subscription[]; onSave: (s: Subscription) => void; onCancel: () => void }) {
  const { data, error } = useApi<Merchant[]>('merchants')
  const has = new Set(known.map((k) => k.merchant_key))
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const f = new FormData(e.currentTarget), v = (k: string) => String(f.get(k) ?? '').trim()
    onSave({ merchant_key: v('key'), name: v('name'), person: '', interval: v('interval') as Interval, status: 'active', ends_on: null, is_sub: true } as Subscription)
  }
  return (
    <form className="grid form" onSubmit={submit}>
      <label>Händler auf der Karte<select name="key" required defaultValue=""><option value="" disabled>Bitte wählen</option>
        {(data ?? []).filter((m) => !has.has(m.merchant_key)).map((m) => <option key={m.merchant_key} value={m.merchant_key}>{m.merchant_key} ({m.count}×, zuletzt {day(m.last)})</option>)}</select></label>
      <label>Name<input name="name" required maxLength={100} placeholder="z. B. Swisscom" /></label>
      <label>Rhythmus<select name="interval">{RHYTHMS.map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="actions"><button className="primary">Hinzufügen</button><button type="button" onClick={onCancel}>Abbrechen</button></div>
    </form>
  )
}
