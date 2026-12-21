import { useEffect, useRef, useState, type FormEvent, type PointerEvent } from 'react'
import { addMonths, api, chf, chf0, day, monthName, parseChf, thisMonth, useApi } from './lib'

type Kind = 'reading' | 'delivery' | 'price'
type Entry = { id: number; date: string; kind: Kind; litres: number; amount_rp: number; doc_id: number | null; note: string }
type Data = { tank: number; reserve: number; lead_days: number; rate: number; measured: boolean; year: number; year_before: number; year_rp: number | null; price: Entry | null; entries: Entry[]
  plan: { id: number; name: string; amount_rp: number; month: string } | null; today: string; now: number | null; per_day?: number; reserve_on?: string | null; empty_on?: string | null; order_by?: string | null; days_left?: number | null
  level?: [string, number][]; months?: { month: string; past: number; coming: number }[]; options?: { litres: number; cost_rp: number | null; until: string }[] }
const litres = (n: number) => `${chf0(n * 100)} L`
const short = (iso: string) => `${+iso.slice(8)}.${+iso.slice(5, 7)}.`
const at = (iso: string) => Date.parse(`${iso}T12:00:00Z`)

/** Tankstand: gerechnet bis heute ausgezogen, danach gestrichelt, Ablesungen als Punkte. */
function Level({ d }: { d: Data }) {
  const box = useRef<HTMLDivElement>(null), [w, setW] = useState(600), [hit, setHit] = useState<number | null>(null)
  useEffect(() => { const o = new ResizeObserver(([e]) => setW(Math.max(260, e.contentRect.width))); o.observe(box.current!); return () => o.disconnect() }, [])
  const rows = d.level!, H = 230, L = 44, R = 12, T = 14, B = 28
  const t0 = at(rows[0][0]), t1 = Math.max(at(rows[rows.length - 1][0]), t0 + 864e5)
  const top = Math.max(...rows.map((r) => r[1]), d.reserve * 2), step = [100, 200, 250, 500, 1000, 2000].find((s) => top / s <= 5) ?? 2500, max = Math.ceil(top / step) * step
  const x = (iso: string) => L + ((at(iso) - t0) / (t1 - t0)) * (w - L - R), y = (v: number) => T + (1 - v / max) * (H - T - B)
  const path = (l: [string, number][]) => l.map(([a, v], i) => `${i ? 'L' : 'M'}${x(a).toFixed(1)} ${y(v).toFixed(1)}`).join('')
  const past = rows.filter((r) => r[0] <= d.today), next = rows.filter((r) => r[0] >= d.today)
  const firsts = rows.map((r) => r[0]).filter((a) => a.endsWith('-01')), every = Math.ceil(firsts.length / ((w - L) / 48))
  const move = (e: PointerEvent) => {
    const px = e.clientX - box.current!.getBoundingClientRect().left
    setHit(Math.min(rows.length - 1, Math.max(0, Math.round(((px - L) / (w - L - R)) * (rows.length - 1)))))
  }
  const h = hit === null ? null : rows[Math.min(hit, rows.length - 1)]
  return (
    <div className="oilchart" ref={box} onPointerMove={move} onPointerDown={move} onPointerLeave={() => setHit(null)}>
      <svg width={w} height={H} role="img" aria-label={`Tankstand seit ${day(rows[0][0])}, heute rund ${d.now} Liter`}>
        {Array.from({ length: max / step + 1 }, (_, i) => i * step).map((v) => <g key={v}><line className="gridline" x1={L} x2={w - R} y1={y(v)} y2={y(v)} /><text x={L - 8} y={y(v) + 4} textAnchor="end">{chf0(v * 100)}</text></g>)}
        {firsts.filter((_, i) => i % every === 0).map((a) => <text key={a} x={x(a)} y={H - 8} textAnchor="middle">{monthName(a.slice(0, 7)).slice(0, 3)}</text>)}
        <line className="reserve" x1={L} x2={w - R} y1={y(d.reserve)} y2={y(d.reserve)} /><text x={L + 6} y={y(d.reserve) + 15}>Reserve</text>
        <path className="line" d={path(past)} /><path className="line next" d={path(next)} />
        {d.entries.filter((e) => e.kind === 'reading' && e.date >= rows[0][0]).map((e) => <circle key={e.id} cx={x(e.date)} cy={y(e.litres)} r="5" />)}
        {h && <><line className="cross" x1={x(h[0])} x2={x(h[0])} y1={T} y2={H - B} /><circle className="at" cx={x(h[0])} cy={y(h[1])} r="5" /></>}
      </svg>
      {h && <div className="tip oiltip" style={{ left: Math.min(Math.max(x(h[0]), 70), w - 70) }}><b>{litres(h[1])}</b><small>{day(h[0])}{h[0] > d.today ? ', geschätzt' : ''}</small></div>}
    </div>)
}

