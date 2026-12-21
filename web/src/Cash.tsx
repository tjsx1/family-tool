import { useState, type FormEvent } from 'react'
import { api, chf, chf0, day, monthName, parseChf } from './lib'

type Line = { name: string; amount_rp: number }
type Account = Line & { id: number; kind: 'bank' | 'card'; as_of: string; due: { date: string; month: string; amount_rp: number }[] }
type Open = Line & { person: string; day: number | null; account: string }
export type CashData = { month: string; accounts: Account[]; income: Open[]; expense: Open[]; total_rp: number; card_rest_rp: number
  done: (Line & { person: string; kind: 'income' | 'expense'; date: string; account: string })[] }
export const nextMonth = (m: string) => { const [y, n] = m.split('-').map(Number); return n === 12 ? `${y + 1}-01` : `${y}-${String(n + 1).padStart(2, '0')}` }
const sum = (l: Line[]) => l.reduce((a, x) => a + x.amount_rp, 0)

const money = (n: number) => `${n < 0 ? '−' : ''}CHF ${chf0(Math.abs(n))}`
/** Die zwei wichtigsten Zahlen jedes Monats. */
export function BigTiles({ month, end, endNote, result, resultNote }: { month: string; end: number | null; endNote: string; result: number; resultNote: string }) {
  return (
    <section className="bigtiles" aria-label="Saldo und Monatsergebnis">
      {end !== null && <div className={`tile main ${end < 0 ? 'minus' : 'plus'}`}><span>🏦 Saldo Ende {monthName(month)}</span><b>{money(end)}</b><small>{endNote}</small></div>}
      <div className={`tile main ${result < 0 ? 'minus' : 'plus'}`}><span>📆 {monthName(month)} wirft ab</span><b>{result >= 0 && '+'}{money(result)}</b><small>{resultNote}</small></div>
    </section>
  )
}

/** Was Ende Monat wirklich auf den Konten bleibt. Nur für den laufenden Monat. */
export function Cash({ d, reload }: { d: CashData; reload: () => void }) {
  const [edit, setEdit] = useState(false), [msg, setMsg] = useState('')
  const of = (k: Account['kind']) => d.accounts.filter((a) => a.kind === k)
  const save = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const f = new FormData(e.currentTarget), jobs: Promise<unknown>[] = []
    for (const a of d.accounts) {
      const v = parseChf(String(f.get(`a${a.id}`)))
      if (v === null) return setMsg(`⚠ ${a.name}: bitte eine Zahl eingeben`)
      jobs.push(api('balances', 'PUT', { name: a.name, kind: a.kind, amount_rp: v }))
    }
    const name = String(f.get('name')).trim(), v = parseChf(String(f.get('new')))
    if (name && v === null) return setMsg('⚠ Neues Konto: bitte einen Stand eingeben')
    if (name) jobs.push(api('balances', 'PUT', { name, kind: f.get('kind'), amount_rp: v }))
    Promise.all(jobs).then(() => { setEdit(false); setMsg(''); reload() }, (x: Error) => setMsg(`⚠ ${x.message}`))
  }
  const incoming = sum(d.income), out = sum(d.expense)
  const now = sum(of('bank'))
  const row = (key: string, name: string, note: string, rp: number) => (
    <li key={key}><span>{name}{note && <small>{note}</small>}</span><span className="num">{rp < 0 ? '−' : '+'}{chf(Math.abs(rp))}</span></li>)
  const bills = of('card').flatMap((a) => a.due.map((p) => ({ ...p, name: a.name }))).sort((a, b) => a.date.localeCompare(b.date))
  const later = bills.filter((x) => x.month > d.month)
  const bill = (x: typeof bills[number]) => row(`c${x.name}${x.date}`, `💳 ${x.name}`, `fällig am ${day(x.date)}`, -x.amount_rp)
  const total = (name: string, rp: number) => <li className="sum"><b>{name}</b><b className={rp < 0 ? 'num over' : 'num'}>{rp < 0 ? '−' : ''}{chf(Math.abs(rp))}</b></li>
  return (
    <section className="card">
      <h2>🏦 Saldo Ende {monthName(d.month)}</h2>
      {!d.accounts.length && <p className="muted small">Trage die Kontostände und die offenen Kartenbeträge ein, dann siehst du, was wirklich bleibt.</p>}
      {d.accounts.length > 0 && !edit && <>
        <ul className="plain">
          {of('bank').map((a) => row(`b${a.id}`, a.name, `Stand ${day(a.as_of)}`, a.amount_rp))}
          {total('Jetzt auf den Konten', now)}
          {incoming > 0 && row('in', '🔮 Prognose, Einnahmen', '', incoming)}
          {out > 0 && row('out', '🔮 Prognose, Ausgaben', '', -out)}
          {bills.filter((x) => x.month <= d.month).map(bill)}
          {d.card_rest_rp > 0 && row('rest', '💳 Weitere Karteneinkäufe bis zum 15.', 'geschätzt, bis zur Limite', -d.card_rest_rp)}
          {total(`Saldo Ende ${monthName(d.month)}`, d.total_rp)}
        </ul>
        {later.length > 0 && <><p className="muted small">Zählt erst im Saldo vom {monthName(nextMonth(d.month))}:</p><ul className="plain">{later.map(bill)}</ul></>}
        <p className="muted small">Stände vom {day(d.accounts.map((a) => a.as_of).sort()[0])}. Lade nach einem neuen Kontostand auch den Kontoauszug hoch, sonst zählen schon bezahlte Posten nochmals.</p></>}
      <p><a href={`#uebersicht/${nextMonth(d.month)}`}>🗓️ Was fällt im nächsten Monat an?</a></p>
      {!edit && <button onClick={() => setEdit(true)}>✏️ Kontostände {d.accounts.length ? 'aktualisieren' : 'eintragen'}</button>}
      {edit && <form onSubmit={save}>
        {d.accounts.map((a) => <label key={a.id} className="bar"><span className="grow">{a.name}{a.kind === 'card' && ' (offen)'}</span><input className="amt" name={`a${a.id}`} inputMode="text" defaultValue={chf(a.amount_rp)} /></label>)}
        <div className="bar"><input name="name" maxLength={60} aria-label="Neues Konto" placeholder="Weiteres Konto" /><select name="kind" aria-label="Art"><option value="bank">Konto</option><option value="card">Kreditkarte</option></select><input className="amt" name="new" aria-label="Stand" placeholder="0.00" /></div>
        <div className="bar"><button>Speichern</button><button type="button" onClick={() => setEdit(false)}>Abbrechen</button></div></form>}
      <p role="status" className="status">{msg}</p>
    </section>
  )
}
