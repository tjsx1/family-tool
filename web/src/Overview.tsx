import { useEffect, useRef, useState } from 'react'
import { CardLimits } from './Cards'
import { BigTiles, Cash, nextMonth, type CashData } from './Cash'
import { RemindersNow } from './Reminders'
import { PaceNow } from './Pace'
import { IncomeDetails } from './Income'
import { MonthBlock, total, type MonthData } from './Month'
import { chf, chf0, MONTHS, monthName, thisMonth, useApi, type ForecastData, type Category, type Summary, type Totals } from './lib'

type Props = { month: string; categories: Category[]; onMonth: (m: string) => void; onCategory: (id: number | null) => void }

export function Overview(props: Props) {
  return props.month > thisMonth() ? <Planned key={props.month} {...props} /> : <Booked key={props.month} {...props} />
}

/** Künftiger Monat: hier gibt es noch keine Buchungen, nur die Prognose. */
function Planned({ month }: Props) {
  const { data: d, error } = useApi<ForecastData>('forecast')
  const v = useApi<MonthData>(`month?month=${month}`)
  if (error || v.error) return <p className="error" role="alert">{error || v.error}</p>
  if (!d || !v.data) return <p className="muted">Lädt …</p>
  const m = d.months.find((x) => x.month === month), o = v.data.open
  return <>
    <BigTiles month={month} end={m?.end_rp ?? null} endNote={m?.bill_rp ? `Geschätzt, Kartenrechnung vom 10. ${monthName(nextMonth(month))} (${chf0(m.bill_rp)}) schon abgezogen` : 'Geschätzt'}
      result={m ? m.result_rp : total(o.income) - total(o.expense)} resultNote="Löhne minus alles, was anfällt" />
    <MonthBlock title="🔮 Prognose" hint={`Das fällt im ${monthName(month)} voraussichtlich an. Tippe auf eine Zeile für die Positionen.`} block={o} /></>
}

function Booked({ month, categories, onMonth, onCategory }: Props) {
  const { data: s, error, reload } = useApi<Summary>(`summary?month=${month}`)
  const v = useApi<MonthData>(`month?month=${month}`)
  const cash = useApi<CashData>('cash')
  const [open, setOpen] = useState(false)
  if (error || v.error) return <p className="error" role="alert">{error || v.error}</p>
  if (!s || !v.data) return <p className="muted">Lädt …</p>
  const now = month === thisMonth(), c = now ? cash.data : undefined
  const cards = (c?.accounts ?? []).flatMap((a) => a.due).filter((x) => x.month <= month).reduce((a, x) => a + x.amount_rp, c?.card_rest_rp ?? 0)
  const { booked, open: still } = v.data
  return (
    <>
      {now && <><PaceNow /><RemindersNow /></>}
      {!s.tx_count && <p className="notice">Für {monthName(month)} gibt es noch keine Buchungen. <a href="#import">Abrechnung oder Kontoauszug hochladen</a></p>}
      <BigTiles month={month} end={c && c.accounts.length ? c.total_rp : null} endNote={cards ? `Kartenrechnung vom 10. ${monthName(nextMonth(month))} (${chf0(cards)}) schon abgezogen` : 'Geschätzt'}
        result={s.result_rp} resultNote={now ? 'Abgerechnet plus Prognose' : 'Alle Einnahmen minus alle Ausgaben'} />
      {(booked.income.length > 0 || booked.expense.length > 0) &&
        <MonthBlock title="✅ Abgerechnet" hint="Schon gebucht, auf den Konten oder den Kreditkarten. Tippe auf eine Zeile für die Positionen." block={booked} booked onCategory={onCategory}>
          <button className="link" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? 'Geldeingänge schliessen' : 'Geldeingänge ansehen oder anders zuordnen'}</button>
          {open && <IncomeDetails month={month} categories={categories} onChanged={() => { reload(); v.reload() }} />}
        </MonthBlock>}
      {(still.income.length > 0 || still.expense.length > 0) &&
        <MonthBlock title={now ? '🔮 Prognose' : '⏳ Nicht gebucht'} hint={now ? `Kommt im ${monthName(month)} noch. Weitere Einkäufe bis Ende Monat sind nicht eingerechnet.` : 'Geplant, aber auf den importierten Konten nicht gefunden.'} block={still} />}
      {c && <Cash d={c} reload={cash.reload} />}
      {!now && <CardLimits cards={s.cards} />}
      <Trend data={s.trend} current={month} onMonth={onMonth} />
      <p className="muted small">
        Beträge in CHF. Karteneinkäufe zählen im Monat des Einkaufs, nicht erst, wenn die Rechnung bezahlt wird. Überträge zwischen euren Konten zählen nicht. Nur im Verlauf sind Jahresrechnungen auf Monate verteilt.
      </p>
    </>
  )
}

function niceStep(max: number) {
  const raw = max / 4, p = 10 ** Math.floor(Math.log10(raw))
  return [1, 2, 2.5, 5, 10].map((f) => f * p).find((v) => v >= raw)!
}

