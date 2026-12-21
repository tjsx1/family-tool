import { addMonths, chf, chf0, INTERVALS, monthName, type ForecastData, type PlanMonth } from './lib'

const signed = (n: number) => `${n < 0 ? '−' : '+'}${chf0(Math.abs(n))}`
const cls = (n: number) => `num ${n < 0 ? 'over' : 'plusnum'}`

/** Alles, was in einem künftigen Monat anfällt: Löhne, Rechnungen, Karten und was am Ende bleibt. */
export function PlanLines({ m, d }: { m: PlanMonth; d: ForecastData }) {
  const bills = m.monthly.filter((x) => !x.sub), subs = m.monthly.filter((x) => x.sub)
  const line = (name: string, rp: number, small?: string) => <li key={name}><span>{name}{small && <small>{small}</small>}</span><span className="num">{chf(rp)}</span></li>
  return (
    <div className="plan">
      <h3><span>💰 Löhne & Einnahmen</span><b className="num plusnum">+{chf0(m.income_rp)}</b></h3>
      <ul className="plain">{m.incomes.map((i) => line(i.person ? `Lohn ${i.person}` : i.name, i.amount_rp, [i.person && i.name, i.pensum !== null && `${i.pensum}%`, i.extra && 'mit 13. Monatslohn'].filter(Boolean).join(' · ')))}</ul>
      {m.special.length > 0 && <><h3><span>📌 Nicht jeden Monat</span><b className="num">−{chf0(m.special.reduce((a, x) => a + x.amount_rp, 0))}</b></h3>
        <ul className="plain">{m.special.map((x) => line(x.name, x.amount_rp, INTERVALS[x.interval]))}</ul></>}
      <h3><span>🔁 Jeden Monat</span><b className="num">−{chf0(m.regular_rp)}</b></h3>
      <ul className="plain">{bills.map((x) => line(x.name, x.amount_rp))}</ul>
      {subs.length > 0 && <details><summary>Abos ({subs.length}) <b className="num">{chf(subs.reduce((a, x) => a + x.amount_rp, 0))}</b></summary><ul className="plain">{subs.map((x) => line(x.name, x.amount_rp))}</ul></details>}
      {d.variable_month_rp !== null && <><h3><span>🛍️ Alltag, geschätzt</span><b className="num">−{chf0(d.variable_month_rp)}</b></h3>
        <ul className="plain">{d.card_limit_rp === null ? line('Variable Ausgaben', d.variable_month_rp, `Schnitt der letzten ${d.based_on} Monate`)
          : line('Kreditkarten nach eurer Limite', d.variable_month_rp, `${chf0(d.card_limit_rp)} minus Abos, die oben schon zählen`)}</ul></>}
      <ul className="plain total">
        <li className="sum"><b>{monthName(m.month)} allein</b><b className={cls(m.result_rp)}>{signed(m.result_rp)}</b></li>
        {m.start_rp !== null && <li><span>Stand Ende Vormonat<small>Kartenrechnung vom 10. {monthName(m.month)} schon abgezogen</small></span><span className={cls(m.start_rp)}>{signed(m.start_rp)}</span></li>}
        {m.end_rp !== null && m.bill_rp !== m.later_rp && <>
          {m.later_rp > 0 && <li><span>Karteneinkäufe dieses Monats<small>oben abgezogen, aber erst mit einer späteren Rechnung fällig</small></span><span className="num">{signed(m.later_rp)}</span></li>}
          <li><span>💳 Kartenrechnungen<small>fällig am 10. {monthName(addMonths(m.month, 1))}</small></span><span className="num">{signed(-m.bill_rp)}</span></li></>}
        {m.end_rp !== null && <li className="sum"><b>Stand Ende {monthName(m.month)}</b><b className={cls(m.end_rp)}>{signed(m.end_rp)}</b></li>}
      </ul>
    </div>
  )
}
