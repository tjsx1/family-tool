import { useState } from 'react'
import { catLook, Chip } from './icons'
import { chf, chf0, day, monthName, useApi } from './lib'

type Item = { date: string; text: string; account: string; amount_rp: number }
type Group = { name: string; cat: string | null; avg_rp: number; before_rp: number | null; big_rp: number; count: number; items: Item[] }
type Report = { first: string; last: string; months: number; cards: string[]; until: string | null; total_rp: number; avg_rp: number; before_rp: number | null; limit_rp: number | null
  categories: Group[]; shops: Group[]; small: { count: number; avg_rp: number }; big: Item[] }

const PERIODS: [number, string][] = [[0, 'Dieser Monat'], [3, '3 Monate'], [12, '12 Monate']]
const list = (items: Item[]) => <ul className="plain">{items.map((x, i) => <li key={i}><span>{x.text}<small>{day(x.date)} · {x.account}</small></span><span className={x.amount_rp < 0 ? 'num plusnum' : 'num'}>{x.amount_rp < 0 ? '+' : ''}{chf(Math.abs(x.amount_rp))}</span></li>)}</ul>

/** Wohin das Geld auf den Kreditkarten geht. */
export function Eaters() {
  const [months, setMonths] = useState(3), [card, setCard] = useState('')
  const { data: d, error } = useApi<Report>(`eaters?months=${months}&card=${encodeURIComponent(card)}`)
  if (error) return <p className="error" role="alert">{error}</p>
  if (!d) return <p className="muted">Lädt …</p>
  const over = d.limit_rp === null ? null : d.avg_rp - d.limit_rp
  const trend = (g: { avg_rp: number; before_rp: number | null }) => {
    if (g.before_rp === null) return null
    const x = g.avg_rp - g.before_rp
    return Math.abs(x) < 1000 ? 'etwa gleich wie davor' : <span className={x > 0 ? 'over' : 'plusnum'}>{x > 0 ? '▲' : '▼'} {chf0(Math.abs(x))} {x > 0 ? 'mehr' : 'weniger'} als davor</span>
  }
  const bars = (groups: Group[], note: (g: Group) => React.ReactNode) => {
    const max = Math.max(1, ...groups.map((g) => g.avg_rp))
    return <div className="catbars">{groups.map((g) => { const look = catLook(g.cat); return (
      <details key={g.name} className="catline">
        <summary>
          <span className="catname"><Chip look={look} /><span>{g.name}<small>{note(g)}</small></span></span>
          <span className="track"><i className="fill" style={{ width: `${(Math.max(0, g.avg_rp) / max) * 100}%`, '--h': look.hue } as React.CSSProperties} /></span>
          <b className="num">{chf0(g.avg_rp)}</b>
        </summary>
        {list(g.items)}
      </details>) })}</div>
  }
  const per = months ? 'pro Monat' : 'bis jetzt'
  return (
    <>
      <div className="bar">
        <div className="seg" role="group" aria-label="Zeitraum">{PERIODS.map(([n, label]) => <button key={n} className={n === months ? 'primary' : ''} aria-pressed={n === months} onClick={() => setMonths(n)}>{label}</button>)}</div>
        <select aria-label="Kreditkarte" value={card} onChange={(e) => setCard(e.target.value)}><option value="">Alle Karten</option>{d.cards.map((c) => <option key={c}>{c}</option>)}</select>
      </div>
      <section className="bigtiles">
        <div className={`tile main ${over === null ? 'violet' : over > 0 ? 'minus' : 'plus'}`}><span>💳 {months ? `Schnitt ${monthName(d.first)} bis ${monthName(d.last)}` : monthName(d.first)}</span><b>CHF {chf0(d.avg_rp)}</b>
          <small>{per}{over !== null && `, ${chf0(Math.abs(over))} ${over > 0 ? 'über' : 'unter'} der Limite von ${chf0(d.limit_rp!)}`}{!months && d.until && `, Buchungen bis ${day(d.until)}`}</small></div>
        <div className="tile main violet"><span>🐜 Kleinvieh bis 20 Franken</span><b>CHF {chf0(d.small.avg_rp)}</b><small>{d.small.count} Käufe {per}</small></div>
      </section>
      {d.categories.length === 0 && <p className="notice">In diesem Zeitraum gibt es keine Kartenkäufe.</p>}
      {d.categories.length > 0 && <section className="card"><h2>🔥 Wofür geht das Geld weg?</h2>
        <p className="muted small">Franken {per}. {d.before_rp !== null && `Verglichen mit den ${d.months} Monaten davor (${chf0(d.before_rp)} pro Monat). `}Tippe auf eine Zeile für die Käufe.</p>
        {bars(d.categories, (g) => <>{trend(g)}{g.big_rp > 0 && <span className="dimline">davon {chf0(g.big_rp / d.months)} aus Einzelkäufen ab 300</span>}</>)}</section>}
      {d.shops.length > 0 && <section className="card"><h2>🏪 Wo gebt ihr am meisten aus?</h2>
        <p className="muted small">Franken {per}, nur Geschäfte mit mehreren Käufen. Filialen einer Kette sind zusammengezählt.</p>
        {bars(d.shops, (g) => <>{g.count} Käufe, im Schnitt {chf0(g.items.reduce((a, x) => a + x.amount_rp, 0) / Math.max(1, g.count))}<span className="dimline">{trend(g)}</span></>)}</section>}
      {d.big.length > 0 && <section className="card"><h2>🐘 Grosse einzelne Käufe</h2><p className="muted small">Ab 300 Franken, voller Betrag.</p>{list(d.big)}</section>}
      <p className="muted small">Nur Kreditkarten, samt Abos. Überweisungen per TWINT zwischen euch und die bezahlten Kartenrechnungen zählen nicht. Stimmt eine Kategorie nicht, ändere sie unter <a href="#buchungen">Buchungen</a>.</p>
    </>
  )
}
