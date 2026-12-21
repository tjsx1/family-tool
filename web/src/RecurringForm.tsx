import { useState, type FormEvent } from 'react'
import { api, chf, INTERVALS, MONTHS, parseChf, thisMonth, type Category, type Interval, type Preset, type Recurring, type RecurringIn, people } from './lib'
import { CategorySelect } from './Transactions'

export type Edit = { kind: 'income' | 'expense'; item?: Recurring; preset?: Preset }

export function Form({ edit: { kind, item, preset }, categories, onDone, onCancel }: { edit: Edit; categories: Category[]; onDone: () => void; onCancel: () => void }) {
  const init = item ?? preset
  const [interval, setInterval] = useState<Interval>(init?.interval ?? 'monthly')
  const [cat, setCat] = useState<number | null>(init?.category_id ?? null)
  const [err, setErr] = useState('')
  const [from, setFrom] = useState('')
  const income = kind === 'income', locked = !!from
  const submit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const f = new FormData(e.currentTarget), s = (k: string) => String(f.get(k) ?? '').trim()
    const amount = parseChf(s('amount'))
    if (!amount || amount < 0) return setErr('Betrag bitte als Zahl eingeben, z. B. 1250.00')
    const start = s('start')
    const body: RecurringIn = {
      kind, name: s('name'), person: s('person'), amount_rp: amount, interval, start_month: start,
      due_month: +(s('due') || start.slice(5)), end_month: interval === 'once' ? null : s('end') || null,
      category_id: kind === 'expense' ? cat : null, match_text: s('match'), note: s('note'), is_sub: kind === 'expense' && f.get('sub') === 'on',
      doc_id: init?.doc_id ?? null, match_amount: f.get('matchamount') === 'on',
      pensum: income && s('pensum') ? +s('pensum') : null, allowance_rp: (income && parseChf(s('allowance') || '0')) || 0,
      extra_rp: (income && parseChf(s('extra') || '0')) || 0, extra_month: +(s('extramonth') || 12), car: s('car'), loan_rp: (!income && parseChf(s('loan') || '0')) || 0, loan_interest: f.get('loaninterest') === 'on',
    }
    try {
      if (item && from) await api(`recurring/${item.id}/change`, 'POST', { from_month: from, amount_rp: amount })
      else await api(item ? `recurring/${item.id}` : 'recurring', item ? 'PUT' : 'POST', body)
      onDone()
    } catch (x) { setErr((x as Error).message) }
  }
  const remove = () => item && confirm(`«${item.name}» löschen? Er verschwindet auch aus vergangenen Monaten. Wenn er nur endet, setze stattdessen «Letzter Monat».`) &&
    api(`recurring/${item.id}`, 'DELETE').then(onDone, (e: Error) => setErr(e.message))
  return (
    <form className="grid form" onSubmit={submit}>
      <label>Bezeichnung<input name="name" required maxLength={100} disabled={locked} defaultValue={init?.name} placeholder={income ? 'z. B. Nettolohn' : 'z. B. Hypothek'} /></label>
      <label>{income ? 'Betrag netto, CHF' : 'Betrag CHF'}<input name="amount" required inputMode="decimal" defaultValue={init?.amount_rp ? chf(init.amount_rp) : ''} /></label>
      {income && interval === 'monthly' && <>
        <label>Pensum in %<input name="pensum" type="number" min={1} max={100} disabled={locked} defaultValue={init?.pensum ?? ''} placeholder="z. B. 80" /></label>
        <label>davon Kinderzulagen, CHF<input name="allowance" inputMode="decimal" disabled={locked} defaultValue={init?.allowance_rp ? chf(init.allowance_rp) : ''} /><small>Im Betrag enthalten, hängen nicht am Pensum.</small></label>
        <label>13. Monatslohn netto, CHF<input name="extra" inputMode="decimal" disabled={locked} defaultValue={init?.extra_rp ? chf(init.extra_rp) : ''} /></label>
        <label>13. ausbezahlt im<select name="extramonth" disabled={locked} defaultValue={init?.extra_month ?? 12}>{MONTHS.map((m, i) => <option key={m} value={i + 1}>{m}</option>)}</select></label></>}
      <label>Rhythmus<select value={interval} disabled={locked} onChange={(e) => setInterval(e.target.value as Interval)}>{Object.entries(INTERVALS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
      {!['once', 'monthly'].includes(interval) && <label>Fällig im<select name="due" disabled={locked} defaultValue={init?.due_month ?? +thisMonth().slice(5)}>{MONTHS.map((m, i) => <option key={m} value={i + 1}>{m}</option>)}</select></label>}
      <label>{interval === 'once' ? 'Monat' : 'Gilt ab'}<input type="month" name="start" required disabled={locked} pattern="20\d\d-\d\d" defaultValue={init?.start_month ?? `${thisMonth().slice(0, 4)}-01`} /></label>
      {interval !== 'once' && <label>Letzter Monat (optional)<input type="month" name="end" disabled={locked} pattern="20\d\d-\d\d" defaultValue={item?.end_month ?? ''} /></label>}
      <label>Person (optional)<input name="person" list="people" maxLength={60} disabled={locked} defaultValue={item?.person} /><datalist id="people">{people().map((p) => <option key={p} value={p} />)}</datalist></label>
      {!income && <label>Kategorie<CategorySelect label="Kategorie" value={cat} categories={categories} onChange={setCat} /></label>}
      {<label>{income ? 'Text auf dem Kontoauszug (optional)' : 'Text auf Karte oder Kontoauszug (optional)'}<input name="match" maxLength={100} disabled={locked} defaultValue={init?.match_text} placeholder={income ? 'z. B. Name des Arbeitgebers' : 'z. B. netflix'} /><small>Nur wenn du die Buchung auch importierst. Verhindert doppeltes Zählen.</small></label>}
      {!income && <label>Auto (optional)<input name="car" maxLength={60} disabled={locked} defaultValue={init?.car} placeholder="z. B. Kombi" /><small>Gleicher Name = gleiches Auto in der Übersicht.</small></label>}
      {!income && <label>Darlehen oder Hypothek, Schuld zu Beginn (optional)<input name="loan" inputMode="decimal" disabled={locked} defaultValue={init?.loan_rp ? chf(init.loan_rp) : ''} /></label>}
      {!income && <label className="check"><input type="checkbox" name="loaninterest" disabled={locked} defaultChecked={!!init?.loan_interest} />Zahlung ist nur Zins, die Schuld bleibt</label>}
      <label>Notiz (optional)<input name="note" maxLength={500} disabled={locked} defaultValue={init?.note} /></label>
      {item && item.interval !== 'once' && <label>Neuer Betrag gilt erst ab (optional)<input type="month" pattern="20\d\d-\d\d" value={from} onChange={(e) => setFrom(e.target.value)} /><small>Für Lohnerhöhung oder Prämienwechsel. Frühere Monate behalten den alten Betrag.</small></label>}
      {!income && <label className="check"><input type="checkbox" name="sub" disabled={locked} defaultChecked={!!init?.is_sub} />🔄 Das ist ein Abo</label>}
      {!income && <label className="check"><input type="checkbox" name="matchamount" disabled={locked} defaultChecked={!!init?.match_amount} />Nur Buchungen mit etwa diesem Betrag zuordnen</label>}
      {err && <p className="error" role="alert">{err}</p>}
      <div className="actions"><button className="primary">Speichern</button><button type="button" onClick={onCancel}>Abbrechen</button>{item && <button type="button" className="danger" onClick={remove}>Löschen</button>}</div>
    </form>
  )
}
