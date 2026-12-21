import { useDeferredValue, useEffect, useMemo, useRef, useState } from 'react'
import { Chip } from './icons'
import { Scan } from './Scan'
import { IN_APP, api, day, monthName, useApi } from './lib'

export type Doc = { id: number; title: string; date: string; added: string; url: string; topic: string; people: string[]; sender: string; pages: number | null; old: boolean; tags: string[] }
type All = { docs: Doc[]; today: string; topics: { key: string; name: string }[] }

export const LOOK: Record<string, { icon: string; hue: number }> = {
  steuern: { icon: '🏛️', hue: 232 }, haus: { icon: '🏠', hue: 25 }, bank: { icon: '🏦', hue: 212 }, vorsorge: { icon: '🌅', hue: 28 }, lohn: { icon: '💰', hue: 145 }, schulden: { icon: '🔑', hue: 262 },
  gesundheit: { icon: '🩺', hue: 172 }, versicherung: { icon: '🛡️', hue: 250 }, einkauf: { icon: '🛍️', hue: 300 }, auto: { icon: '🚗', hue: 198 }, familie: { icon: '🧸', hue: 322 }, tiere: { icon: '🐈', hue: 45 }, rest: { icon: '📎', hue: 190 },
}
const STEP = 60, VIEW_KEY = 'dokumente-ansicht'
/** Handy und Android-App: kein PDF in der Seite, iOS zeigt dort nur die erste Seite und Android gar nichts. */
const compact = () => IN_APP || matchMedia('(max-width: 700px)').matches
const plural = (n: number) => `${n} ${n === 1 ? 'Dokument' : 'Dokumente'}`
const thumb = (d: Doc) => `/api/docs/${d.id}/thumb`

export function Viewer({ doc, look, nav, onClose, onSender }: { doc: Doc; look: { icon: string; hue: number }; nav: (step: number) => (() => void) | undefined; onClose: () => void; onSender?: (s: string) => void }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => { const d = ref.current; d?.showModal(); document.body.style.overflow = 'hidden'; return () => { document.body.style.overflow = ''; d?.close() } }, [])
  // Die Zurück-Taste schliesst das Dokument und verlässt nicht die Seite.
  const close = useRef(onClose)
  close.current = onClose
  useEffect(() => {
    const back = () => close.current()
    history.pushState('dokument', '')
    addEventListener('popstate', back)
    return () => removeEventListener('popstate', back)
  }, [])
  const prev = nav(-1), next = nav(1), small = compact(), leave = () => history.back()
  return (
    <dialog ref={ref} className={`viewer ${small ? 'small' : ''}`} aria-label={doc.title} onCancel={(e) => { e.preventDefault(); leave() }} onClick={(e) => { if (e.target === ref.current) leave() }}
      onKeyDown={(e) => { if (e.key === 'ArrowLeft') prev?.(); if (e.key === 'ArrowRight') next?.() }}>
      <div className="viewhead"><Chip look={look} /><div className="grow"><b>{doc.title}</b><small>{day(doc.date)}{doc.pages ? ` · ${doc.pages} ${doc.pages === 1 ? 'Seite' : 'Seiten'}` : ''}</small></div>
        <button className="icon" aria-label="Schliessen" onClick={leave}>✕</button></div>
      {!small && <iframe key={doc.id} src={`${doc.url}#navpanes=0&view=FitH`} title={doc.title} />}
      {small && <a className="bigthumb" href={doc.url} target="_blank" rel="noreferrer"><img src={thumb(doc)} alt="" /><span>Antippen zum Öffnen</span></a>}
      <div className="viewfoot">
        <div className="pills grow">{onSender && <button className="pill" onClick={() => { onSender(doc.sender); leave() }}>Alle von {doc.sender}</button>}{doc.tags.filter((t) => t.toLowerCase() !== doc.sender.toLowerCase()).slice(0, 6).map((t) => <span key={t} className="pill">{t}</span>)}</div>
        <div className="bar"><button disabled={!prev} onClick={prev} aria-label="Vorheriges Dokument">‹</button><button disabled={!next} onClick={next} aria-label="Nächstes Dokument">›</button><a className="btn" href={doc.url} target="_blank" rel="noreferrer">↗ In neuem Tab</a></div>
      </div>
    </dialog>)
}

/** Dateien, die in der Android-App mit «Teilen» oder «Öffnen mit» ankommen. Die App beantwortet diese Adressen selbst. */
function useInbox(onFiles: (f: File[]) => void) {
  const take = useRef(onFiles)
  take.current = onFiles
  useEffect(() => {
    const look = async () => {
      if (!IN_APP || !location.hash.startsWith('#dokumente/eingang')) return
      history.replaceState(null, '', '#dokumente')
      try {
        const list = (await (await fetch('/app-eingang/')).json()) as { name: string; type: string }[]
        const files = await Promise.all(list.map(async (x, i) => { const r = await fetch(`/app-eingang/${i}`); if (!r.ok) throw new Error(); return new File([await r.blob()], x.name, { type: x.type }) }))
        if (files.length) take.current(files)
      } catch { alert('Die Datei liess sich nicht übernehmen. Bitte nochmals teilen.') }
    }
    void look()
    addEventListener('hashchange', look)
    return () => removeEventListener('hashchange', look)
  }, [])
}

