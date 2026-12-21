import { useState } from 'react'
import { Chip } from './icons'
import { api, chf, chf0, INTERVALS, MONTHS, monthName, thisMonth, useApi, type Category, type ForecastData, type Recurring } from './lib'
import { Form } from './RecurringForm'
import { nextMonth } from './Cash'
import type { TaxCalcData } from './TaxCalc'

type Step = { from_month: string; pensum: number }
const pensumAt = (r: Recurring, m: string, steps: Step[] = r.steps) => steps.reduce((p, s) => (s.from_month <= m ? s.pensum : p), r.pensum!)
/** Lohn in einem Monat, gleich gerechnet wie `planned` in app/budget.py. */
const pay = (r: Recurring, m: string, steps: Step[] = r.steps) => {
  const fix = r.allowance_rp ?? 0, avg = Array.from({ length: 12 }, (_, i) => pensumAt(r, `${m.slice(0, 4)}-${String(i + 1).padStart(2, '0')}`, steps)).reduce((a, p) => a + p, 0) / 12
  return Math.round((r.amount_rp - fix) * pensumAt(r, m, steps) / r.pensum!) + fix + (+m.slice(5) === r.extra_month ? Math.round((r.extra_rp ?? 0) * avg / r.pensum!) : 0)
}
const withStep = (r: Recurring, s: Step) => [...r.steps.filter((x) => x.from_month !== s.from_month), s].sort((a, b) => a.from_month.localeCompare(b.from_month))

const signed = (rp: number) => `${rp < 0 ? '−' : '+'}${chf0(Math.abs(rp))}`

