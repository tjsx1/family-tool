import { useEffect, useRef, useState } from 'react'
import { api, chf, day, isSpending, KINDS, parseChf, SOURCES, useApi, type CardLimit, type Category, type Draft, type DraftRow, type ImportInfo, type Kind, type Source } from './lib'
import { CategorySelect } from './Transactions'

export function Imports({ categories, onMonth }: { categories: Category[]; onMonth: (m: string) => void }) {
  const { data, error, reload } = useApi<ImportInfo[]>('imports')
  const [open, setOpen] = useState<number | null>(null)
  const [msg, setMsg] = useState('')
  const [account, setAccount] = useState('')
  const { data: cards } = useApi<CardLimit[]>('cards')
  const [source, setSource] = useState<Source>('card')
  const [drag, setDrag] = useState(false)
  const input = useRef<HTMLInputElement>(null)
  const running = data?.some((i) => i.status === 'processing')

  useEffect(() => {
    if (!running) return
    const t = setInterval(reload, 1500)
    return () => clearInterval(t)
  }, [running, reload])

  const upload = async (files: FileList | null) => {
    const errors: string[] = []
    for (const file of files ?? []) {
      const f = new FormData()
      f.append('file', file)
      f.append('account', account)
      f.append('source', source)
      setMsg(`${file.name} wird hochgeladen …`)
      await api('imports', 'POST', f).catch((e: Error) => errors.push(`${file.name}: ${e.message}`))
    }
    if (input.current) input.current.value = ''
    setMsg(errors.join(' · '))
    reload()
  }

  if (open !== null) return <Review id={open} categories={categories} onClose={() => { setOpen(null); reload() }} onDone={onMonth} />
  return (
    <>
      <section className="card">
        <fieldset className="seg"><legend>Was lädst du hoch?</legend>
          {(Object.keys(SOURCES) as Source[]).map((s) => <label key={s}><input type="radio" name="source" checked={source === s} onChange={() => setSource(s)} />{s === 'card' ? '💳' : '🏦'} {SOURCES[s]}</label>)}
        </fieldset>
        <label className="inline">{source === 'bank' ? 'Welches Konto? (optional)' : 'Welche Karte? (optional)'}<input value={account} maxLength={60} list={source === 'card' ? 'karten' : undefined} onChange={(e) => setAccount(e.target.value)} placeholder={source === 'bank' ? 'z. B. Lohnkonto' : 'z. B. Visa gemeinsam'} /><datalist id="karten">{cards?.map((c) => <option key={c.id} value={c.name} />)}</datalist></label>
        <label className={drag ? 'drop on' : 'drop'} onDragOver={(e) => { e.preventDefault(); setDrag(true) }} onDragLeave={() => setDrag(false)}
          onDrop={(e) => { e.preventDefault(); setDrag(false); void upload(e.dataTransfer.files) }}>
          <input ref={input} type="file" multiple accept={source === 'bank' ? '.csv,.xlsx' : '.pdf,.csv,.xlsx'} onChange={(e) => void upload(e.target.files)} />
          <span className="dropicon" aria-hidden="true">{source === 'bank' ? '🏦' : '💳'}</span>
          <b>{source === 'bank' ? 'Kontoauszug hochladen' : 'Kreditkartenabrechnung hochladen'}</b>
          <span className="muted">{source === 'bank' ? 'CSV oder Excel' : 'PDF, CSV oder Excel'}. Wird nur auf diesem Rechner mit Qwen gelesen.</span>
        </label>
        <p role="status" className="status">{msg}</p>
      </section>
      {error && <p className="error" role="alert">{error}</p>}
      {data && data.length > 0 && (
        <section className="card flush">
          {data.map((i) => (
            <div className="imp" key={i.id}>
              <span className="impicon" aria-hidden="true">{i.status === 'error' ? '⚠️' : i.status === 'processing' ? '⏳' : i.source === 'bank' ? '🏦' : '💳'}</span>
              <div><b>{i.filename}</b>
                <small>{[SOURCES[i.source], i.account,
                  i.status === 'processing' && `${i.progress} …`,
                  i.status === 'review' && 'Bereit zum Prüfen',
                  i.status === 'error' && `⚠ ${i.error}`,
                  i.status === 'done' && (i.tx_count ? `${i.tx_count} Buchungen, ${day(i.first_date!)} bis ${day(i.last_date!)}` : 'Keine Buchungen mehr vorhanden')].filter(Boolean).join(' · ')}</small>
              </div>
              {i.status === 'review' && <button className="primary" onClick={() => setOpen(i.id)}>Prüfen</button>}
              {i.status !== 'processing' && <button onClick={() => confirm(i.tx_count ? `Import und seine ${i.tx_count} Buchungen löschen?` : 'Import löschen?') &&
                api(`imports/${i.id}`, 'DELETE').then(() => setMsg(''), (e: Error) => setMsg(e.message)).then(reload)}>Löschen</button>}
            </div>
          ))}
        </section>
      )}
    </>
  )
}

