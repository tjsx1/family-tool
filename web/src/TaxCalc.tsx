import { useState, type FormEvent } from 'react'
import { api, chf, chf0, home, useApi } from './lib'

type Inputs = Record<string, number>
export type TaxYear = { year: number; state_rp: number; federal_rp: number; total_rp: number; taxable_lu: number; taxable_ch: number; per_1000_rp: number; booked_rp: number
  parts: { name: string; amount_rp: number }[]; lines: { name: string; lu: number | null; ch: number | null }[]; units: { canton: string; commune: string }
  flat_upkeep: boolean; upkeep_booked: number; rules_year: number; inputs: Inputs; sim_total_rp?: number; sim_state_rp?: number }
type Ipv = { income: number; limit: number; amount_rp: number }
export type TaxCalcData = { years: TaxYear[]; ipv?: { now: Ipv; sim: Ipv } }

const fields = ([a, b] = home().adults): [string, string, string?][] => [
  ['upkeep', '🏠 Unterhalt Haus, zusätzlich', 'Geplant oder nicht auf dem Konto. Bestätigte Zahlungen aus der Liste «Hausunterhalt» kommen dazu. Ist die Pauschale von 20% höher, gilt sie'],
  ['rental', 'Eigenmietwert', 'bis und mit 2028 steuerbar'], ['interest', 'Schuldzinsen'],
  ['pillar_1', `Säule 3a ${a}`], ['pillar_2', `Säule 3a ${b}`], ['childcare', 'Kita oder Tagesfamilie', 'Kosten im Jahr, die ihr selber tragt'], ['kids', 'Kinder am 31.12.'],
  ['days_2', `Arbeitstage ${b} vor Ort`, 'beim heutigen Pensum'], ['km_day_2', `Arbeitsweg ${b}`, 'km pro Tag, hin und zurück'],
  ['km_1', `Arbeitsweg ${a}`, 'km im Jahr bei vollem Pensum'], ['meals_1', `Verpflegung ${a}`], ['other_income', 'Weitere Einkünfte'],
  ['prepaid', 'Schon vorausbezahlt', 'Staat und Gemeinde für dieses Jahr, samt Gutschriften'],
  ['wealth', 'Reinvermögen', 'vor den Freibeträgen, nur für die Prämienverbilligung'],
]
const fr = (n: number | null) => (n === null ? '–' : `${n < 0 ? '−' : ''}${chf0(Math.abs(n) * 100)}`)

/** Vom Einkommen über die Abzüge zum steuerbaren Einkommen (Kanton): jeder Balken beginnt, wo der vorherige aufhört. */
function Flow({ y }: { y: TaxYear }) {
  const inc = y.lines.filter((l) => (l.lu ?? 0) > 0), ded = y.lines.filter((l) => (l.lu ?? 0) < 0), total = inc.reduce((n, l) => n + l.lu!, 0)
  const pct = (n: number) => `${(100 * n) / total}%`
  let at = 0
  const bar = (name: string, value: number, from: number, kind: string) => (
    <li key={name} title={`${name}: ${fr(value)}`}><span>{name}</span><div className="lane" aria-hidden="true"><i className={kind} style={{ left: pct(from), width: pct(Math.abs(value)) }} /></div><span className="num">{fr(value)}</span></li>)
  return (
    <>
      <div className="legend"><span><i className="sw s1" />Einkommen</span><span><i className="sw s2" />Abzug</span></div>
      <ul className="flow">
        {inc.map((l) => { const from = at; at += l.lu!; return bar(l.name, l.lu!, from, 's1') })}
        {ded.map((l) => { at += l.lu!; return bar(l.name, l.lu!, at, 's2') })}
        <li className="sum"><b>Steuerbares Einkommen</b><div className="lane" aria-hidden="true"><i className="s1" style={{ left: 0, width: pct(y.taxable_lu) }} /></div><b className="num">{fr(y.taxable_lu)}</b></li>
      </ul>
    </>)
}

