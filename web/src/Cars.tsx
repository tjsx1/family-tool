import { chf, chf0, INTERVALS, type Recurring } from './lib'

/** Laufende Fixkosten je Auto, aus den Posten mit ausgefülltem Feld «Auto». */
export function Cars({ items }: { items: Recurring[] }) {
  const cars = [...new Set(items.map((r) => r.car).filter(Boolean))] as string[]
  if (!cars.length) return null
  const of = (car: string) => items.filter((r) => r.car === car).sort((a, b) => b.monthly_rp - a.monthly_rp)
  const sum = (rs: Recurring[]) => rs.reduce((a, r) => a + r.monthly_rp, 0)
  return (
    <section className="card">
      <div className="title"><h2>🚗 Unsere Autos</h2><b className="num">{chf0(sum(items.filter((r) => r.car)) * 12)} pro Jahr</b></div>
      <p className="muted small">Nur Fixkosten. Laden, Parkieren und Service laufen unter Mobilität in den variablen Ausgaben.</p>
      <div className="cars">{cars.sort((a, b) => sum(of(b)) - sum(of(a))).map((car) => (
        <div key={car}><h3>{car}</h3><ul className="plain">
          {of(car).map((r) => <li key={r.id}><span>{r.doc_url ? <a href={r.doc_url} target="_blank" rel="noreferrer">{r.name}</a> : r.name}<small>{[INTERVALS[r.interval], r.note].filter(Boolean).join(' · ')}</small></span><b className="num">{chf(r.amount_rp)}</b></li>)}
          <li className="sum"><b>Pro Monat</b><b className="num">{chf(sum(of(car)))}</b></li></ul></div>))}</div>
    </section>
  )
}