/** Kartenabrechnung: plus = Ausgabe. Kontoauszug: minus = Ausgabe, wie ihn die Bank zeigt. */
const sg = (s: Source) => (s === 'bank' ? -1 : 1)
type Row = DraftRow & { on: boolean; learn: boolean; text: string }

function Review({ id, categories, onClose, onDone }: { id: number; categories: Category[]; onClose: () => void; onDone: (month: string) => void }) {
  const { data, error } = useApi<Draft>(`imports/${id}`)
  const [rows, setRows] = useState<Row[]>([])
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => { if (data) setRows(data.rows.map((r) => ({ ...r, on: r.duplicate !== 'sure', learn: false, text: chf(sg(data.source) * r.amount_rp) }))) }, [data])
  if (error) return <p className="error" role="alert">{error}</p>
  if (!data) return <p className="muted">Lädt …</p>

  const bank = data.source === 'bank', rp = (r: Row) => sg(data.source) * (parseChf(r.text) ?? 0)
  const set = (i: number, p: Partial<Row>) => setRows((rs) => rs.map((r, j) => (j === i ? { ...r, ...p } : r)))
  const chosen = rows.filter((r) => r.on)
  const invalid = chosen.filter((r) => parseChf(r.text) === null || !r.date || !r.description.trim()).length
  const sum = chosen.filter((r) => isSpending(r.kind)).reduce((a, r) => a + rp(r), 0)
  const income = -chosen.filter((r) => r.kind === 'income').reduce((a, r) => a + rp(r), 0)
  const issues = rows.filter((r) => r.issue).length
  const setKind = (i: number, kind: Kind) => {
    if (kind === 'transfer' || bank) return set(i, { kind })  // Vorzeichen kommt vom Konto
    const a = Math.abs(parseChf(rows[i].text) ?? 0)
    set(i, { kind, text: chf(kind === 'credit' || kind === 'payment' || kind === 'income' ? -a : a) })
  }
  const flip = () => setRows((rs) => rs.map((r) => {
    if (!isSpending(r.kind)) return r
    const a = -(parseChf(r.text) ?? 0)
    return { ...r, text: chf(a), kind: a < 0 ? 'credit' : r.kind === 'credit' ? 'purchase' : r.kind }
  }))
  const save = async () => {
    setBusy(true); setErr('')
    try {
      await api(`imports/${id}/confirm`, 'POST', {
        rows: chosen.map((r) => ({ date: r.date, description: r.description, amount_rp: rp(r), kind: r.kind, category_id: isSpending(r.kind) ? r.category_id : null, learn: r.learn })),
      })
      onDone(chosen.map((r) => r.date).sort().at(-1)!.slice(0, 7))
    } catch (e) { setErr((e as Error).message); setBusy(false) }
  }

  return (
    <>
      <div className="bar"><button onClick={onClose}>‹ Zurück</button><b>{data.filename}</b>{!bank && <button onClick={flip}>Vorzeichen umkehren</button>}</div>
      {bank && <p className="notice">Minus ist Geld, das vom Konto weggeht. «Einkommen» zählt als Einnahme. «Übertrag» zählt gar nicht: für Kreditkartenrechnungen und eigene Konten, zum Beispiel Sparen.</p>}
      {bank ? (data.check?.ok
        ? <p className="notice good">✓ Die Buchungen ergeben genau die Veränderung des Saldos. Es fehlt nichts.</p>
        : <p className="notice warn">⚠ {data.check?.ok === null ? 'Die Datei enthält keinen Saldo, Vollständigkeit konnte nicht geprüft werden.' : 'Die Buchungen ergeben nicht die Veränderung des Saldos. Bitte mit dem Auszug vergleichen.'}</p>)
      : data.check?.ok
        ? <p className="notice good">✓ Die Summe von CHF {chf(data.check.sum_rp)} steht so auf der Abrechnung: «{data.check.line}»</p>
        : <p className="notice warn">⚠ Die gelesene Summe von CHF {chf(data.check?.sum_rp ?? 0)} steht nirgends als Total. Bitte mit der Abrechnung vergleichen.</p>}
      {issues > 0 && <p className="notice warn">⚠ {issues} Zeile{issues > 1 ? 'n' : ''} bitte prüfen, der Grund steht jeweils dabei.</p>}
      {data.warnings.length > 0 && <div className="notice warn"><ul>{data.warnings.map((w, i) => <li key={i}>{w}</li>)}</ul></div>}
      <div className="scroll card flush"><table className="rows review">
        <thead><tr><th><span className="sr">Übernehmen</span></th><th>Datum</th><th>Beschreibung</th><th>Art</th><th>Kategorie</th><th className="num">CHF</th></tr></thead>
        <tbody>{rows.map((r, i) => (
          <tr key={i} className={r.on ? '' : 'dim'}>
            <td><input type="checkbox" aria-label={`${r.description} übernehmen`} checked={r.on} onChange={(e) => set(i, { on: e.target.checked })} /></td>
            <td><input type="date" aria-label="Datum" value={r.date} onChange={(e) => set(i, { date: e.target.value })} /></td>
            <td><input className="wide" aria-label="Beschreibung" maxLength={200} value={r.description} onChange={(e) => set(i, { description: e.target.value })} />
              {r.issue && <small className="over">⚠ {r.issue}</small>}
              {r.duplicate && <small>{r.duplicate_of ? `${r.duplicate === 'sure' ? 'Schon von Hand eingetragen, wird übersprungen' : 'Evtl. schon von Hand eingetragen'}: ${r.duplicate_of}` : r.duplicate === 'sure' ? 'Schon vorhanden, wird übersprungen' : 'Evtl. schon vorhanden: gleicher Tag und Betrag'}</small>}</td>
            <td><select aria-label="Art" value={r.kind} onChange={(e) => setKind(i, e.target.value as Kind)}>{Object.entries(KINDS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></td>
            <td>{isSpending(r.kind) && <CategorySelect label="Kategorie" value={r.category_id} categories={categories} onChange={(c) => set(i, { category_id: c, learn: true })} />}</td>
            <td className="num"><input className="amt" aria-label="Betrag" aria-invalid={parseChf(r.text) === null} inputMode="decimal" value={r.text} onChange={(e) => set(i, { text: e.target.value })} /></td>
          </tr>))}</tbody>
      </table></div>
      {err && <p className="error" role="alert">{err}</p>}
      <div className="savebar">
        <span>{chosen.length} von {rows.length} Buchungen, Ausgaben CHF {chf(sum)}{income !== 0 && `, Einkommen CHF ${chf(income)}`}{invalid > 0 && <em className="over"> ⚠ {invalid} unvollständig</em>}</span>
        <button className="primary" disabled={busy || !chosen.length || invalid > 0} onClick={save}>Ins Budget übernehmen</button>
      </div>
    </>
  )
}
