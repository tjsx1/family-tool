import { useEffect, useMemo, useState } from 'react'
import { api, chf, chf0, day, useApi } from './lib'

type Item = { text: string; amount_rp: number; code: string; label: string; share: string | null; energy: string | null; kind: string; why: string; question: string }
type Receipt = { doc_id: number; title: string; date: string; url: string; total_rp: number | null; issue: string; items: Item[]; deduct_rp: number }
type Pay = { id: number; date: string; name: string; amount_rp: number; counts: boolean | null; already: boolean; deduct_rp: number; receipt: Receipt | null }
export type Upkeep = { items: Pay[]; unpaid: Receipt[]; reading: boolean; error: string; counted_rp: number; open_rp: number }
type Entry = { code: string; section: string; group: string; text: string; share: string | null; energy: string | null; rest: string }

const part = (share: string | null) => (share === null ? 'Anteil im Einzelfall' : share === '1' ? 'ganz abziehbar' : share === '0' ? 'nicht abziehbar' : `${share} abziehbar`)
const unsure = (r: Receipt) => r.issue !== '' || r.items.some((i) => i.question || i.share === null)

/** Beleg aus Paperless mit der Zuordnung zum Katalog, jede Position von Hand änderbar. */
function ReceiptView({ r, catalog, onCode }: { r: Receipt; catalog: Entry[]; onCode: (index: number, code: string) => void }) {
  const groups = useMemo(() => [...new Set(catalog.map((c) => c.section))].map((s) => catalog.filter((c) => c.section === s)), [catalog])
  return (
    <div className="receipt">
      <p className="small">📎 <a href={r.url} target="_blank" rel="noreferrer">{r.title}</a></p>
      {r.issue && <p className="notice warn small">⚠ {r.issue}. Bitte am Beleg prüfen.</p>}
      {r.items.map((i, n) => (
        <div key={n} className={`pos ${i.share === '0' ? 'no' : 'yes'}`}>
          <div className="subhead"><div><b>{i.text}</b></div><span className="num">{chf(i.amount_rp)}</span></div>
          <p><span className={`pill ${i.share === '0' ? '' : 'ok'}`}>{i.share === '0' ? '✕' : '✓'} {part(i.share)}</span>{i.energy && i.share !== '0' && <span className="pill ok">⚡ Energiesparen</span>}</p>
          <p className="muted">{i.code === 'keine' ? i.label : `Ziffer ${i.code.split(' ')[0]}, ${i.label}`}{i.share === '0' && i.kind.startsWith('Anlage') && ' (wertvermehrend)'}{i.why && `. ${i.why}`}</p>
          {i.question && <p className="question">❓ {i.question}</p>}
          <label>Eintrag im Katalog<select value={i.code} onChange={(e) => onCode(n, e.target.value)}>
            <option value="keine">Kein Hausunterhalt</option>
            {groups.map((g) => <optgroup key={g[0].section} label={`${g[0].section.split(' ')[0]} ${g[0].group}`}>{g.map((c) => <option key={c.code} value={c.code}>{c.text} ({part(c.share)})</option>)}</optgroup>)}
          </select></label>
          {i.question && <div className="subactions"><button onClick={() => onCode(n, i.code)}>✓ Einordnung stimmt</button></div>}
        </div>))}
    </div>)
}

const TOPICS: [string, string][] = [['🧱', 'Fassade'], ['🪟', 'Fenster'], ['🌂', 'Storen'], ['🏠', 'Dach'], ['🪵', 'Boden'], ['🍳', 'Küche'], ['🛁', 'Bad'], ['🔥', 'Heizung'], ['🔌', 'Elektr'], ['☀️', 'Photovoltaik'], ['🌳', 'Garten'], ['🛡️', 'Versicherung']]

