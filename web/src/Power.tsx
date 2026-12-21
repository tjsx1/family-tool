import { chf0, monthName, useApi } from './lib'

type PowerData = { start: string; end: string; used_kwh: number; per_day_kwh: number; total_kwh: number; complete: boolean
  estimate_rp: number; paid_month: string; new_tariff: boolean; months: { month: string; kwh: number }[] }
const kwh = (n: number) => `${chf0(n * 100)} kWh`

/** Stromzähler aus Home Assistant und was die nächste Rechnung etwa kostet. */
export function Power() {
  const { data: d, error } = useApi<PowerData | null>('power')
  if (error) return <section className="card"><h2>⚡ Strom</h2><p className="muted small">{error}</p></section>
  if (!d) return null
  const max = Math.max(1, ...d.months.map((m) => m.kwh))
  return (
    <section className="card">
      <div className="title"><h2>⚡ Strom</h2><b className="num">nächste Rechnung ca. {chf0(d.estimate_rp)}</b></div>
      <p className="muted small">{monthName(d.start)} bis {monthName(d.end)}, zahlbar etwa im {monthName(d.paid_month)}. Bisher {kwh(d.used_kwh)}, am Ende rund {kwh(d.total_kwh)} bei {d.per_day_kwh} kWh pro Tag.</p>
      <ul className="plain">{d.months.map((m) => (
        <li key={m.month} className="sub"><div className="subhead"><div>{monthName(m.month)}</div><b className="num">{kwh(m.kwh)}</b></div>
          <div className="track"><i className="fill" style={{ width: `${(m.kwh / max) * 100}%` }} /></div></li>))}</ul>
      <p className="muted small">Zähler aus Home Assistant, geschätzt mit dem Tarif aus der Datei .env.{d.new_tariff && ' Ab Januar gilt ein neuer Tarif, der hier noch fehlt.'}{!d.complete && ' Der Anfang der Periode fehlt in den Daten, die Rechnung wird also höher.'}</p>
    </section>
  )
}
