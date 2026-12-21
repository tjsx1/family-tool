import { useState, type FormEvent } from 'react'
import { api, chf, chf0, day, monthName, parseChf, thisMonth, useApi, type CardLimit, type Summary } from './lib'

/** Übersicht: wie viel von der Monatslimite jeder Karte ist weg? */
export function CardLimits({ cards }: { cards: Summary['cards'] }) {
  if (!cards.length) return null
  return (
    <section className="card">
      <h2>💳 Kreditkarten</h2>
      <ul className="plain">{cards.map((c) => { const left = c.limit_rp - (c.spent_rp ?? 0); return (
        <li key={c.id} className="sub"><div className="subhead"><div><b>{c.name}</b>
          <small>{c.spent_rp === null ? <>Limite {chf0(c.limit_rp)}. Noch keine Abrechnung importiert, <a href="#import">hochladen</a></>
            : `${chf0(c.spent_rp)} von ${chf0(c.limit_rp)}${c.until ? `, Stand ${day(c.until)}` : ''}`}</small></div>
          {c.spent_rp !== null && <b className={left < 0 ? 'num over' : 'num plusnum'}>{left < 0 ? `⚠ ${chf0(-left)} darüber` : `${chf0(left)} frei`}</b>}</div>
          {c.spent_rp !== null && <div className="track"><i className={left < 0 ? 'fill bad' : 'fill'} style={{ width: `${Math.max(0, Math.min(100, (c.spent_rp / Math.max(1, c.limit_rp)) * 100))}%` }} /></div>}</li>) })}</ul>
      <p className="muted small">Zählt alles auf der Karte, auch Abos und TWINT.</p>
    </section>
  )
}

/** Budgets: Limite pro Karte festlegen. */
export function CardEditor() {
  const { data, reload } = useApi<CardLimit[]>('cards')
  const [msg, setMsg] = useState('')
  const save = (e: FormEvent<HTMLFormElement>, card?: CardLimit) => {
    e.preventDefault()
    const form = e.currentTarget, f = new FormData(form)
    const name = card?.name ?? String(f.get('name')).trim(), limit = parseChf(String(f.get('limit')))
    if (!name || limit === null || limit < 0) return setMsg('⚠ Bitte Name und Limite angeben, z. B. 1500')
    api('cards', 'PUT', { name, limit_rp: limit, from_month: card?.from_month ?? thisMonth() })
      .then(() => { setMsg(`${name} gespeichert`); if (!card) form.reset(); reload() }, (x: Error) => setMsg(`⚠ ${x.message}`))
  }
  const remove = (c: CardLimit) => confirm(`Limite für «${c.name}» löschen?`) && void api(`cards/${c.id}`, 'DELETE').then(reload, (x: Error) => setMsg(`⚠ ${x.message}`))
  return (
    <section className="card">
      <h2>💳 Limite pro Kreditkarte und Monat</h2>
      <p className="muted small">Gilt auch für die Prognose. Der Name muss gleich sein wie beim Import der Karte.</p>
      {data?.map((c) => (
        <form key={`${c.id}-${c.limit_rp}`} className="bar" onSubmit={(e) => save(e, c)}><span className="grow"><b>{c.name}</b> <small className="muted">ab {monthName(c.from_month)}</small></span>
          <input className="amt" name="limit" inputMode="decimal" aria-label={`Limite ${c.name}`} defaultValue={chf(c.limit_rp)} /><button>Speichern</button>
          <button type="button" className="icon" aria-label={`Limite ${c.name} löschen`} onClick={() => remove(c)}>×</button></form>))}
      <form className="bar" onSubmit={(e) => save(e)}><input name="name" maxLength={60} aria-label="Neue Karte" placeholder="Weitere Karte" /><input className="amt" name="limit" inputMode="decimal" aria-label="Limite" placeholder="1500" /><button>Hinzufügen</button></form>
      <p role="status" className="status">{msg}</p>
    </section>
  )
}