/** Alle Dokumente aus Paperless: nach Thema, Person oder Absender, mit Volltextsuche. */
export function Docs() {
  const { data, error, reload } = useApi<All>('docs')
  const [q, setQ] = useState(''), [topic, setTopic] = useState(''), [who, setWho] = useState(''), [sender, setSender] = useState('')
  const [old, setOld] = useState(false), [list, setList] = useState(() => localStorage.getItem(VIEW_KEY) !== 'kacheln'), [max, setMax] = useState(STEP), [open, setOpen] = useState<number | null>(null)
  const [scan, setScan] = useState<File[] | null>(null), [fresher, setFresher] = useState<Doc | null>(null)
  useInbox(setScan)
  const [hits, setHits] = useState<{ q: string; ids: number[]; failed?: boolean } | null>(null)
  const text = useDeferredValue(q.trim())
  useEffect(() => {
    if (text.length < 2) return setHits(null)
    const t = setTimeout(() => void api<number[]>(`docs/search?q=${encodeURIComponent(text)}`).then((ids) => setHits({ q: text, ids }), () => setHits({ q: text, ids: [], failed: true })), 300)
    return () => clearTimeout(t)
  }, [text])
  useEffect(() => setMax(STEP), [text, topic, who, sender, old])

  const found = useMemo(() => {
    const all = (data?.docs ?? []).filter((d) => old || !d.old)
    if (!text) return all
    // Treffer im Titel zuerst, dann was Paperless im Inhalt findet.
    const words = text.toLowerCase().split(/\s+/), inTitle = all.filter((d) => words.every((w) => `${d.title} ${d.sender} ${d.tags.join(' ')}`.toLowerCase().includes(w)))
    const seen = new Set(inTitle.map((d) => d.id)), by = new Map(all.map((d) => [d.id, d]))
    return [...inTitle, ...(hits?.q === text ? hits.ids : []).filter((i) => !seen.has(i)).flatMap((i) => by.get(i) ?? [])]
  }, [data, old, text, hits])
  if (error && !data) return <div className="notice warn" role="alert"><p>⚠ {error}</p><button onClick={reload}>Nochmals versuchen</button></div>
  if (!data) return <p className="muted">Dokumente werden geladen …</p>

  // Jede Auswahl zählt, was mit den anderen Filtern übrig bleibt. So führt kein Klick ins Leere.
  const pass = (d: Doc, skip = '') => (skip === 'topic' || !topic || d.topic === topic) && (skip === 'who' || !who || d.people.includes(who)) && (skip === 'sender' || !sender || d.sender === sender)
  const count = (skip: string, is: (d: Doc) => boolean) => found.filter((d) => pass(d, skip) && is(d)).length
  const docs = found.filter((d) => pass(d)), shown = docs.slice(0, max), filtered = Boolean(topic || who || sender || text)
  const years = [...new Set(data.docs.map((d) => d.date.slice(0, 4)))].sort()
  const people = [...new Set(data.docs.flatMap((d) => d.people))], senders = [...new Set(found.filter((d) => pass(d, 'sender')).map((d) => d.sender))].sort((a, b) => a.localeCompare(b, 'de'))
  const since = new Date(+new Date(data.today) - 30 * 864e5).toISOString().slice(0, 10), fresh = data.docs.filter((d) => d.added >= since && !d.old).length
  const name = (k: string) => data.topics.find((t) => t.key === k)?.name ?? '', look = (d: Doc) => LOOK[d.topic] ?? LOOK.rest
  const size = (k: string) => data.docs.filter((d) => d.topic === k).length   // feste Reihenfolge, auch wenn gefiltert ist
  const show = (asList: boolean) => { setList(asList); localStorage.setItem(VIEW_KEY, asList ? 'liste' : 'kacheln') }
  const reset = () => { setQ(''); setTopic(''); setWho(''); setSender('') }
  const hiddenOld = data.docs.filter((d) => d.old).length
  const groups: [string, Doc[]][] = []
  for (const d of shown) {
    const g = text ? '' : monthName(d.date.slice(0, 7))
    if (groups.at(-1)?.[0] === g) groups.at(-1)![1].push(d)
    else groups.push([g, [d]])
  }
  const at = docs.findIndex((d) => d.id === open), current = at >= 0 ? docs[at] : undefined
  const sub = (d: Doc) => [d.sender, text || list ? day(d.date) : d.date.slice(8) + '.' + d.date.slice(5, 7) + '.'].join(' · ')
  return (
    <>
      <div className="hero finder"><div className="grow">
        <h2>{plural(found.length && !text ? found.length : data.docs.filter((d) => old || !d.old).length)} an einem Ort</h2>
        <p className="small">{fresh > 0 ? `${fresh} neu in den letzten 30 Tagen` : 'Alles aus Paperless'}, {new Set(data.docs.map((d) => d.sender)).size} Absender, {years[0]} bis {years.at(-1)}</p>
        <input type="search" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Dokumente durchsuchen" placeholder="🔍 Suchen, auch im Inhalt" /></div>
        <button className="scanbtn" onClick={() => setScan([])}>📷 Scannen</button></div>
      {hits?.failed && hits.q === text && <p className="notice warn small">Die Suche im Inhalt klappt gerade nicht, gezeigt werden nur Treffer im Titel.</p>}

      <div className="topics" role="group" aria-label="Thema">{data.topics.map((t) => ({ ...t, n: count('topic', (d) => d.topic === t.key) })).filter((t) => t.n || t.key === topic).sort((a, b) => Number(a.key === 'rest') - Number(b.key === 'rest') || size(b.key) - size(a.key)).map((t) => (
        <button key={t.key} aria-pressed={topic === t.key} style={{ '--h': LOOK[t.key]?.hue ?? 190 } as React.CSSProperties} onClick={() => setTopic(topic === t.key ? '' : t.key)}><Chip look={LOOK[t.key] ?? LOOK.rest} /><span><b>{t.name}</b><small>{plural(t.n)}</small></span></button>))}</div>

      <section className="card filters">
        <div className="filterrow">
          <div className="examples" role="group" aria-label="Person">{people.filter((p) => p === who || count('who', (d) => d.people.includes(p))).map((p) => <button key={p} className={who === p ? 'primary' : ''} aria-pressed={who === p} onClick={() => setWho(who === p ? '' : p)}>{p} {count('who', (d) => d.people.includes(p))}</button>)}</div>
          <select aria-label="Absender" value={sender} onChange={(e) => setSender(e.target.value)}><option value="">Alle Absender</option>{(sender && !senders.includes(sender) ? [sender, ...senders] : senders).map((s) => <option key={s}>{s}</option>)}</select>
          {hiddenOld > 0 && <label className="check"><input type="checkbox" checked={old} onChange={(e) => setOld(e.target.checked)} />Alte Versionen und Duplikate ({hiddenOld})</label>}
        </div>
      </section>

      <div className="title resulthead"><p role="status"><b>{plural(docs.length)}</b>{[name(topic), who, sender].filter(Boolean).map((x) => ` · ${x}`).join('')} {filtered && <button className="link" onClick={reset}>Filter löschen</button>}</p>
        <div className="bar" role="group" aria-label="Darstellung"><button className={list ? 'primary' : ''} aria-pressed={list} onClick={() => show(true)}>☰ Liste</button><button className={list ? '' : 'primary'} aria-pressed={!list} onClick={() => show(false)}>▦ Kacheln</button></div></div>
      {docs.length === 0 && <p className="empty">🔍 Nichts gefunden</p>}
      {groups.map(([g, l], i) => (
        <section key={`${g}${i}`} className="docgroup">{g && <h3>{g}</h3>}
          {list ? <ul className="doclist">{l.map((d) => <li key={d.id}><button onClick={() => setOpen(d.id)}><Chip look={look(d)} /><span className="grow"><b>{d.title}</b><small>{sub(d)}{d.old && ' · alte Version oder Duplikat'}</small></span><span className="chev" aria-hidden="true">›</span></button></li>)}</ul>
            : <div className="docgrid">{l.map((d) => <button key={d.id} className={d.old ? 'isold' : ''} onClick={() => setOpen(d.id)}><span className="sheet"><img src={thumb(d)} alt="" loading="lazy" /><Chip look={look(d)} />{(d.pages ?? 1) > 1 && <span className="pill">{d.pages} S.</span>}</span><span className="doctext"><b>{d.title}</b><small>{sub(d)}</small></span></button>)}</div>}
        </section>))}
      {docs.length > max && <p><button onClick={() => setMax(max + STEP)}>Mehr zeigen ({docs.length - max})</button></p>}
      {scan && <Scan incoming={scan} onClose={() => { setScan(null); reload() }} onStored={reload} onOpen={setFresher} />}
      {fresher && <Viewer doc={fresher} look={look(fresher)} onClose={() => setFresher(null)} nav={() => undefined} />}
      {current && <Viewer doc={current} look={look(current)} onClose={() => setOpen(null)} onSender={(s) => { reset(); setSender(s) }} nav={(s) => (docs[at + s] ? () => setOpen(docs[at + s].id) : undefined)} />}
    </>
  )
}
