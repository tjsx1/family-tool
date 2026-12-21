import { useState } from 'react'
import { catLook, Chip } from './icons'
import { bankText, chf, chf0, day, type Source } from './lib'

type Item = { text: string; amount_rp: number; date: string | null; note: string; account: string; source: Source | null; day: number | null }
type Group = { id: number | null; name: string; budget_rp: number | null; amount_rp: number; items: Item[] }
type Block = { income: Group[]; expense: Group[] }
export type MonthData = { month: string; booked: Block; open: Block }

export const total = (gs: Group[]) => gs.reduce((a, g) => a + g.amount_rp, 0)
const signed = (rp: number, f = chf0) => `${rp < 0 ? '−' : '+'}${f(Math.abs(rp))}`

const TOP = 5
/** Einnahmen oder Ausgaben nach Kategorie. Ein Klick zeigt die Positionen. */
function Side({ title, groups, income, booked, onCategory }: { title: string; groups: Group[]; income: boolean; booked: boolean; onCategory?: (id: number | null) => void }) {
  const [all, setAll] = useState(false)
  if (!groups.length) return null
  const short = groups.length > TOP + 1 && !all, rest = groups.slice(TOP)
  const max = Math.max(1, ...groups.map((g) => Math.max(g.amount_rp, booked && !income ? g.budget_rp ?? 0 : 0)))
  const sum = income ? total(groups) : -total(groups)
  return (
    <>
      <h3 className="sidehead"><span>{title}</span><b className={sum < 0 ? 'num' : 'num plusnum'}>{signed(sum)}</b></h3>
      <div className="catbars">
        {(short ? groups.slice(0, TOP) : groups).map((g) => {
          const look = income ? { icon: g.name.startsWith('Lohn') ? '💼' : '↩️', hue: 145 } : catLook(g.id === null && g.name === 'Ohne Kategorie' ? null : g.name)
          const limit = booked && !income ? g.budget_rp : null, over = limit !== null && g.amount_rp > limit
          return (
            <details key={`${g.id}-${g.name}`} className="catline">
              <summary>
                <span className="catname"><Chip look={look} /><span>{g.name}{limit !== null && <small className={over ? 'over' : ''}>{over ? `⚠ ${chf0(g.amount_rp - limit)} über Budget` : `${chf0(limit - g.amount_rp)} frei`}</small>}</span></span>
                <span className="track"><i className={over ? 'fill bad' : 'fill'} style={{ width: `${(Math.max(0, g.amount_rp) / max) * 100}%`, '--h': look.hue } as React.CSSProperties} />
                  {limit !== null && <i className="limit" style={{ left: `${(limit / max) * 100}%` }} />}</span>
                <b className={!income && g.amount_rp < 0 ? 'num plusnum' : 'num'}>{!income && g.amount_rp < 0 ? '+' : ''}{chf(Math.abs(g.amount_rp))}</b>
              </summary>
              <ul className="plain">
                {g.items.map((x, i) => {
                  const b = x.source === 'bank' ? bankText(x.text) : { name: x.text, reason: '' }, back = !income && x.amount_rp < 0
                  const note = [x.date ? day(x.date) : !booked && x.day && `letztes Mal am ${x.day}.`, x.note !== b.name && x.note, b.reason, x.account].filter(Boolean).join(' · ')
                  return <li key={i}><span>{b.name}{note && <small>{note}</small>}</span><span className={back ? 'num plusnum' : 'num'}>{back ? '+' : ''}{chf(Math.abs(x.amount_rp))}</span></li>
                })}
              </ul>
              {onCategory && !income && <button className="link" onClick={() => onCategory(g.id)}>Kategorie ändern: in den Buchungen öffnen</button>}
            </details>)
        })}
      </div>
      {groups.length > TOP + 1 && <button className="link" aria-expanded={all} onClick={() => setAll(!all)}>{all ? 'Weniger anzeigen' : `${rest.length} weitere anzeigen (${chf0(total(rest))})`}</button>}
    </>
  )
}

export function MonthBlock({ title, hint, block, booked = false, onCategory, children }: { title: string; hint: string; block: Block; booked?: boolean; onCategory?: (id: number | null) => void; children?: React.ReactNode }) {
  const left = total(block.income) - total(block.expense)
  return (
    <section className={booked ? 'card block' : 'card block open'} aria-label={title}>
      <div className="title"><h2>{title}</h2><b className={left < 0 ? 'num over' : 'num plusnum'}>{signed(left)}</b></div>
      <p className="muted small">{hint}</p>
      <Side title="💰 Einnahmen" groups={block.income} income booked={booked} />
      {children}
      <Side title="💸 Ausgaben" groups={block.expense} income={false} booked={booked} onCategory={onCategory} />
    </section>
  )
}