export function Salaries({ categories }: { categories: Category[] }) {
  const { data, error, reload } = useApi<Recurring[]>('recurring')
  const fc = useApi<ForecastData>('forecast')
  const [edit, setEdit] = useState<number | 'neu' | null>(null)
  const [sim, setSim] = useState<Record<number, Partial<Step>>>({})
  const [msg, setMsg] = useState('')
  const tried = Object.entries(sim).filter(([, s]) => s.pensum !== undefined).map(([id, s]) => `${id}:${s.from_month || nextMonth(thisMonth())}:${s.pensum}`).filter((x) => /^\d+:20\d\d-\d\d:\d+$/.test(x)).join(',')
  const tc = useApi<TaxCalcData>(`taxcalc?sim=${encodeURIComponent(tried)}`)
  if (error) return <p className="error" role="alert">{error}</p>
  if (!data) return <p className="muted">Lädt …</p>
  const now = thisMonth()
  const incomes = data.filter((r) => r.kind === 'income')
  const on = incomes.filter((r) => (r.interval === 'once' ? r.start_month === now : r.start_month <= now && (!r.end_month || r.end_month >= now)))
  const off = incomes.filter((r) => !on.includes(r))
  const jobs = on.filter((r) => r.pensum && r.interval === 'monthly')
  const done = () => { setEdit(null); setSim({}); setMsg(''); reload(); fc.reload(); tc.reload() }
  // Netto anteilig zum Pensum gerechnet; Zulagen bleiben gleich und kommen nur 12-mal.
  const month = (r: Recurring, p: number) => Math.round((r.amount_rp - (r.allowance_rp ?? 0)) * p / r.pensum!) + (r.allowance_rp ?? 0)
  const extra = (r: Recurring, p: number) => Math.round((r.extra_rp ?? 0) * p / r.pensum!)
  const year = (r: Recurring, p: number) => month(r, p) * 12 + extra(r, p)
  // Schieber: ohne eigene Wahl gilt das Pensum, das im Startmonat ohnehin geplant ist.
  const pick = (r: Recurring) => { const from = sim[r.id]?.from_month || nextMonth(now), planned = pensumAt(r, from); return { from, planned, p: sim[r.id]?.pensum ?? planned } }
  const diff = jobs.reduce((a, r) => { const { planned, p } = pick(r); return a + year(r, p) - year(r, planned) }, 0)
  const f = fc.data
  const diff12 = (f?.months ?? []).reduce((a, m) => a + jobs.reduce((b, r) => {
    const { from, planned, p } = pick(r)
    return p === planned || (r.end_month && m.month > r.end_month) ? b : b + pay(r, m.month, withStep(r, { from_month: from, pensum: p })) - pay(r, m.month)
  }, 0), 0)
  // Steuern des nächsten Jahres. Staat und Gemeinde sind im Dezember fällig und damit in den 12 Monaten drin, der Bund erst danach.
  const ty = tc.data?.years[1], taxDiff = ty ? (ty.sim_total_rp ?? ty.total_rp) - ty.total_rp : 0, taxDue = ty ? (ty.sim_state_rp ?? ty.state_rp) - ty.state_rp : 0
  const ipv = tc.data?.ipv, ipvDiff = ipv ? ipv.sim.amount_rp - ipv.now.amount_rp : 0
  const save = (r: Recurring) => { const { from, p } = pick(r); api(`recurring/${r.id}/pensum`, 'PUT', { from_month: from, pensum: p }).then(done, (x: Error) => setMsg(`⚠ ${x.message}`)) }
  const undo = (r: Recurring, s: Step) => void api(`recurring/${r.id}/pensum/${s.from_month}`, 'DELETE').then(done, (x: Error) => setMsg(`⚠ ${x.message}`))
  const left = f && f.variable_month_rp !== null && f.income_exact ? f.income_rp - f.fixed_rp - f.variable_month_rp * 12 : null

  const row = (r: Recurring) => { const cur = r.pensum ? pensumAt(r, now) : 0, amount = r.pensum ? month(r, cur) : r.amount_rp; return (
    <li key={r.id} className="sub">
      <div className="subhead"><Chip look={{ icon: '💼', hue: 145 }} />
        <div><b>{r.person || r.name}{r.pensum ? ` · ${cur}%` : ''}</b><small>{[r.person && r.name, r.interval === 'once' ? `einmalig im ${monthName(r.start_month)}` : INTERVALS[r.interval], r.start_month > now && `ab ${monthName(r.start_month)}`, r.end_month && `bis ${monthName(r.end_month)}`, r.note].filter(Boolean).join(' · ')}</small></div>
        <div className="num plusnum"><b>+{chf(amount)}</b></div></div>
      {r.pensum && <ul className="plain">
        {!!r.allowance_rp && <><li><span>Lohn, hängt am Pensum</span><span className="num">{chf(amount - r.allowance_rp)}</span></li><li><span>👶 Kinderzulagen, 12× im Jahr</span><span className="num">{chf(r.allowance_rp)}</span></li></>}
        {!!r.extra_rp && <li><span>🎁 13. Monatslohn im {MONTHS[(r.extra_month ?? 12) - 1]}</span><span className="num">{chf(extra(r, cur))}</span></li>}
        <li className="sum"><b>Netto pro Jahr</b><b className="num">{chf(year(r, cur))}</b></li></ul>}
      {r.steps.map((s) => <div key={s.from_month} className="step"><span>🎚️ <b>{s.pensum}%</b> {s.from_month <= now ? 'seit' : 'ab'} {monthName(s.from_month)}<small>{chf(month(r, s.pensum))} pro Monat</small></span><button onClick={() => undo(r, s)} aria-label={`${s.pensum}% ab ${monthName(s.from_month)} rückgängig machen`}>↩️ Rückgängig</button></div>)}
      <div className="subactions"><button onClick={() => setEdit(edit === r.id ? null : r.id)}>✏️ Bearbeiten</button></div>
      {edit === r.id && r.steps.length > 0 && <p className="muted small">Das Formular zeigt den Lohn beim ursprünglichen Pensum von {r.pensum}%. Pensumsänderungen rechnet das Tool daraus.</p>}
      {edit === r.id && <Form edit={{ kind: 'income', item: r }} categories={categories} onDone={done} onCancel={() => setEdit(null)} />}
    </li>
  ) }
  return (
    <>
      <section className="card">
        <div className="title"><h2>💰 Löhne & Einnahmen</h2><button onClick={() => setEdit('neu')}>Einnahme erfassen</button></div>
        {edit === 'neu' && <Form edit={{ kind: 'income' }} categories={categories} onDone={done} onCancel={() => setEdit(null)} />}
        {!incomes.length && <p className="muted">Noch kein Lohn erfasst.</p>}
        <ul className="plain">{on.map(row)}</ul>
        {off.length > 0 && <details><summary>Nicht aktiv ({off.length})</summary><ul className="plain">{off.map(row)}</ul></details>}
      </section>
      {msg && <p className="error" role="alert">{msg}</p>}
      {jobs.length > 0 && (
        <section className="card found">
          <div className="title"><h2>🎚️ Pensum ändern</h2>{Object.keys(sim).length > 0 && <button onClick={() => setSim({})}>Zurücksetzen</button>}</div>
          <p className="muted small">Verschiebe ein Pensum und schau, was es ausmacht. Erst mit «Übernehmen» fliesst es in die Prognose. Oben beim Lohn kannst du es wieder rückgängig machen.</p>
          {jobs.map((r) => { const { from, planned, p } = pick(r), d = month(r, p) - month(r, planned), set = (x: Partial<Step>) => setSim({ ...sim, [r.id]: { ...sim[r.id], ...x } }); return (
            <div key={r.id}>
              <label className="pensum"><span><b>{r.person || r.name}: {p}%</b><span className="num">{chf0(month(r, p))} pro Monat{d !== 0 && <b className={d < 0 ? 'over' : 'plusnum'}> ({signed(d)})</b>}</span></span>
                <input type="range" min={0} max={100} step={5} value={p} aria-valuetext={`${p} Prozent`} onChange={(e) => set({ pensum: +e.target.value })} /></label>
              {p !== planned && <div className="apply"><label>Gilt ab<input type="month" pattern="20\d\d-\d\d" value={from} onChange={(e) => set({ from_month: e.target.value, pensum: p })} /></label>
                <button className="primary" onClick={() => save(r)}>Übernehmen</button></div>}
            </div>) })}
          <ul className="plain">
            <li><span>Haushaltslohn netto, volles Jahr</span><b className="num">{chf0(jobs.reduce((a, r) => a + year(r, pick(r).p), 0))}</b></li>
            <li><span>Veränderung, volles Jahr<small>pro Monat, 13. umgelegt: {signed(diff / 12)}</small></span><b className={`num ${diff < 0 ? 'over' : 'plusnum'}`}>{signed(diff)}</b></li>
            {ty && <li><span>🏛️ Steuern {ty.year}<small>{taxDiff ? `heute ${chf0(ty.total_rp)}, mit der Änderung ab Startmonat ${chf0(ty.total_rp + taxDiff)}` : <>aus dem <a href="#steuern">Steuerrechner</a></>}</small></span><b className={`num ${taxDiff < 0 ? 'plusnum' : taxDiff > 0 ? 'over' : ''}`}>{taxDiff ? signed(taxDiff) : chf0(ty.total_rp)}</b></li>}
            {ipv && <li><span>🩺 Prämienverbilligung, volles Jahr<small>{`Einkommen dafür ${chf0(ipv.sim.income * 100)}, Grenze für die Kinder ${chf0(ipv.sim.limit * 100)}`}{ipvDiff !== 0 && `. Ohne Änderung: ${ipv.now.amount_rp ? chf0(ipv.now.amount_rp) : 'kein Anspruch'}`}</small></span><b className={`num ${ipv.sim.amount_rp ? 'plusnum' : ''}`}>{ipv.sim.amount_rp ? `+${chf0(ipv.sim.amount_rp)}` : 'kein Anspruch'}</b></li>}
            {left !== null && <li className="sum"><b>{left + diff12 - taxDue < 0 ? 'Es fehlen' : 'Es bleiben'} in den nächsten 12 Monaten<small>{diff12 ? `gewählte Änderung ab Startmonat: ${signed(diff12 - taxDue)}${taxDue ? ', Steuern eingerechnet' : ''}` : 'wie in der Prognose, samt übernommenen Änderungen'}</small></b><b className={`num ${left + diff12 - taxDue < 0 ? 'over' : 'plusnum'}`}>{chf0(Math.abs(left + diff12 - taxDue))}</b></li>}
          </ul>
          <p className="muted small">Vereinfacht: Der Nettolohn steigt und sinkt genau mit dem Pensum, der 13. nach dem Schnitt des Kalenderjahres. Pensionskasse und Betreuungskosten ändern sich in Wirklichkeit auch, sind hier aber nicht eingerechnet. Bei 0% laufen die Kinderzulagen in der Rechnung weiter, müssten aber über den anderen Elternteil bezogen werden.</p>
          {ipv && <p className="muted small">Die Prämienverbilligung ist eine Schätzung und in den 12 Monaten nicht eingerechnet. Sie richtet sich nach der letzten definitiven Steuerveranlagung, kommt also oft erst zwei Jahre später, und nur auf Anmeldung bis Ende Oktober des Vorjahres. Euer Reinvermögen trägst du im <a href="#steuern">Steuerrechner</a> ein.</p>}
        </section>
      )}
    </>
  )
}