function Catalog({ entries }: { entries: Entry[] }) {
  const [q, setQ] = useState('')
  const words = q.toLowerCase().split(/\s+/).filter(Boolean)
  const hits = words.length ? entries.filter((c) => words.every((w) => `${c.code} ${c.group} ${c.text}`.toLowerCase().includes(w))) : []
  const sections = [...new Set(hits.map((c) => c.section))]
  return (
    <section className="card">
      <h2>Was ist abziehbar?</h2>
      <p className="muted small">Abgrenzungskatalog Kanton Luzern, gültig ab Steuerperiode 2023, für selbst bewohnte Häuser. Die Anteile sind Faustregeln, mit guten Belegen geht auch eine andere Aufteilung.</p>
      <label>Suchen<input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="z.B. Fenster, Boden, Garten" /></label>
      <div className="examples">{TOPICS.map(([icon, t]) => <button key={t} aria-pressed={q === t} className={q === t ? 'primary' : ''} onClick={() => setQ(q === t ? '' : t)}>{icon} {t === 'Elektr' ? 'Elektrisch' : t}</button>)}</div>
      {words.length > 0 && !sections.length && <p className="muted">Nichts gefunden.</p>}
      {sections.map((s) => { const g = hits.filter((c) => c.section === s); return (
        <div key={s}><h3>{g[0].group} <small className="dimline">Ziffer {s.split(' ')[0]}</small></h3>
          <ul className="plain">{g.map((c) => <li key={c.code}><span className="grow">{c.text}</span><span className={`pill ${c.share === '0' ? '' : 'ok'}`}>{c.share === '0' ? '✕' : '✓'} {part(c.share)}</span></li>)}</ul></div>) })}
    </section>)
}

/** «BAUHAUS Oftringen Oftringen CHE» → «BAUHAUS Oftringen» */
const tidy = (name: string) => name.replace(/\s+(CHE|DEU)$/, '').replace(/(\S+)\s+\1$/, '$1')
const VIEWS = { vorschlag: '💡 Vorschläge', zaehlt: '✓ Zählt', bezahlt: '🔎 Ohne Zahlung', beleg: '📷 Ohne Beleg', nicht: '✕ Zählt nicht', katalog: '📖 Katalog' }
const HELP: Partial<Record<keyof typeof VIEWS, string>> = {
  vorschlag: 'Aus euren Paperless-Belegen, eingeordnet nach dem Luzerner Katalog. Gezählt wird erst, was ihr bestätigt.',
  bezahlt: 'Bar bezahlt, von jemand anderem bezahlt oder noch offen. Diese Belege zählen nicht automatisch. Habt ihr sie selber bezahlt, den Betrag unter «Prognose» bei «Unterhalt Haus, zusätzlich» eintragen.',
  beleg: 'Ohne Beleg lässt sich ein Einkauf nicht einordnen. Quittung in Paperless ablegen, dann erscheint der Vorschlag von selbst.',
}

export const clearNo = (p: Pay) => p.counts === null && p.receipt !== null && p.receipt.deduct_rp === 0 && !unsure(p.receipt)
export const isSuggestion = (p: Pay) => p.counts === null && p.receipt !== null && !clearNo(p)