function Trend({ data, current, onMonth }: { data: Totals[]; current: string; onMonth: (m: string) => void }) {
  const [hover, setHover] = useState<number | null>(null)
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => { if (box.current) box.current.scrollLeft = box.current.scrollWidth }, [])   // am Handy zuerst die neusten Monate
  const max = Math.max(...data.map((d) => Math.max(d.income_rp, d.fixed_rp + Math.max(0, d.variable_rp))))
  if (max <= 0) return null
  const W = 720, H = 240, L = 52, B = 24, T = 10
  const step = niceStep(max), top = Math.ceil(max / step) * step
  const y = (v: number) => T + (H - T - B) * (1 - v / top)
  const band = (W - L) / data.length, bw = Math.min(24, band * 0.5)
  const h = hover === null ? null : data[hover]
  const roundTop = (x: number, y0: number, hgt: number) => {
    const r = Math.min(4, hgt)
    return `M${x},${y0 + hgt}v${-(hgt - r)}q0,${-r} ${r},${-r}h${bw - 2 * r}q${r},0 ${r},${r}v${hgt - r}z`
  }
  return (
    <section className="card">
      <h2>📈 Letzte 12 Monate</h2>
      <div className="legend" aria-hidden="true">
        <span><i className="sw s1" />Fixkosten & Abos</span><span><i className="sw s2" />Variabel</span><span><i className="sw inc" />Einkommen</span>
      </div>
      <div ref={box} className="chart" onMouseLeave={() => setHover(null)}>
        <svg viewBox={`0 0 ${W} ${H}`} role="group" aria-label="Ausgaben und Einkommen pro Monat">
          {Array.from({ length: Math.round(top / step) + 1 }, (_, i) => i * step).map((v) => (
            <g key={v}>
              <line x1={L} x2={W} y1={y(v)} y2={y(v)} className={v ? 'grid' : 'axis'} />
              <text x={L - 8} y={y(v) + 4} textAnchor="end">{chf0(v)}</text>
            </g>
          ))}
          {data.map((d, i) => {
            const cx = L + band * (i + 0.5), x = cx - bw / 2
            const variable = Math.max(0, d.variable_rp)
            const fh = y(0) - y(d.fixed_rp), vh = y(0) - y(variable), gap = fh > 0 && vh > 3 ? 2 : 0
            return (
              <g key={d.month} className="col" tabIndex={0} role="button"
                aria-label={`${monthName(d.month)}: Einkommen ${chf0(d.income_rp)}, Fixkosten ${chf0(d.fixed_rp)}, variabel ${chf0(d.variable_rp)}`}
                onMouseEnter={() => setHover(i)} onFocus={() => setHover(i)} onBlur={() => setHover(null)}
                onClick={() => onMonth(d.month)} onKeyDown={(e) => e.key === 'Enter' && onMonth(d.month)}>
                <rect x={L + band * i} y={0} width={band} height={H} className={hover === i ? 'hit on' : 'hit'} />
                {fh > 0 && (vh > 0 ? <rect x={x} y={y(d.fixed_rp)} width={bw} height={fh} className="f1" /> : <path d={roundTop(x, y(d.fixed_rp), fh)} className="f1" />)}
                {vh > gap && <path d={roundTop(x, y(d.fixed_rp + variable), vh - gap)} className="f2" />}
                {d.income_rp > 0 && <line x1={cx - bw / 2 - 5} x2={cx + bw / 2 + 5} y1={y(d.income_rp)} y2={y(d.income_rp)} className="income" />}
                <text x={cx} y={H - 6} textAnchor="middle" className={d.month === current ? 'cur' : ''}>{MONTHS[+d.month.slice(5) - 1].slice(0, 3)}</text>
              </g>
            )
          })}
        </svg>
        {h && hover !== null && (
          <div className="tip" style={{ left: `${((L + band * (hover + 0.5)) / W) * 100}%`, transform: `translateX(${hover > 5 ? 'calc(-100% - 28px)' : '28px'})` }}>
            <b>{monthName(h.month)}</b>
            <span>Einkommen <b>{chf0(h.income_rp)}</b></span><span>Fixkosten <b>{chf0(h.fixed_rp)}</b></span>
            <span>Variabel <b>{chf0(h.variable_rp)}</b></span><span>Rest <b>{chf0(h.left_rp)}</b></span>
          </div>
        )}
      </div>
      <details>
        <summary>Als Tabelle</summary>
        <div className="scroll"><table>
          <thead><tr><th>Monat</th><th className="num">Einkommen</th><th className="num">Fixkosten</th><th className="num">Variabel</th><th className="num">Rest</th></tr></thead>
          <tbody>{data.map((d) => <tr key={d.month}><td>{monthName(d.month)}</td><td className="num">{chf(d.income_rp)}</td><td className="num">{chf(d.fixed_rp)}</td><td className="num">{chf(d.variable_rp)}</td><td className="num">{chf(d.left_rp)}</td></tr>)}</tbody>
        </table></div>
      </details>
    </section>
  )
}
