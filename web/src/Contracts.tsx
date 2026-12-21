import { useEffect, useState } from 'react'
import { api, chf, day, monthName, useApi, type Category, type Interval, type Preset } from './lib'
import { Form } from './RecurringForm'

type Doc = { id: number; title: string; date: string; url: string; used?: boolean }
type Read = { doc: Doc; warnings: string[]; quote: string; name: string; amount_rp: number | null; interval: Interval; due_month: number; start_month: string | null; end_month: string | null
  category_id: number | null; existing: { id: number; name: string; amount_rp: number; linked: boolean; start_month: string }[]; match_text: string; last_paid: string | null }

/** Dokument wählen → Qwen liest Betrag und Rhythmus → Formular prüfen und speichern. */
export function Contracts({ categories, onDone, onClose }: { categories: Category[]; onDone: () => void; onClose: () => void }) {
  const [text, setText] = useState('')
  const [q, setQ] = useState('')
  useEffect(() => { const t = setTimeout(() => setQ(text), 400); return () => clearTimeout(t) }, [text])
  const { data, error, reload } = useApi<Doc[]>(`contracts?q=${encodeURIComponent(q)}`)
  const [busy, setBusy] = useState<number | null>(null)
  const [read, setRead] = useState<Read | null>(null)
  const [msg, setMsg] = useState('')
  const open = async (d: Doc) => {
    setBusy(d.id); setMsg('')
    try { setRead(await api<Read>(`contracts/${d.id}/read`, 'POST')) } catch (e) { setMsg(`⚠ ${(e as Error).message}`) }
    setBusy(null)
  }
  const saved = (m: string) => { setRead(null); setMsg(m); reload(); onDone() }
  const now = new Date().toISOString().slice(0, 7)
  const preset = (r: Read): Preset => ({
    kind: 'expense', name: r.name, person: '', amount_rp: r.amount_rp, interval: r.interval, due_month: r.due_month,
    // Ab der letzten Zahlung, sonst zählten ältere Buchungen mit anderem Betrag doppelt.
    start_month: r.last_paid?.slice(0, 7) ?? (r.start_month && r.start_month > now ? r.start_month : now),
    end_month: null, category_id: r.category_id, match_text: r.match_text, match_amount: !!r.match_text, is_sub: false, doc_id: r.doc.id,
    note: r.end_month ? `Vertrag bis ${r.end_month.slice(5)}.${r.end_month.slice(0, 4)}` : '',
  })
  return (
    <section className="card found">
      <div className="title"><h2>📄 Vertrag aus Paperless</h2><button onClick={onClose}>Schliessen</button></div>
      <p role="status" className="status">{busy ? '🤖 Qwen liest das Dokument, das dauert ein paar Sekunden …' : msg}</p>
      {read ? (
        <>
          <p><a href={read.doc.url} target="_blank" rel="noreferrer">📄 {read.doc.title}</a></p>
          {read.quote && <p className="notice small">Textstelle im Dokument: «{read.quote}»</p>}
          {read.warnings.map((w) => <p key={w} className="notice warn small">⚠ {w}</p>)}
          {read.last_paid && <p className="muted small">Passende Zahlung gefunden: «{read.match_text}», zuletzt am {day(read.last_paid)}. Sie wird nicht doppelt gezählt.</p>}
          {read.existing.length > 0 && <div className="notice warn small"><b>Vielleicht schon erfasst:</b><ul>{read.existing.map((x) => (
            <li key={x.id}>{x.name}, {chf(x.amount_rp)} {x.linked ? '(schon verknüpft)' : <button onClick={() => void api(`recurring/${x.id}/doc`, 'PUT', { doc_id: read.doc.id }).then(() => saved(`✅ Dokument mit «${x.name}» verknüpft`), (e: Error) => setMsg(`⚠ ${e.message}`))}>🔗 Nur Dokument verknüpfen</button>}
              {read.amount_rp && read.amount_rp !== x.amount_rp && read.start_month && read.start_month > x.start_month && <> <button className="primary" onClick={() => void api(`recurring/${x.id}/change`, 'POST', { from_month: read.start_month, amount_rp: read.amount_rp, doc_id: read.doc.id }).then(() => saved(`✅ «${x.name}» kostet ab ${monthName(read.start_month!)} neu ${chf(read.amount_rp!)}`), (e: Error) => setMsg(`⚠ ${e.message}`))}>🔄 Ab {monthName(read.start_month)} neu {chf(read.amount_rp)}</button></>}</li>))}</ul></div>}
          <Form key={read.doc.id} edit={{ kind: 'expense', preset: preset(read) }} categories={categories} onDone={() => saved(`✅ «${read.name}» gespeichert`)} onCancel={() => setRead(null)} />
        </>
      ) : (
        <>
          <input type="search" className="wide" value={text} onChange={(e) => setText(e.target.value)} placeholder="In ganz Paperless suchen, z. B. Heizöl oder Serafe" aria-label="Paperless durchsuchen" />
          {error && <p className="error" role="alert">{error}</p>}
          {!data && !error && <p className="muted">Lädt …</p>}
          {data?.length === 0 && <p className="muted">Nichts gefunden.</p>}
          <ul className="plain pick">{(data ?? []).map((d) => (
            <li key={d.id}><div className="doc"><a href={d.url} target="_blank" rel="noreferrer">{d.title}</a><small>{day(d.date)}{d.used && ' · ✅ schon verknüpft'}</small></div>
              <button disabled={busy !== null} onClick={() => void open(d)}>{busy === d.id ? '⏳' : '➕'} Auslesen</button></li>))}</ul>
        </>
      )}
    </section>
  )
}
