import { useState } from 'react'
import { catLook, Chip } from './icons'
import { api, chf, day, INTERVALS, thisMonth, useApi, type Category, type Recurring, type Suggestion } from './lib'
import { Form, type Edit } from './RecurringForm'
import { Costs } from './Costs'

export function RecurringPage({ categories }: { categories: Category[] }) {
  const { data, error, reload } = useApi<Recurring[]>('recurring')
  const found = useApi<Suggestion[]>('suggestions')
  const [edit, setEdit] = useState<Edit | null>(null)
  const [msg, setMsg] = useState('')
  const [tick, setTick] = useState(0)
  if (error) return <p className="error" role="alert">{error}</p>
  const done = () => { setEdit(null); reload(); found.reload(); setTick((t) => t + 1) }
  const act = async (f: () => Promise<unknown>) => { try { await f(); setMsg('') } catch (e) { setMsg((e as Error).message) } done() }
  const accept = ({ key, count, last, reason, ...body }: Suggestion) => api('recurring', 'POST', body)
  const now = thisMonth()
  const isOn = (r: Recurring) => (r.interval === 'once' ? r.start_month === now : r.start_month <= now && (!r.end_month || r.end_month >= now))
  return (
    <>
      {msg && <p className="error" role="alert">{msg}</p>}
      {found.data && found.data.length > 0 && (
        <section className="card found">
          <div className="title"><h2>✨ Im Kontoauszug gefunden</h2>
            <button className="primary" onClick={() => void act(async () => { for (const s of found.data!) await accept(s) })}>Alle übernehmen</button></div>
          <p className="muted small">Regelmässige Eingänge und Zahlungen. Nach dem Übernehmen zählen sie als Lohn oder Fixkosten, nicht doppelt.</p>
          <ul className="plain">{found.data.map((s) => (
            <li key={s.kind + s.key} className="sub">
              <div className="subhead"><Chip look={s.kind === 'income' ? { icon: '💰', hue: 145 } : catLook(categories.find((c) => c.id === s.category_id)?.name)} />
                <div><b>{s.name}</b><small>{[s.reason, INTERVALS[s.interval], categories.find((c) => c.id === s.category_id)?.name, `${s.count}× gebucht, zuletzt ${day(s.last)}`].filter(Boolean).join(' · ')}</small></div>
                <div className={s.kind === 'income' ? 'num plusnum' : 'num'}><b>{s.kind === 'income' && '+'}{chf(s.amount_rp)}</b></div></div>
              <div className="subactions"><button onClick={() => void act(() => accept(s))}>✅ Übernehmen</button><button onClick={() => setEdit({ kind: s.kind, preset: s })}>✏️ Anpassen</button>
                <button onClick={() => void act(() => api('suggestions/dismiss', 'POST', { kind: s.kind, key: s.key }))}>🙈 Ausblenden</button></div>
              {edit?.preset === s && <Form edit={edit} categories={categories} onDone={done} onCancel={() => setEdit(null)} />}
            </li>))}</ul>
        </section>
      )}
      {data && <Costs categories={categories} fixed={data.filter((r) => r.kind === 'expense')} isOn={isOn} tick={tick} onChanged={done} />}
    </>
  )
}
