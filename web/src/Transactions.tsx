import { Fragment, useState, type FormEvent } from 'react'
import { catLook, Chip, txLook } from './icons'
import { api, bankText, chf, day, isSpending, KINDS, monthName, parseChf, thisMonth, useApi, type Category, type Preset, type Tx } from './lib'
import { Form } from './RecurringForm'

export function CategorySelect({ value, categories, onChange, label }: { value: number | null; categories: Category[]; onChange: (id: number | null) => void; label: string }) {
  return (
    <select aria-label={label} value={value ?? ''} className={value === null ? 'unset' : ''} onChange={(e) => onChange(e.target.value ? +e.target.value : null)}>
      <option value="">Ohne Kategorie</option>
      {categories.map((c) => <option key={c.id} value={c.id}>{catLook(c.name).icon} {c.name}</option>)}
    </select>
  )
}

/** Kategorie oder «zählt nicht als Ausgabe» in einer Auswahl. */
export function TxSelect({ t, categories, onChange }: { t: Tx; categories: Category[]; onChange: (b: { category_id: number | null; kind?: 'income' | 'transfer' }) => void }) {
  const spending = isSpending(t.kind)
  return (
    <select aria-label={`Zuordnung für ${t.description}`} value={spending ? t.category_id ?? '' : t.kind} className={spending && t.category_id === null ? 'unset' : ''}
      onChange={(e) => { const v = e.target.value; onChange(v === 'income' || v === 'transfer' ? { category_id: null, kind: v } : { category_id: v ? +v : null }) }}>
      <option value="">Ohne Kategorie</option>
      {categories.map((c) => <option key={c.id} value={c.id}>{catLook(c.name).icon} {c.name}</option>)}
      <optgroup label="Keine Ausgabe">
        {t.amount_rp < 0 && <option value="income">💰 Einkommen</option>}
        <option value="transfer">🔁 Übertrag (zählt nicht)</option>
      </optgroup>
    </select>
  )
}

const asYearly = (t: Tx): Preset => {
  const name = (t.source === 'bank' ? bankText(t.description).name : t.description).slice(0, 100)
  return { kind: 'expense', name, person: '', amount_rp: t.amount_rp, interval: 'yearly', due_month: +t.date.slice(5, 7), start_month: t.date.slice(0, 7), end_month: null,
    category_id: t.category_id, match_text: name, match_amount: false, is_sub: false, note: '' }
}

