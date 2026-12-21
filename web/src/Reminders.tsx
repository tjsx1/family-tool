import { useState, type FormEvent } from 'react'
import { api, day, useApi } from './lib'

type Repeat = 'once' | 'weekly' | 'monthly' | 'quarterly' | 'semiannual' | 'yearly'
type Reminder = { id: number; title: string; note: string; due: string; repeat: Repeat; lead_days: number; last_done: string | null; when: string; late: boolean; now: boolean }
const REPEAT: Record<Repeat, string> = { once: 'einmalig', weekly: 'jede Woche', monthly: 'jeden Monat', quarterly: 'alle 3 Monate', semiannual: 'jedes halbe Jahr', yearly: 'jedes Jahr' }
const LEAD = [0, 1, 3, 7, 14, 30]
const lead = (n: number) => (n === 0 ? 'am Tag selbst' : n === 1 ? '1 Tag vorher' : `${n} Tage vorher`)
const today = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}` }

/** Übersicht: nur was jetzt ansteht. */
export function RemindersNow() {
  const { data, reload } = useApi<Reminder[]>('reminders')
  const now = data?.filter((r) => r.now) ?? []
  if (!now.length) return null
  return (
    <section className="card" aria-labelledby="remnow">
      <div className="title"><h2 id="remnow">⏰ Nicht vergessen</h2><a className="small" href="#erinnerungen">Alle</a></div>
      <ul className="plain">{now.map((r) => <Row key={r.id} r={r} reload={reload} />)}</ul>
    </section>
  )
}

function Row({ r, reload, full }: { r: Reminder; reload: () => void; full?: boolean }) {
  const [edit, setEdit] = useState(false), [msg, setMsg] = useState(''), [busy, setBusy] = useState(false)
  const run = (p: Promise<unknown>) => { setBusy(true); p.then(() => { setEdit(false); reload() }, (e: Error) => setMsg(`⚠ ${e.message}`)).finally(() => setBusy(false)) }
  return (
    <li className="sub">
      <div className="subhead"><div><b>{r.title}</b><small className={r.late ? 'over' : ''}>{r.late && '⚠ '}{r.when}</small>
        {r.note && <small>{r.note}</small>}
        {full && <small>{REPEAT[r.repeat]}, Meldung {lead(r.lead_days)}{r.last_done && ` · zuletzt erledigt am ${day(r.last_done)}`}</small>}</div></div>
      <div className="subactions">
        <button disabled={busy} onClick={() => run(api(`reminders/${r.id}/done`, 'POST'))}>✓ Erledigt</button>
        {full && <button aria-expanded={edit} onClick={() => setEdit(!edit)}>{edit ? 'Schliessen' : 'Ändern'}</button>}
        {full && <button className="danger" disabled={busy} onClick={() => confirm(`«${r.title}» löschen?`) && run(api(`reminders/${r.id}`, 'DELETE'))}>Löschen</button>}
      </div>
      {edit && <Form r={r} onSave={(b) => run(api(`reminders/${r.id}`, 'PUT', b))} />}
      {msg && <p role="alert" className="error">{msg}</p>}
    </li>
  )
}

function Form({ r, onSave }: { r?: Reminder; onSave: (b: object) => void }) {
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const f = new FormData(e.currentTarget)
    onSave({ title: String(f.get('title')).trim(), note: String(f.get('note')).trim(), due: f.get('due'), repeat: f.get('repeat'), lead_days: Number(f.get('lead')) })
  }
  return (
    <form className="grid form" onSubmit={submit}>
      <label>Woran?<input name="title" required maxLength={100} defaultValue={r?.title} placeholder="z. B. Heizöl kontrollieren" /></label>
      <label>Nächster Termin<input name="due" type="date" required min={r ? undefined : today()} defaultValue={r?.due} /></label>
      <label>Wiederholen<select name="repeat" defaultValue={r?.repeat ?? 'once'}>{(Object.keys(REPEAT) as Repeat[]).map((k) => <option key={k} value={k}>{REPEAT[k]}</option>)}</select></label>
      <label>Melden<select name="lead" defaultValue={r?.lead_days ?? 0}>{[...new Set([...LEAD, r?.lead_days ?? 0])].sort((a, b) => a - b).map((n) => <option key={n} value={n}>{lead(n)}</option>)}</select></label>
      <label>Notiz<input name="note" maxLength={200} defaultValue={r?.note} /></label>
      <button className="primary">Speichern</button>
    </form>
  )
}

export function Reminders() {
  const { data, error, reload } = useApi<Reminder[]>('reminders')
  const [open, setOpen] = useState(false), [msg, setMsg] = useState('')
  if (error) return <p className="error" role="alert">{error}</p>
  if (!data) return <p className="muted">Lädt …</p>
  return (
    <section className="card">
      <div className="title"><h2>⏰ Erinnerungen</h2><button aria-expanded={open} onClick={() => setOpen(!open)}>{open ? 'Schliessen' : '+ Neu'}</button></div>
      <p className="muted small">Die Meldung kommt am Morgen aufs Handy, ab 8 Uhr. Nach dem Termin erinnert sie alle 3 Tage, bis du «Erledigt» tippst.</p>
      {open && <Form onSave={(b) => void api('reminders', 'POST', b).then(() => { setOpen(false); setMsg(''); reload() }, (e: Error) => setMsg(`⚠ ${e.message}`))} />}
      {msg && <p role="alert" className="error">{msg}</p>}
      {data.length ? <ul className="plain">{data.map((r) => <Row key={r.id} r={r} reload={reload} full />)}</ul> : <p>Noch keine Erinnerung.</p>}
    </section>
  )
}
