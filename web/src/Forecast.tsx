import { useEffect } from 'react'
import { PlanLines } from './Plan'
import { chf0, monthName, useApi, type ForecastData } from './lib'

export function Forecast({ tick }: { tick: number }) {
  const { data: d, reload } = useApi<ForecastData>('forecast')
  useEffect(() => { if (tick) reload() }, [tick, reload])
  if (!d || !d.fixed_rp) return null
  const max = Math.max(...d.months.map((m) => m.fixed_rp))
  const left = d.variable_month_rp === null ? null : d.income_rp - d.fixed_rp - d.variable_month_rp * 12
  return (
    <section className="card">
      <h2>🔮 Prognose für 12 Monate</h2>
      <p className="muted small">Fixkosten und Abos in dem Monat, in dem sie wirklich bezahlt werden. Tippe auf einen Monat, dann siehst du alles, was anfällt, samt Löhnen.</p>
      {d.months.map((m) => (
        <details key={m.month} className="fc">
          <summary><span>{monthName(m.month)}</span><span className="track"><i className="fill" style={{ width: `${(m.fixed_rp / max) * 100}%` }} /></span><b className="num">{chf0(m.fixed_rp)}</b></summary>
          <PlanLines m={m} d={d} />
        </details>
      ))}
      <ul className="plain">
        <li><span>Einnahmen, geschätzt<small>{d.income_exact ? 'erfasste Löhne samt Zulagen und 13. Monatslohn' : d.based_on ? `wie in den letzten ${d.based_on} Monaten` : 'aus den erfassten Löhnen'}</small></span><b className="num plusnum">+{chf0(d.income_rp)}</b></li>
        <li><span>Fixkosten & Abos</span><b className="num">−{chf0(d.fixed_rp)}</b></li>
        {d.variable_month_rp !== null && d.card_limit_rp === null && <li><span>Variable Ausgaben, geschätzt<small>Schnitt der letzten {d.based_on} Monate: {chf0(d.variable_month_rp)} pro Monat</small></span><b className="num">−{chf0(d.variable_month_rp * 12)}</b></li>}
        {d.variable_month_rp !== null && d.card_limit_rp !== null && <>
          <li><span>💳 Kreditkarten, nach eurer Limite<small>{chf0(d.card_limit_rp)} pro Monat, davon {chf0(d.card_limit_rp - d.variable_month_rp)} Abos, die schon in den Fixkosten sind. Bisher ohne Abos: {chf0(d.card_before_rp!)}</small></span><b className="num">−{chf0(d.variable_month_rp * 12)}</b></li></>}
        {left !== null && <li className="sum"><b>{left < 0 ? 'Es fehlen' : 'Es bleiben'} voraussichtlich</b><b className={left < 0 ? 'num over' : 'num plusnum'}>{chf0(Math.abs(left))}</b></li>}
      </ul>
    </section>
  )
}