export function TaxUpkeep({ year, data, reload }: { year: number; data: Upkeep; reload: () => void }) {
  const { data: catalog } = useApi<Entry[]>('unterhalt')
  const [view, setView] = useState<keyof typeof VIEWS>('vorschlag'), [open, setOpen] = useState<number | null>(null), [max, setMax] = useState(10), [msg, setMsg] = useState('')
  useEffect(() => { if (!data.reading) return; const t = setInterval(reload, 4000); return () => clearInterval(t) }, [data.reading, reload])
  const send = (p: Promise<unknown>) => void p.then(() => { setMsg(''); reload() }, (x: Error) => setMsg(`⚠ ${x.message}`))
  const set = (p: Pay, counts: boolean | null) => send(api(`upkeep/${p.id}`, 'PUT', { counts }))
  const receipt = (r: Receipt) => <ReceiptView r={r} catalog={catalog ?? []} onCode={(n, code) => send(api(`receipts/${r.doc_id}/${n}`, 'PUT', { code }))} />
  const differs = (p: Pay) => p.counts === true && p.receipt !== null && p.receipt.deduct_rp !== p.deduct_rp
  const lists: Partial<Record<keyof typeof VIEWS, Pay[]>> = {
    vorschlag: data.items.filter(isSuggestion), zaehlt: data.items.filter((p) => p.counts).sort((a, b) => Number(differs(b)) - Number(differs(a))),
    beleg: data.items.filter((p) => p.counts === null && !p.receipt), nicht: data.items.filter((p) => p.counts === false || clearNo(p)),
  }
  const sum = (l: Pay[]) => l.reduce((n, p) => n + (p.receipt ? p.receipt.deduct_rp : p.amount_rp), 0)
  const list = lists[view], count = (k: keyof typeof VIEWS) => (k === 'bezahlt' ? data.unpaid.length : lists[k]?.length)
  const verdict = (deduct: number, of: number) => <span className={`pill ${deduct ? 'ok' : ''}`}>{deduct ? (deduct < of ? `✓ ${chf(deduct)} abziehbar` : '✓ ganz abziehbar') : '✕ nicht abziehbar'}</span>
  const head = (id: number, name: string, date: string, amount: number | null, r: Receipt | null, pill: React.ReactNode) => (
    <button className="payhead" aria-expanded={open === id} disabled={!r} onClick={() => setOpen(open === id ? null : id)}>
      <span className="grow"><b>{name}</b><small>{day(date)}{r && r.items[0] && ` · ${r.items[0].text}`}{r && r.items.length > 1 && ` und ${r.items.length - 1} mehr`}</small><span className="pills">{pill}</span></span>
      <b className="num">{amount === null ? '–' : chf(amount)}</b>{r && <span className="chev" aria-hidden="true">›</span>}
    </button>)
  const row = (p: Pay) => {
    const name = tidy(p.name), label = `${name}, ${chf(p.amount_rp)}`, r = p.receipt
    return (
      <li key={p.id} className="pay">
        {head(p.id, name, p.date, p.amount_rp, r, <>
          {p.counts ? verdict(p.deduct_rp, p.amount_rp) : r && verdict(r.deduct_rp, p.amount_rp)}
          {r && unsure(r) && <span className="pill wait">❓ bitte prüfen</span>}{p.counts && !r && <span className="pill wait">📷 Beleg fehlt</span>}
          {p.already && <span className="pill wait">⚠ schon {year - 1} abgezogen</span>}</>)}
        {differs(p) && r && <p className="notice warn small">Laut Beleg und Katalog {r.deduct_rp ? `sind nur ${chf(r.deduct_rp)} abziehbar` : 'nicht abziehbar'}. <button onClick={() => set(p, r.deduct_rp > 0)} aria-label={`${label}: Vorschlag übernehmen`}>Vorschlag übernehmen</button></p>}
        {r && open === p.id && receipt(r)}
        <div className="subactions">{p.counts === null
          ? <><button className={r && r.deduct_rp > 0 ? 'primary' : ''} onClick={() => set(p, true)} aria-label={`${label}: zählt als Unterhalt`}>✓ Zählt{r && r.deduct_rp > 0 && r.deduct_rp < p.amount_rp ? ` mit ${chf(r.deduct_rp)}` : r && !r.deduct_rp ? ' trotzdem' : ''}</button>{!clearNo(p) && <button onClick={() => set(p, false)} aria-label={`${label}: zählt nicht`}>✕ Zählt nicht</button>}</>
          : <button onClick={() => set(p, null)} aria-label={`${label}: wieder offen`}>↩️ Wieder offen</button>}</div>
      </li>)
  }
  return (
    <>
      <div className="bigtiles">
        <div className="tile main plus"><span>✓ Zählt als Abzug {year}</span><b>CHF {chf0(data.counted_rp)}</b><small>{lists.zaehlt!.length} Zahlungen bestätigt</small></div>
        <div className="tile main violet"><span>💡 Möglich laut Belegen</span><b>CHF {chf0(sum(lists.vorschlag!))}</b><small>{lists.vorschlag!.length} Vorschläge warten auf euch</small></div>
      </div>
      <p role="status" className="status">{msg || (data.reading ? '⏳ Neue Belege werden gelesen …' : data.error && `⚠ ${data.error}`)}</p>
      <div className="examples" role="group" aria-label="Ansicht">
        {(Object.keys(VIEWS) as (keyof typeof VIEWS)[]).map((k) => <button key={k} className={k === view ? 'primary' : ''} aria-pressed={k === view} onClick={() => { setView(k); setOpen(null); setMax(10) }}>{VIEWS[k]}{count(k) !== undefined && ` ${count(k)}`}</button>)}
      </div>
      {view === 'katalog' ? <Catalog entries={catalog ?? []} /> : <section className="card">
        {HELP[view] && <p className="muted small">{HELP[view]}</p>}
        {count(view) === 0 && <p className="empty">{view === 'vorschlag' ? '🎉 Alles durchgesehen' : 'Nichts hier'}</p>}
        {list && <ul className="pays">{list.slice(0, max).map(row)}</ul>}
        {list && list.length > max && <button onClick={() => setMax(max + 20)}>Mehr zeigen ({list.length - max})</button>}
        {view === 'bezahlt' && <ul className="pays">{data.unpaid.map((r) => <li key={r.doc_id} className="pay">{head(-r.doc_id, r.title, r.date, r.total_rp, r, <>{verdict(r.deduct_rp, r.total_rp ?? 0)}{unsure(r) && <span className="pill wait">❓ bitte prüfen</span>}</>)}{open === -r.doc_id && receipt(r)}</li>)}</ul>}
      </section>}
    </>
  )
}
