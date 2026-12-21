import { useState } from 'react'
import { Chip, txLook } from './icons'
import { api, bankText, chf, day, monthName, useApi, type Category, type Tx } from './lib'
import { TxSelect } from './Transactions'

type Details = { month: string; income_rp: number; planned: { name: string; person: string; amount_rp: number }[]; income: (Tx & { person: string })[]; spread: Tx[]; credit: Tx[]; transfer: Tx[]; accounts: { account: string; filename: string; until: string }[] }

/** Jeder Geldeingang des Monats: was als Einnahme zählt, und was warum nicht. */
export function IncomeDetails({ month, categories, onChanged }: { month: string; categories: Category[]; onChanged: () => void }) {
  const { data: d, error, reload } = useApi<Details>(`income?month=${month}`)
  const [msg, setMsg] = useState('')
  if (error) return <p className="error" role="alert">{error}</p>
  if (!d) return <p className="muted">Lädt …</p>
  const sum = (ts: Tx[]) => -ts.reduce((a, t) => a + t.amount_rp, 0)
  const row = (t: Tx) => {
    const b = t.source === 'bank' ? bankText(t.description) : { name: t.description, reason: '' }
    return (
      <li key={t.id} className="sub"><div className="subhead"><Chip look={txLook(t.kind, categories.find((c) => c.id === t.category_id)?.name)} />
        <div title={t.description}><b>{b.name}</b><small>{[day(t.date), b.reason, t.account].filter(Boolean).join(' · ')}</small></div>
        <div className="num"><b>+{chf(-t.amount_rp)}</b></div></div>
        <div className="subactions"><TxSelect t={t} categories={categories} onChange={(body) => void api<{ merchant: string; others: number }>(`transactions/${t.id}`, 'PATCH', body)
          .then((r) => setMsg(`Gemerkt für «${r.merchant}»${r.others ? `, ${r.others} weitere angepasst` : ''}`), (e: Error) => setMsg(`⚠ ${e.message}`)).then(() => { reload(); onChanged() })} /></div></li>
    )
  }
  return (
    <section className="card found" aria-label="Einnahmen im Detail">
      <h2>💰 Einnahmen im {monthName(month)}</h2>
      <p className="muted small">Stimmt etwas nicht? Wähl bei der Buchung eine andere Zuordnung. Sie gilt dann auch für andere Eingänge dieses Absenders.</p>
      <p role="status" className="status">{msg}</p>
      <ul className="plain">
        {d.income.map(row)}
        {d.planned.map((p) => <li key={p.name}><span>📅 {p.name}<small>geplanter Betrag, noch keine Buchung in diesem Monat</small></span><b className="num">+{chf(p.amount_rp)}</b></li>)}
        <li className="sum"><b>Zählt als Einnahmen</b><b className="num plusnum">{chf(d.income_rp)}</b></li>
      </ul>
      <p className="muted small">Kontodaten vorhanden: {d.accounts.map((a) => `${a.account || a.filename} bis ${day(a.until)}`).join(', ') || 'noch kein Bankkonto importiert'}. Spätere Eingänge fehlen noch.</p>
      {d.spread.length > 0 && <details><summary>📆 Auf mehrere Monate umgelegt ({chf(sum(d.spread))})</summary><ul className="plain">{d.spread.map(row)}</ul></details>}
      {d.credit.length > 0 && <details><summary>↩️ Rückerstattungen, senken die Ausgaben ({chf(sum(d.credit))})</summary><ul className="plain">{d.credit.map(row)}</ul></details>}
      {d.transfer.length > 0 && <details><summary>🔁 Überträge, zählen nicht ({chf(sum(d.transfer))})</summary><ul className="plain">{d.transfer.map(row)}</ul></details>}
    </section>
  )
}
