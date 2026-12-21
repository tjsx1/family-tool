import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react'
import { APP_VERSION, IN_APP, api } from './lib'
import type { Doc } from './Docs'
import { LiveCamera } from './LiveCamera'

type Mode = 'farbe' | 'grau' | 'sw' | 'original'
type Pt = [number, number]
type Page = { id: number; photo: Blob; url: string; ratio: number; corners: Pt[]; found: boolean; mode: Mode; turns: number; out?: Blob; outUrl?: string; busy: boolean; raw?: boolean; error?: string }
type Job = { name: string; state: 'sendet' | 'wartet' | 'liest' | 'benennt' | 'fertig' | 'fehler'; text?: string; doc?: Doc }
const MODES: [Mode, string][] = [['farbe', 'Farbe'], ['grau', 'Grau'], ['sw', 'S/W'], ['original', 'Original']]
const SAYS: Record<Job['state'], string> = { sendet: '⏳ Wird gesendet', wartet: '⏳ Wartet auf Paperless', liest: '⏳ Text wird gelesen', benennt: '⏳ Wird benannt', fertig: '✅ Abgelegt', fehler: '⚠ Nicht abgelegt' }
const CORNERS = ['oben links', 'oben rechts', 'unten rechts', 'unten links'], LONG = 3500, MAX_PAGES = 60
const PHONE = matchMedia('(pointer: coarse)').matches
const isPdf = (f: File) => f.type === 'application/pdf' || /\.pdf$/i.test(f.name)
let nextId = 1

/** Verkleinert auf Scan-Grösse und dreht nach den Angaben der Kamera, dazu ein kleines Bild für die Kantensuche. Spart Wartezeit beim Hochladen. */
async function shrink(file: Blob, fits: boolean): Promise<{ photo: Blob; small: Blob; ratio: number }> {
  const bmp = await createImageBitmap(file, { imageOrientation: 'from-image' }).catch(() => { throw new Error('Dieses Bild lässt sich nicht öffnen. Bitte als JPEG oder PNG') })
  const ratio = bmp.width / bmp.height
  const draw = async (long: number, quality: number) => {
    const f = Math.min(1, long / Math.max(bmp.width, bmp.height)), c = document.createElement('canvas')
    c.width = Math.round(bmp.width * f); c.height = Math.round(bmp.height * f)
    c.getContext('2d')!.drawImage(bmp, 0, 0, c.width, c.height)
    const b = await new Promise<Blob | null>((r) => c.toBlob(r, 'image/jpeg', quality))
    if (!b) throw new Error('Das Bild liess sich nicht umwandeln')
    return b
  }
  try { return { photo: fits ? file : await draw(LONG, .9), small: await draw(1000, .85), ratio } } finally { bmp.close() }
}

async function render(p: Page): Promise<Blob> {
  const f = new FormData()
  f.append('photo', p.photo, 'foto.jpg'); f.append('corners', JSON.stringify(p.corners)); f.append('mode', p.mode); f.append('turns', String(p.turns))
  const r = await fetch('/api/scan/render', { method: 'POST', body: f }).catch(() => { throw new Error('Server nicht erreichbar') })
  if (!r.ok) throw new Error((await r.json().catch(() => null))?.detail ?? `Fehler ${r.status}`)
  return r.blob()
}

/** Vier Ecken ziehen, mit Lupe, weil der Finger die Ecke verdeckt. */
function Edges({ page, onChange }: { page: Page; onChange: (c: Pt[]) => void }) {
  const box = useRef<HTMLDivElement>(null), [held, setHeld] = useState<number | null>(null)
  const set = (i: number, x: number, y: number) => onChange(page.corners.map((c, k) => (k === i ? [Math.min(1, Math.max(0, x)), Math.min(1, Math.max(0, y))] : c)))
  const move = (i: number) => (e: PointerEvent) => { if (held !== i) return; const r = box.current!.getBoundingClientRect(); set(i, (e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height) }
  const key = (i: number) => (e: KeyboardEvent) => {
    const d = ({ ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] } as Record<string, Pt>)[e.key]
    if (d) { e.preventDefault(); set(i, page.corners[i][0] + d[0] * .004, page.corners[i][1] + d[1] * .004) }
  }
  const at = held === null ? null : page.corners[held], points = page.corners.map(([x, y]) => `${x * 100},${y * 100}`).join(' ')
  return (
    <div className="edges" ref={box} style={{ aspectRatio: page.ratio, '--r': page.ratio } as React.CSSProperties}>
      <img src={page.url} alt="Aufnahme" draggable={false} />
      <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true"><path d={`M0 0H100V100H0Z M${points.split(' ').join(' L')}Z`} fillRule="evenodd" /><polygon points={points} /></svg>
      {page.corners.map(([x, y], i) => <button key={i} aria-label={`Ecke ${CORNERS[i]}, mit den Pfeiltasten verschieben`} style={{ left: `${x * 100}%`, top: `${y * 100}%` }}
        onPointerDown={(e) => { e.currentTarget.setPointerCapture(e.pointerId); setHeld(i) }} onPointerMove={move(i)} onPointerUp={() => setHeld(null)} onPointerCancel={() => setHeld(null)} onKeyDown={key(i)} />)}
      {at && <div className="loupe" style={{ [at[0] < .5 ? 'right' : 'left']: 8, backgroundImage: `url(${page.url})`, backgroundSize: `${box.current!.clientWidth * 2.5}px ${box.current!.clientHeight * 2.5}px`,
        backgroundPosition: `${60 - at[0] * box.current!.clientWidth * 2.5}px ${60 - at[1] * box.current!.clientHeight * 2.5}px` }} />}
    </div>)
}

