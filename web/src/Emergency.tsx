import { useState, type FormEvent } from 'react'
import { INTERVALS, api, chf, chf0, day, useApi, type Interval, people } from './lib'
import type { Doc } from './Docs'

type Section = 'kontakt' | 'gesundheit' | 'leistung' | 'ort' | 'wunsch'
type Item = { id: number; section: Section; slot: string; person: string; title: string; text: string; phone: string; doc_id: number | null; doc_url: string | null }
type Gap = { slot: string; section: Section; person: string; title: string; why: string }
type Post = { id: number; name: string; person: string; note: string; amount_rp: number; interval: Interval; doc_url: string | null; open_rp?: number }
type Folder = { numbers: { number: string; name: string }[]; steps: { title: string; steps: string[] }[]; items: Item[]; missing: Gap[]; slots: number
  insurances: Post[]; loans: Post[]; leasing: Post[]; accounts: { name: string; kind: 'bank' | 'card'; amount_rp: number; as_of: string }[]; monthly_rp: number }

const SECTIONS: { key: Section; icon: string; name: string; hint: string }[] = [
  { key: 'kontakt', icon: '📞', name: 'Wichtige Kontakte', hint: 'Wen anrufen?' },
  { key: 'gesundheit', icon: '🩺', name: 'Gesundheit', hint: 'Was das Spital wissen muss.' },
  { key: 'leistung', icon: '💶', name: 'Was im Ernstfall bezahlt wird', hint: 'Kommt nur auf Antrag, darum überall melden.' },
  { key: 'ort', icon: '🔑', name: 'Wo liegt was?', hint: 'Testament, Schlüssel, Tresor. Keine Passwörter eintragen, nur wo man sie findet.' },
  { key: 'wunsch', icon: '🕊️', name: 'Wünsche', hint: 'Zum Beispiel Organspende oder Abschied.' },
]
const Open = ({ url }: { url: string | null }) => (url ? <a className="btn" href={url} target="_blank" rel="noreferrer">📄 Dokument</a> : null)
const Call = ({ phone }: { phone: string }) => (phone ? <a className="btn" href={`tel:${phone.replace(/[^\d+]/g, '')}`}>📞 {phone}</a> : null)

function Form({ start, onSave, onClose }: { start: Partial<Item> & { section: Section }; onSave: (b: object) => Promise<unknown>; onClose: () => void }) {
  const docs = useApi<{ docs: Doc[] }>('docs'), [msg, setMsg] = useState(''), [busy, setBusy] = useState(false)
  const label = (d: Doc) => `${d.title} (Nr. ${d.id})`
  const list = docs.data?.docs.filter((d) => !d.old || d.id === start.doc_id) ?? []
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const f = new FormData(e.currentTarget), get = (k: string) => String(f.get(k) ?? '').trim(), picked = get('doc')
    const doc = picked ? Number(picked.match(/\(Nr\. (\d+)\)$/)?.[1]) : docs.data ? null : start.doc_id ?? null
    if (picked && !doc) return setMsg('⚠ Bitte ein Dokument aus der Liste wählen oder das Feld leeren.')
    setBusy(true)
    onSave({ section: start.section, slot: start.slot ?? '', person: get('person'), title: get('title'), text: get('text'), phone: get('phone'), doc_id: doc }).then(onClose, (x: Error) => { setMsg(`⚠ ${x.message}`); setBusy(false) })
  }
  return (
    <form className="grid form" onSubmit={submit}>
      <label>Titel<input name="title" required maxLength={120} defaultValue={start.title} /></label>
      <label>Für wen?<select name="person" defaultValue={start.person ?? ''}><option value="">Alle</option>{people().map((p) => <option key={p}>{p}</option>)}</select></label>
      <label className="wide">Angaben<textarea name="text" rows={3} maxLength={1500} defaultValue={start.text} /></label>
      <label>Telefon<input name="phone" type="tel" maxLength={40} pattern="[0-9+ \(\)\/]*" defaultValue={start.phone} /></label>
      <label>Dokument aus Paperless<input key={docs.data ? 'da' : 'lädt'} name="doc" list="notfalldocs" placeholder={docs.data ? 'Titel tippen' : docs.error ? 'Gerade nicht erreichbar' : 'Lädt …'} disabled={!docs.data} defaultValue={list.filter((d) => d.id === start.doc_id).map(label)[0] ?? ''} /></label>
      <datalist id="notfalldocs">{list.map((d) => <option key={d.id} value={label(d)} />)}</datalist>
      <div className="actions"><button className="primary" disabled={busy}>Speichern</button><button type="button" onClick={onClose}>Abbrechen</button></div>
      {msg && <p role="alert" className="error">{msg}</p>}
    </form>
  )
}

function Entry({ i, reload }: { i: Item; reload: () => void }) {
  const [edit, setEdit] = useState(false), [msg, setMsg] = useState('')
  return (
    <li className="sub">
      <div className="subhead"><div><b>{i.title}</b>{i.person && !i.title.includes(i.person) && <small>{i.person}</small>}{i.text && <p className="pre">{i.text}</p>}</div></div>
      <div className="subactions"><Call phone={i.phone} /><Open url={i.doc_url} /><button aria-expanded={edit} onClick={() => setEdit(!edit)}>{edit ? 'Schliessen' : 'Ändern'}</button>
        {edit && <button className="danger" onClick={() => confirm(`«${i.title}» löschen?`) && void api(`emergency/${i.id}`, 'DELETE').then(reload, (e: Error) => setMsg(`⚠ ${e.message}`))}>Löschen</button>}</div>
      {edit && <Form start={i} onClose={() => setEdit(false)} onSave={(b) => api(`emergency/${i.id}`, 'PUT', b).then(reload)} />}
      {msg && <p role="alert" className="error">{msg}</p>}
    </li>
  )
}