/** Steuern für das laufende und das nächste Jahr, gerechnet aus Löhnen, Pensum und den Angaben unten. */
export function TaxCalc() {
  const { data, error, reload } = useApi<TaxCalcData>('taxcalc')
  const [pick, setPick] = useState<number | null>(null), [msg, setMsg] = useState('')
  if (error) return <p className="error" role="alert">{error}</p>
  if (!data) return <p className="muted">Lädt …</p>
  if (!data.years.length) return null
  const y = data.years.find((x) => x.year === pick) ?? data.years[0], paid = y.inputs.prepaid * 100, rest = y.state_rp - paid
  const save = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const f = new FormData(e.currentTarget), body: Inputs = {}
    for (const [k, name] of fields()) {
      const v = String(f.get(k)).replace(/['’\s]/g, '')
      if (!/^\d+$/.test(v)) return setMsg(`⚠ ${name}: bitte eine ganze Zahl eingeben`)
      body[k] = +v
    }
    api(`taxcalc/${y.year}`, 'PUT', body).then(() => { setMsg('Gespeichert. Die Prognose rechnet schon damit.'); reload() }, (x: Error) => setMsg(`⚠ ${x.message}`))
  }
  return (
    <>
      <div className="bar" role="group" aria-label="Jahr">{data.years.map((x) => <button key={x.year} className={x === y ? 'primary' : ''} aria-pressed={x === y} onClick={() => { setPick(x.year); setMsg('') }}>{x.year}</button>)}</div>
      <div className="bigtiles">
        <div className="tile main violet"><span>Steuern für das Jahr {y.year}</span><b>CHF {chf0(y.total_rp)}</b><small>geschätzt, rund {chf0(y.total_rp / 12)} pro Monat</small></div>
        {paid > 0 && <div className={`tile main ${rest > 0 ? 'minus' : 'plus'}`}><span>{rest > 0 ? 'Staat & Gemeinde: kommt noch' : 'Staat & Gemeinde: Guthaben'}</span><b>CHF {chf0(Math.abs(rest))}</b><small>{chf0(paid)} sind schon vorausbezahlt</small></div>}
      </div>
      <section className="card">
        <h2>Wohin die Steuern gehen</h2>
        <ul className="flow">{[...y.parts].sort((p, q) => q.amount_rp - p.amount_rp).map((p) => (
          <li key={p.name} title={`${p.name}: ${chf(p.amount_rp)}`}><span>{p.name}{p.name === 'Staatssteuer' && <small>{y.units.canton} Einheiten</small>}{p.name.startsWith('Gemeinde') && <small>{y.units.commune} Einheiten</small>}{p.name.startsWith('Direkte') && <small>Rechnung im März {y.year + 1}</small>}</span>
            <div className="lane" aria-hidden="true"><i className="s1" style={{ left: 0, width: `${(100 * p.amount_rp) / y.total_rp}%` }} /></div><span className="num">{chf(p.amount_rp)}</span></li>))}</ul>
      </section>
      <div className="tip1k"><span aria-hidden="true">💡</span><p><b>1'000 Franken mehr Abzug sparen rund {chf0(y.per_1000_rp)} Franken.</b><small>Zum Beispiel mit der Säule 3a oder bestätigtem Hausunterhalt.</small></p></div>
      <section className="card">
        <h2>Vom Einkommen zum steuerbaren Einkommen</h2>
        <p className="muted small">In Franken, Kanton Luzern. Jeder Abzug schiebt den Balken nach links.</p>
        <Flow y={y} />
      <details><summary>Als Tabelle, mit Bund</summary>
        <div className="scroll"><table className="tight">
          <thead><tr><th>In Franken</th><th className="num">Kanton</th><th className="num">Bund</th></tr></thead>
          <tbody>{y.lines.map((l) => <tr key={l.name}><td>{l.name}{l.name === 'Unterhalt Haus' && y.flat_upkeep && <small>Pauschale 20%</small>}</td><td className="num">{fr(l.lu)}</td><td className="num">{fr(l.ch)}</td></tr>)}</tbody>
          <tfoot><tr><td>Steuerbares Einkommen</td><td className="num">{fr(y.taxable_lu)}</td><td className="num">{fr(y.taxable_ch)}</td></tr></tfoot>
        </table></div></details>
      </section>
      <section className="card">
      <details><summary>✏️ Angaben für {y.year} anpassen</summary>
        <form className="grid form" key={y.year} onSubmit={save}>
          {fields().map(([k, name, hint]) => <label key={k}>{name}<input name={k} inputMode="numeric" defaultValue={y.inputs[k]} />{hint && <small>{hint}</small>}</label>)}
          <button className="primary">Speichern</button>
        </form></details>
      <p role="status" className="status">{msg}</p>
      <p className="muted small">Löhne und Pensum kommen von der Seite <a href="#lohn">Löhne</a>: gebuchte Eingänge, der Rest geplant. Das ist eine Schätzung, massgebend ist die Veranlagung. Nicht drin sind Krankheitskosten über 5% des Nettoeinkommens, Spenden und Vermögenssteuer.
        {y.rules_year < y.year && ` Für ${y.year} gibt es noch keine Tarife, gerechnet ist mit ${y.rules_year}.`}</p>
      </section>
    </>
  )
}