export function Transactions({ month, filter, onFilter, categories }: { month: string; filter: string; onFilter: (c: string) => void; categories: Category[] }) {
  const { data, error, reload } = useApi<Tx[]>(`transactions?month=${month}`)
  const [q, setQ] = useState('')
  const [msg, setMsg] = useState('')
  const [adding, setAdding] = useState(false)
  const [repeat, setRepeat] = useState<number | null>(null)
  const run = (p: Promise<unknown>, done: (r: any) => string) => p.then((r) => { setMsg(done(r)); reload() }, (e: Error) => setMsg(e.message))

  const rows = (data ?? []).filter((t) =>
    (!filter || (filter === 'ohne' ? t.category_id === null && isSpending(t.kind) : t.category_id === +filter)) &&
    t.description.toLowerCase().includes(q.toLowerCase()))
  const total = rows.filter((t) => isSpending(t.kind) && !t.fixed_name).reduce((a, t) => a + t.amount_rp, 0)

  return (
    <>
      <div className="bar">
        <input type="search" placeholder="Suchen" aria-label="Buchungen durchsuchen" value={q} onChange={(e) => setQ(e.target.value)} />
        <select aria-label="Nach Kategorie filtern" value={filter} onChange={(e) => onFilter(e.target.value)}>
          <option value="">Alle Kategorien</option><option value="ohne">Ohne Kategorie</option>
          {categories.map((c) => <option key={c.id} value={c.id}>{catLook(c.name).icon} {c.name}</option>)}
        </select>
        <button onClick={() => setAdding(!adding)}>{adding ? 'Schliessen' : '💵 Bar-Ausgabe erfassen'}</button>
      </div>
      {adding && <ManualForm month={month} categories={categories} onSaved={() => { setMsg('Buchung gespeichert'); reload() }} />}
      <p role="status" className="status">{msg}</p>
      {error && <p className="error" role="alert">{error}</p>}
      {data && !rows.length && <p className="notice">{data.length ? 'Keine Buchung passt zu diesem Filter.' : <>Keine Buchungen in diesem Monat. <a href="#import">Abrechnung hochladen</a></>}</p>}
      {rows.length > 0 && (
        <div className="scroll card flush"><table className="rows">
          <thead><tr><th>Datum</th><th>Beschreibung</th><th>Kategorie</th><th className="num">CHF</th><th /></tr></thead>
          <tbody>
            {rows.map((t) => (<Fragment key={t.id}>
              <tr className={t.kind === 'payment' || t.kind === 'transfer' || t.fixed_name ? 'dim' : ''}>
                <td className="date">{day(t.date)}</td>
                <td><div className="withchip"><Chip look={txLook(t.kind, categories.find((c) => c.id === t.category_id)?.name)} /><div title={t.description}>{t.source === 'bank' ? bankText(t.description).name : t.description}
                  <small>{[t.source === 'bank' && bankText(t.description).reason, t.open_bill && (t.amount_rp > 0 ? `Kartenrechnung für ${monthName(month)}, bezahlt am ${day(t.date)}. Zählt als Ganzes, weil die einzelnen Käufe nicht importiert sind` : 'von einer nicht importierten Karte, wird von deren Rechnung abgezogen'), t.account, t.provisional && '⏳ vorläufig, aus Push-Meldung', t.kind !== 'purchase' && KINDS[t.kind], t.fixed_name && `in «${t.fixed_name}» enthalten`, (t.kind === 'payment' || t.kind === 'transfer') && 'zählt nicht als Ausgabe'].filter(Boolean).join(' · ')}</small>
                  {isSpending(t.kind) && t.amount_rp > 0 && !t.fixed_name && !t.open_bill && <button className="link small" aria-expanded={repeat === t.id} onClick={() => setRepeat(repeat === t.id ? null : t.id)}>🔁 Wiederkehrend</button>}</div></div>
                </td>
                <td>{t.kind !== 'payment' && <TxSelect t={t} categories={categories}
                  onChange={(b) => run(api(`transactions/${t.id}`, 'PATCH', b), (r) => b.category_id === null && !b.kind ? 'Kategorie entfernt' : `Gemerkt für «${r.merchant}»${r.others ? `, ${r.others} weitere angepasst` : ''}`)} />}</td>
                <td className={t.kind === 'income' ? 'num plusnum' : 'num'}>{t.kind === 'income' ? `+${chf(-t.amount_rp)}` : chf(t.amount_rp)}</td>
                <td><button className="icon" aria-label={`${t.description} löschen`} onClick={() => confirm(`«${t.description}» löschen?`) && run(api(`transactions/${t.id}`, 'DELETE'), () => 'Buchung gelöscht')}>×</button></td>
              </tr>
              {repeat === t.id && <tr><td colSpan={5}><b>Wie oft kommt diese Zahlung?</b><Form edit={{ kind: 'expense', preset: asYearly(t) }} categories={categories}
                onDone={() => { setRepeat(null); setMsg('✅ Als Fixkosten gespeichert, ist jetzt in der Prognose'); reload() }} onCancel={() => setRepeat(null)} /></td></tr>}
            </Fragment>))}
          </tbody>
          <tfoot><tr><td /><td>Zählt als variable Ausgaben</td><td /><td className="num">{chf(total)}</td><td /></tr></tfoot>
        </table></div>
      )}
    </>
  )
}

function ManualForm({ month, categories, onSaved }: { month: string; categories: Category[]; onSaved: () => void }) {
  const [cat, setCat] = useState<number | null>(null)
  const [err, setErr] = useState('')
  const today = new Date()
  const submit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const form = e.currentTarget, f = new FormData(form)
    const amount = parseChf(String(f.get('amount')))
    if (!amount) return setErr('Betrag bitte als Zahl eingeben, z. B. 45.50')
    try {
      await api('transactions', 'POST', { date: f.get('date'), description: f.get('description'), amount_rp: amount, category_id: cat })
      form.reset(); setErr(''); onSaved()
    } catch (x) { setErr((x as Error).message) }
  }
  return (
    <form className="card grid" onSubmit={submit}>
      <label>Datum<input type="date" name="date" required defaultValue={month === thisMonth() ? `${month}-${String(today.getDate()).padStart(2, '0')}` : `${month}-01`} /></label>
      <label>Beschreibung<input name="description" required maxLength={200} /></label>
      <label>Betrag CHF<input name="amount" inputMode="decimal" required /></label>
      <label>Kategorie<CategorySelect label="Kategorie" value={cat} categories={categories} onChange={setCat} /></label>
      {err && <p className="error" role="alert">{err}</p>}
      <button className="primary">Speichern</button>
    </form>
  )
}