function Missing({ g, reload }: { g: Gap; reload: () => void }) {
  const [open, setOpen] = useState(false)
  return (
    <li className="sub">
      <div className="subhead"><div><b>{g.title}{g.person && ` · ${g.person}`}</b><small>{g.why}</small></div></div>
      <div className="subactions"><button aria-expanded={open} onClick={() => setOpen(!open)}>{open ? 'Schliessen' : 'Eintragen'}</button></div>
      {open && <Form start={{ section: g.section, slot: g.slot, person: g.person, title: g.title }} onClose={() => setOpen(false)} onSave={(b) => api('emergency', 'POST', b).then(reload)} />}
    </li>
  )
}

const Posts = ({ icon, name, rows }: { icon: string; name: string; rows: Post[] }) => !rows.length ? null : (
  <section className="card"><h2>{icon} {name}</h2>
    <ul className="plain">{rows.map((r) => <li key={r.id} className="sub">
      <div className="subhead"><div><b>{r.name}</b><small>{r.open_rp !== undefined && `Noch offen ${chf(r.open_rp)} · `}{chf(r.amount_rp)} {INTERVALS[r.interval]}</small>{r.note && <small>{r.note}</small>}</div></div>
      {r.doc_url && <div className="subactions"><Open url={r.doc_url} /></div>}</li>)}</ul></section>)

/** Was die Familie braucht, wenn jemandem etwas passiert. Als PDF auch ohne Server brauchbar. */
export function Emergency() {
  const { data, error, reload } = useApi<Folder>('emergency')
  const [add, setAdd] = useState<Section | null>(null)
  if (error && !data) return <div className="notice warn" role="alert"><p>⚠ {error}</p><button onClick={reload}>Nochmals versuchen</button></div>
  if (!data) return <p className="muted">Lädt …</p>
  const gaps = data.missing
  return (
    <>
      <div className="hero finder"><div className="grow"><h2>Falls etwas passiert</h2>
        <p className="small">Druckt das PDF aus und speichert es auf beiden Handys. Fällt der Server zu Hause aus, bleibt nur das.</p></div>
        <a className="btn folderpdf" href="/api/emergency/pdf" target="_blank" rel="noreferrer">📄 Mappe als PDF</a></div>
      <section className="card"><h2>🚨 Notruf</h2>
        <div className="calls">{data.numbers.map((n) => <a key={n.number} className="btn" href={`tel:${n.number}`}><b>{n.number}</b><span>{n.name}</span></a>)}</div>
        {data.steps.map((s) => <details key={s.title}><summary>{s.title}</summary><ol className="firststeps">{s.steps.map((x) => <li key={x}>{x}</li>)}</ol></details>)}</section>
      {gaps.length > 0 && <section className="card"><h2>🧩 Das fehlt noch</h2>
        <p className="muted small">{data.slots - gaps.length} von {data.slots} Angaben sind da.</p>
        <details><summary>{gaps.length} {gaps.length === 1 ? 'Lücke' : 'Lücken'} ansehen</summary><ul className="plain">{gaps.map((g) => <Missing key={g.slot} g={g} reload={reload} />)}</ul></details></section>}
      {SECTIONS.map((s) => {
        const rows = data.items.filter((i) => i.section === s.key)
        return <section key={s.key} className="card">
          <div className="title"><h2>{s.icon} {s.name}</h2><button aria-expanded={add === s.key} onClick={() => setAdd(add === s.key ? null : s.key)}>{add === s.key ? 'Schliessen' : '+ Neu'}</button></div>
          <p className="muted small">{s.hint}</p>
          {add === s.key && <Form start={{ section: s.key }} onClose={() => setAdd(null)} onSave={(b) => api('emergency', 'POST', b).then(reload)} />}
          {rows.length ? <ul className="plain">{rows.map((i) => <Entry key={i.id} i={i} reload={reload} />)}</ul> : <p>Noch nichts eingetragen.</p>}</section>
      })}
      <Posts icon="🛡️" name="Versicherungen" rows={data.insurances} />
      <Posts icon="🏠" name="Schulden" rows={data.loans} />
      <Posts icon="🚗" name="Leasing" rows={data.leasing} />
      <section className="card"><h2>🏦 Konten und laufende Kosten</h2>
        <ul className="plain">{data.accounts.map((a) => <li key={a.name}><span>{a.name}<small className="block">{a.kind === 'card' ? 'offen, ' : ''}Stand {day(a.as_of)}</small></span><b>{chf(a.amount_rp)}</b></li>)}
          <li><span>Fixkosten pro Monat im Schnitt</span><b>{chf0(data.monthly_rp)}</b></li></ul>
        <p className="muted small">Versicherungen, Schulden, Leasing und Konten kommen automatisch aus dem Tool.</p></section>
    </>
  )
}