function EntryForm({ today, onSave }: { today: string; onSave: (b: object) => Promise<void> }) {
  const [kind, setKind] = useState<Kind>('reading'), [error, setError] = useState('')
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const form = e.currentTarget, f = new FormData(form), money = kind === 'reading' ? 0 : parseChf(String(f.get('amount')))
    if (money === null) return setError('Bitte einen Betrag in Franken eingeben')
    setError('')
    onSave({ kind, date: f.get('date'), litres: kind === 'price' ? 0 : Number(f.get('litres')), amount_rp: money }).then(() => form.reset(), (x: Error) => setError(x.message))
  }
  return (
    <form className="grid form" onSubmit={submit}>
      <label>Was?<select value={kind} onChange={(e) => setKind(e.target.value as Kind)}><option value="reading">Tank abgelesen</option><option value="delivery">Öl geliefert</option><option value="price">Neuer Preis</option></select></label>
      <label>Datum<input name="date" type="date" required max={today} defaultValue={today} /></label>
      {kind !== 'price' && <label>Liter<input name="litres" type="number" inputMode="numeric" required min={kind === 'reading' ? 0 : 1} max={7000} placeholder={kind === 'reading' ? 'z. B. 450' : 'z. B. 1500'} /></label>}
      {kind !== 'reading' && <label>{kind === 'price' ? 'CHF pro 100 Liter' : 'Total CHF'}<input name="amount" inputMode="decimal" required placeholder={kind === 'price' ? 'z. B. 126' : "z. B. 1'890"} /></label>}
      <button className="primary">Speichern</button>
      {error && <p role="alert" className="error">{error}</p>}
    </form>)
}

const WHAT: Record<Kind, string> = { reading: '📏 Abgelesen', delivery: '🚚 Geliefert', price: '🏷️ Preis' }