/** Dokument fotografieren oder Dateien übernehmen und als PDF in Paperless ablegen. */
export function Scan({ incoming, onClose, onStored, onOpen }: { incoming: File[]; onClose: () => void; onStored: () => void; onOpen: (d: Doc) => void }) {
  const ref = useRef<HTMLDialogElement>(null), camera = useRef<HTMLInputElement>(null), gallery = useRef<HTMLInputElement>(null), alive = useRef(true)
  const [pages, setPages] = useState<Page[]>([]), [pdfs, setPdfs] = useState<File[]>([]), [at, setAt] = useState(0), [edit, setEdit] = useState(false), [jobs, setJobs] = useState<Job[]>([]), [error, setError] = useState('')
  const [live, setLive] = useState(PHONE && !incoming.length), [noLive, setNoLive] = useState(!PHONE)   // am Computer lieber Dateien als Webcam
  const all = useRef(pages)
  all.current = pages
  const urls = useRef<string[]>([]), link = (b: Blob) => { const u = URL.createObjectURL(b); urls.current.push(u); return u }
  const page = pages[Math.min(at, pages.length - 1)], sending = jobs.some((j) => j.state !== 'fertig' && j.state !== 'fehler'), pending = pages.length + pdfs.length > 0 && !jobs.length

  useEffect(() => {
    alive.current = true
    const d = ref.current
    d?.showModal(); document.body.style.overflow = 'hidden'
    return () => { alive.current = false; document.body.style.overflow = ''; d?.close(); urls.current.forEach((u) => URL.revokeObjectURL(u)) }
  }, [])
  // Die Zurück-Taste schliesst zuerst das Eckenziehen, dann den Scanner. Ein angefangener Scan geht nicht aus Versehen verloren.
  const back = useRef(() => {})
  back.current = () => {
    if (live && pages.length) { setLive(false); history.pushState('scan', '') }
    else if (edit) { setEdit(false); history.pushState('scan', '') }
    else if (pending && !confirm('Scan verwerfen? Er ist noch nicht abgelegt.')) history.pushState('scan', '')
    else onClose()
  }
  useEffect(() => {
    const f = () => back.current()
    history.pushState('scan', ''); addEventListener('popstate', f)
    return () => removeEventListener('popstate', f)
  }, [])
  const leave = () => history.back()

  const patch = (id: number, x: Partial<Page>) => alive.current && setPages((l) => l.map((p) => (p.id === id ? { ...p, ...x } : p)))
  const refresh = async (p: Page) => {
    patch(p.id, { ...p, busy: true, error: undefined })
    const same = () => { const now = all.current.find((x) => x.id === p.id); return now && now.mode === p.mode && now.turns === p.turns && now.corners === p.corners }
    try { const out = await render(p); if (alive.current && same()) patch(p.id, { out, outUrl: link(out), busy: false }) }
    catch (e) { if (same()) patch(p.id, { busy: false, out: undefined, outUrl: undefined, error: (e as Error).message }) }
  }
  const liveNow = useRef(live)
  liveNow.current = live
  const photograph = () => { if (noLive) camera.current?.click(); else { if (jobs.length && !sending) { setJobs([]); setPages([]); setPdfs([]); setAt(0) } setError(''); setLive(true) } }
  const add = async (files: Blob[], shot?: { still: boolean; seen?: Pt[] }) => {
    setError('')
    if (jobs.length && !sending) { setJobs([]); setPages([]); setPdfs([]) }
    setPdfs((l) => [...l, ...files.filter((f): f is File => f instanceof File && isPdf(f))])
    for (const file of files.filter((f) => !(f instanceof File && isPdf(f)))) {
      if (all.current.length >= MAX_PAGES) return setError(`Mehr als ${MAX_PAGES} Seiten gehen nicht in ein Dokument. Leg diese zuerst ab.`)
      // Das Foto ist sofort zu sehen, Kante und Aufbereitung kommen nach.
      const raw: Page = { id: nextId++, photo: file, url: link(file), ratio: 1, corners: shot?.seen ?? [[0, 0], [1, 0], [1, 1], [0, 1]], found: true, mode: 'farbe', turns: 0, busy: true, raw: true }
      all.current = [...all.current, raw]   // zwei Seiten kurz nacheinander
      setPages((l) => { setAt(l.length); return [...l, raw] })
      try {
        const { photo, small, ratio } = await shrink(file, !!shot && !shot.still), f = new FormData()
        f.append('photo', small, 'foto.jpg')
        let { corners, found } = await api<{ corners: Pt[]; found: boolean }>('scan/detect', 'POST', f)
        if (!found && shot?.seen && !shot.still) { corners = shot.seen; found = true }   // im Sucher war die Kante noch da
        if (!alive.current) return
        if (!all.current.some((p) => p.id === raw.id)) continue   // inzwischen gelöscht
        const p: Page = { ...raw, photo, url: photo === file ? raw.url : link(photo), ratio, corners, found, raw: false }
        patch(p.id, p)
        if (!liveNow.current) setEdit(!found && files.length === 1)
        await refresh(p)
      } catch (e) { if (alive.current) { drop(raw.id); setError((e as Error).message) } }
    }
  }
  const taken = useRef<File[] | null>(null)
  useEffect(() => { if (incoming.length && taken.current !== incoming) { taken.current = incoming; setLive(false); void add(incoming) } }, [incoming])
  const pick = (el: HTMLInputElement) => { const f = [...(el.files ?? [])]; el.value = ''; if (f.length) void add(f) }

  const follow = async (i: number, task: string) => {
    const put = (x: Partial<Job>) => alive.current && setJobs((l) => l.map((j, k) => (k === i ? { ...j, ...x } : j)))
    let misses = 0
    for (let n = 0; n < 150; n++) {
      await new Promise((r) => setTimeout(r, 2000))
      try {
        const s = await api<{ state: Job['state']; text?: string; doc?: Doc }>(`scan/state/${task}`); misses = 0
        // Benennt sich nach zwei Minuten nichts, liegt das Dokument trotzdem im Archiv.
        if (s.state === 'benennt' && n > 60) s.state = 'fertig'
        put(s)
        if (s.state === 'fertig') return onStored()
        if (s.state === 'fehler') return
      } catch { if (++misses > 5) break }
    }
    put({ state: 'fertig', text: 'Gesendet. Das Einlesen dauert länger, schau später unter Dokumente nach.' })
  }
  const store = async () => {
    const sets: { name: string; files: [Blob, string][] }[] = pdfs.map((f) => ({ name: f.name, files: [[f, f.name]] }))
    if (pages.length) sets.push({ name: `Scan mit ${pages.length} ${pages.length === 1 ? 'Seite' : 'Seiten'}`, files: pages.map((p, i) => [p.out!, `${i + 1}.jpg`]) })
    setEdit(false); setJobs(sets.map((s) => ({ name: s.name, state: 'sendet' })))
    await Promise.all(sets.map(async (s, i) => {
      const f = new FormData()
      s.files.forEach(([b, n]) => f.append('files', b, n))
      try { const { task } = await api<{ task: string }>('scan/store', 'POST', f); await follow(i, task) }
      catch (e) { if (alive.current) setJobs((l) => l.map((j, k) => (k === i ? { ...j, state: 'fehler', text: (e as Error).message } : j))) }
    }))
  }
  const drop = (id: number) => { setPages((l) => l.filter((p) => p.id !== id)); setAt((n) => Math.max(0, n - 1)); setEdit(false) }
  const ready = pending && !edit && pages.every((p) => p.out && !p.busy)
  const failed = jobs.length > 0 && !sending && jobs.every((j) => j.state === 'fehler')

  return (
    <dialog ref={ref} className="viewer scan" aria-label="Dokument scannen" onCancel={(e) => { e.preventDefault(); leave() }}>
      <input ref={camera} type="file" accept="image/*" capture="environment" hidden onChange={(e) => pick(e.target)} />
      <input ref={gallery} type="file" accept="image/*,application/pdf" multiple hidden onChange={(e) => pick(e.target)} />
      <div className="viewhead"><div className="grow"><b>{live ? '📷 Scannen' : edit ? 'Ecken auf das Blatt ziehen' : jobs.length ? 'Ablage in Paperless' : '📷 Dokument scannen'}</b>
        {page && !jobs.length && !live && <small>Seite {Math.min(at, pages.length - 1) + 1} von {pages.length}{!page.found && ' · Blattkante nicht sicher erkannt, bitte prüfen'}</small>}</div>
        <button className="icon" aria-label="Schliessen" onClick={leave}>✕</button></div>

      {live && <LiveCamera count={pages.length} max={MAX_PAGES} onPage={(b, still, seen) => { setLive(false); liveNow.current = false; void add([b], { still, seen }) }} onFail={(why) => { setLive(false); setNoLive(true); setError(why) }}
        onDone={() => { setLive(false); setAt(Math.max(0, pages.findIndex((p) => !p.found))) }} />}
      {!live && <><div className={`stage ${edit ? 'editing' : ''}`} aria-live="polite">
        {error && <p className="notice warn small" role="alert">⚠ {error}</p>}
        {jobs.length > 0 ? <ul className="doclist jobs">{jobs.map((j, i) => <li key={i}><div><b>{j.doc?.title ?? j.name}</b><small>{SAYS[j.state]}{j.text ? ` · ${j.text}` : ''}</small></div>{j.doc && j.state === 'fertig' && <button className="open" onClick={() => onOpen(j.doc!)}>Ansehen</button>}</li>)}</ul>
          : page ? (edit ? <Edges page={page} onChange={(corners) => patch(page.id, { corners })} />
            : <div className="result">{page.outUrl ? <img className={page.busy ? 'busy' : ''} src={page.outUrl} alt={`Seite ${at + 1}, aufbereitet`} /> : page.error ? <p className="notice warn">⚠ {page.error}</p> : <><img src={page.url} alt={`Seite ${at + 1}, Aufnahme`} /><p className="prep">⏳ Wird aufbereitet …</p></>}</div>)
            : pdfs.length ? null
              : <div className="start"><span className="big" aria-hidden="true">📄</span><p>Leg das Blatt auf einen Untergrund, der sich abhebt, und fotografiere es ganz. Schräg oder mit Schatten ist kein Problem.</p>
                {IN_APP && APP_VERSION < 3 && <p className="notice warn small">Für die Live-Kamera braucht es die neue App. Öffne das Family Tool in Chrome und wähle im Menü «Android-App laden».</p>}</div>}
        {!jobs.length && pdfs.length > 0 && !edit && <ul className="doclist jobs">{pdfs.map((f, i) => <li key={i}><div><b>📕 {f.name}</b><small>{(f.size / 1048576).toLocaleString('de-CH', { maximumFractionDigits: 1, minimumFractionDigits: 1 })} MB · wird unverändert abgelegt</small></div><button className="open" onClick={() => setPdfs(pdfs.filter((_, k) => k !== i))}>Entfernen</button></li>)}</ul>}
      </div>

      {page && !jobs.length && !edit && <div className="tools">
        <div className="examples modes" role="group" aria-label="Darstellung">{MODES.map(([m, l]) => <button key={m} className={page.mode === m ? 'primary' : ''} aria-pressed={page.mode === m} disabled={page.raw} onClick={() => void refresh({ ...page, mode: m })}>{l}</button>)}</div>
        <div className="examples"><button disabled={page.raw} onClick={() => setEdit(true)}>⛶ Ecken</button><button disabled={page.raw} onClick={() => void refresh({ ...page, turns: (page.turns + 1) % 4 })}>↻ Drehen</button><button onClick={() => drop(page.id)}>🗑 Löschen</button></div>
        {pages.length > 1 && <div className="strip" role="group" aria-label="Seiten">{pages.map((p, i) => <button key={p.id} aria-label={`Seite ${i + 1}`} aria-current={p === page} onClick={() => setAt(i)}><img src={p.outUrl ?? p.url} alt="" /><span>{i + 1}</span></button>)}</div>}
      </div>}

      <div className="viewfoot scanfoot">
        {edit && page ? <><button onClick={() => patch(page.id, { corners: [[0, 0], [1, 0], [1, 1], [0, 1]] })}>Ganzes Bild</button><button className="primary" onClick={() => { setEdit(false); void refresh({ ...page, found: true }) }}>✓ Übernehmen</button></>
          : jobs.length ? <><button disabled={sending} onClick={() => { if (failed) setJobs([]); else { setJobs([]); setPages([]); setPdfs([]); setAt(0); if (!noLive) setLive(true) } }}>{failed ? 'Zurück zum Scan' : '📷 Nächstes Dokument'}</button><button className="primary" onClick={leave}>{sending ? 'Im Hintergrund weiter' : 'Fertig'}</button></>
            : <><button className={pending ? '' : 'primary'} onClick={photograph}>📷 {page ? 'Weitere Seite' : 'Foto aufnehmen'}</button><button onClick={() => gallery.current?.click()}>🖼️ {page ? 'Datei' : 'Datei wählen'}</button>
              {pending && <button className="primary" disabled={!ready} onClick={() => void store()}>✓ Ablegen</button>}</>}
      </div></>}
    </dialog>)
}