/** Heizöl: wie viel ist noch da, bis wann reicht es, was kostet die nächste Füllung. */
export function Oil() {
  const { data: d, error, reload } = useApi<Data>('oil')
  const [month, setMonth] = useState(''), [msg, setMsg] = useState(''), [busy, setBusy] = useState(false)
  if (error && !d) return <p className="error" role="alert">{error}</p>
  if (!d) return <p className="muted">Lädt …</p>
  const run = (p: Promise<unknown>) => { setBusy(true); setMsg(''); p.then(reload, (e: Error) => setMsg(`⚠ ${e.message}`)).finally(() => setBusy(false)) }
  const payIn = month || d.plan?.month || (d.order_by ?? d.today).slice(0, 7), urgent = d.days_left != null && d.days_left <= 21
  const max = Math.max(1, ...(d.months ?? []).map((m) => m.past + m.coming))
  return (
    <>
      {d.now === null ? <p className="notice">Noch keine Ablesung. Trag unten ein, wie viele Liter im Tank sind.</p> : <>
        <div className="tiles oiltiles">
          <div className="tile main violet"><span>🛢️ Heute noch im Tank</span><b>rund {litres(d.now)}</b><small>{Math.round((d.now / d.tank) * 100)}% von {litres(d.tank)}, etwa {d.per_day!.toLocaleString('de-CH')} L pro Tag</small></div>
          <div className="tile"><span>Bestellen bis</span><b>{d.order_by ? day(d.order_by) : 'offen'}</b><small>{d.order_by && (d.days_left ? `in ${d.days_left} Tagen, ` : 'jetzt, ')}Lieferzeit {d.lead_days} Tage</small></div>
          <div className="tile"><span>Reserve erreicht</span><b>{d.reserve_on ? `ca. ${day(d.reserve_on)}` : 'in über einem Jahr'}</b><small>{d.empty_on && `leer etwa am ${day(d.empty_on)}`}</small></div>
        </div>
        {urgent && <p className="notice warn">⚠ {d.days_left ? <>Bald bestellen: Bis zum <b>{day(d.order_by!)}</b>, sonst wird es bei normalem Winterwetter knapp.</> : <><b>Jetzt bestellen.</b> Die Reserve ist in weniger als {d.lead_days} Tagen erreicht.</>}{d.plan && ` Eingeplant sind ${d.plan.name.replace('Heizöl ', '')} im ${monthName(d.plan.month)}.`}</p>}
        <section className="card"><h2>Tankstand</h2><p className="muted small">Punkte sind abgelesen, die Linie ist nach Aussentemperatur gerechnet, gestrichelt geht es voraussichtlich weiter.</p><Level d={d} /></section>

        <section className="card">
          <div className="title"><h2>Wie viel bestellen?</h2>{d.price && <b className="num">CHF {chf(d.price.amount_rp)} pro 100 L</b>}</div>
          {d.price ? <p className="muted small">Preis vom {day(d.price.date)}. Kleine Mengen kosten pro Liter meist mehr.</p> : <p className="muted small">Trag unten den aktuellen Preis ein, dann stehen hier die Kosten.</p>}
          <ul className="plain rec">{d.options!.map((o) => { const on = d.plan?.name === `Heizöl ${o.litres} Liter` && d.plan.month === payIn; return (
            <li key={o.litres}><div><b>{litres(o.litres)}</b><small>reicht etwa bis {monthName(o.until.slice(0, 7))}</small></div>
              {o.cost_rp !== null && <><b className="num">CHF {chf0(o.cost_rp)}</b><button aria-pressed={on} disabled={busy} onClick={() => run(on ? api('oil/plan', 'DELETE') : api('oil/plan', 'POST', { litres: o.litres, month: payIn }))}>{on ? '✓ Eingeplant' : 'Einplanen'}</button></>}</li>) })}</ul>
          {d.price && <label className="oilmonth">Bezahlen im <select value={payIn} onChange={(e) => setMonth(e.target.value)}>{[...new Set([...Array.from({ length: 12 }, (_, i) => addMonths(thisMonth(), i)), payIn])].sort().map((m) => <option key={m} value={m}>{monthName(m)}</option>)}</select></label>}
          <p className="muted small">{d.plan ? `${d.plan.name} für CHF ${chf0(d.plan.amount_rp)} zählt im ${monthName(d.plan.month)} als Ausgabe.` : '«Einplanen» trägt die Füllung als einmalige Ausgabe in Saldo und Prognose ein.'}</p>
          {msg && <p role="alert" className="error">{msg}</p>}
        </section>

        <section className="card">
          <div className="title"><h2>Verbrauch</h2><b className="num">rund {litres(d.year)} pro Jahr</b></div>
          <p className="muted small">In einem normalen Jahr{d.year_rp !== null && `, also etwa CHF ${chf0(d.year_rp)}`}.{d.year_before > 0 && ` Vor der letzten Sanierung waren es ${litres(d.year_before)}.`}</p>
          <ul className="plain">{d.months!.map((m) => (
            <li key={m.month} className="sub"><div className="subhead"><div>{monthName(m.month)}{m.coming > 0 && <small>{m.past > 0 ? `${litres(m.past)} bisher, Rest geschätzt` : 'geschätzt'}</small>}</div><b className="num">{litres(m.past + m.coming)}</b></div>
              <div className="track oilbar"><i className="fill" style={{ width: `${(m.past / max) * 100}%` }} /><i className="fill coming" style={{ width: `${(m.coming / max) * 100}%` }} /></div></li>))}</ul>
          <p className="muted small">Der erste Monat ist nur teilweise dabei. Geschätzt wird so weit, wie das Öl im Tank reicht.</p>
        </section></>}

      <section className="card">
        <h2>Eintragen</h2><p className="muted small">Je öfter du abliest, desto genauer wird die Schätzung. Einmal im Monat reicht.</p>
        <EntryForm today={d.today} onSave={(b) => api('oil/entries', 'POST', b).then(reload)} />
        <ul className="plain rec">{d.entries.map((e) => (
          <li key={e.id}><div><b>{WHAT[e.kind]}</b><small>{day(e.date)}{e.note && ` · ${e.note}`}{e.doc_id && <> · <a href={`/api/contracts/${e.doc_id}/file`} target="_blank" rel="noreferrer">Rechnung</a></>}</small></div>
            <div className="num"><b>{e.kind === 'price' ? `CHF ${chf(e.amount_rp)}` : litres(e.litres)}</b><small>{e.kind === 'price' ? 'pro 100 L' : e.amount_rp > 0 && `CHF ${chf(e.amount_rp)}`}</small></div>
            <button className="icon" aria-label={`${WHAT[e.kind]} vom ${short(e.date)} löschen`} disabled={busy} onClick={() => confirm('Diesen Eintrag löschen?') && run(api(`oil/entries/${e.id}`, 'DELETE'))}>✕</button></li>))}</ul>
      </section>
      <details className="card"><summary>So wird gerechnet</summary>
        <p>Am Tank ist kein Sensor. Gerechnet wird mit 1.2 Litern pro Tag für das Warmwasser und {d.rate.toLocaleString('de-CH')} Litern für jedes Grad, das es an Heiztagen kälter als 20 Grad ist{d.measured ? ', gemessen an deinen Ablesungen' : ', bis genug Ablesungen da sind'}.</p>
        <p>Die Aussentemperaturen kommen von Open-Meteo, für die nächsten zwei Wochen aus der Vorhersage, danach aus dem Schnitt der letzten zehn Jahre. Die Tankanzeige ist auf etwa 50 Liter genau, die Daten können sich also um etwa eine Woche verschieben. Die Reserve von {litres(d.reserve)} ist angenommen.</p></details>
    </>)
}
