import { useEffect, useRef, useState, type FormEvent } from 'react'
import { LOOK, type Doc } from './Docs'
import { Chip } from './icons'
import { WHO, api, day, home } from './lib'

type Action = { id: number; text: string }
type Msg = { role: 'user' | 'assistant'; content: string; actions?: Action[]; unknown?: string[]; docs?: Doc[]; failed?: boolean; ask?: boolean; ids?: number[] }
type Event = { type: 'step' | 'answer' | 'error'; text: string; actions?: Action[]; undone?: number[]; unknown?: string[]; docs?: Doc[] }

const EXAMPLES = ['Ich suche die Quittung für …', 'Ich suche ein Dokument: …', 'Was kosten unsere Versicherungen pro Monat?', 'Wie viel geben wir pro Monat bei Coop aus?', 'Was kommt im Januar alles auf uns zu?', 'Ich habe gerade … Franken via TWINT von … bekommen']
const KEY = 'family-chat'
/** Gezeigte Dokumente gehören zum Verlauf, damit «das zweite» eine klare Frage ist. */
const said = (m: Msg) => m.content.slice(0, 7000) + (m.docs?.length ? '\n' + m.docs.map((d) => `${d.title.slice(0, 80)} [[${d.id}]]`).join('\n') : '')
  + (m.ids?.length ? '\n(' + m.ids.map((id, i) => `${i + 1}. = nr ${id}`).join(', ') + ')' : '')
const load = (): Msg[] => { try { return JSON.parse(sessionStorage.getItem(KEY) ?? '[]') } catch { return [] } }

/** Nur fett, Listen und Tabellen. Alles wird als Text gesetzt, nie als HTML. */
function Rich({ text }: { text: string }) {
  const bold = (s: string) => s.split(/\*\*(.+?)\*\*/g).map((x, i) => (i % 2 ? <b key={i}>{x}</b> : x))
  const blocks: React.ReactNode[] = [], lines = text.split('\n')
  for (let i = 0; i < lines.length; i++) {
    const at = i, take = (re: RegExp) => { const out = []; while (i < lines.length && re.test(lines[i])) out.push(lines[i++]); i--; return out }
    if (/^\s*\|/.test(lines[i])) {
      const rows = take(/^\s*\|/).filter((l) => !/^[\s|:-]+$/.test(l)).map((l) => l.trim().replace(/^\||\|$/g, '').split('|').map((c) => c.trim()))
      const num = (c: string) => /^[*\s]*(CHF |Fr\. )?[−+-]?\d[\d'’.]*[*\s]*$/.test(c)
      blocks.push(<div key={at} className="scroll"><table><thead><tr>{rows[0].map((c, k) => <th key={k} className={rows[1] && num(rows[1][k] ?? '') ? 'num' : ''}>{bold(c)}</th>)}</tr></thead>
        <tbody>{rows.slice(1).map((r, j) => <tr key={j}>{r.map((c, k) => <td key={k} className={num(c) ? 'num' : ''}>{bold(c)}</td>)}</tr>)}</tbody></table></div>)
    } else if (/^\s*([-*•]|\d+\.)\s/.test(lines[i])) blocks.push(<ul key={at}>{take(/^\s*([-*•]|\d+\.)\s/).map((l, j) => <li key={j}>{bold(l.replace(/^\s*([-*•]|\d+\.)\s/, ''))}</li>)}</ul>)
    else if (lines[i].trim()) blocks.push(<p key={at}>{bold(lines[i].replace(/^#+\s/, ''))}</p>)
  }
  return <>{blocks}</>
}

/** Ganz nach unten, damit die letzte Nachricht über dem klebenden Eingabefeld steht und nicht dahinter. */
const toEnd = () => scrollTo(0, document.documentElement.scrollHeight)

export function Chat({ ask = 0 }: { ask?: number }) {
  const [msgs, setMsgs] = useState<Msg[]>(load), [text, setText] = useState(''), [step, setStep] = useState<string | null>(null)
  const [person, setPerson] = useState(localStorage.getItem(WHO) ?? home().person), [undone, setUndone] = useState<number[]>(() => JSON.parse(sessionStorage.getItem(KEY + '-undone') ?? '[]'))
  const [msg, setMsg] = useState(''), alive = useRef(true), box = useRef<HTMLTextAreaElement>(null)
  useEffect(() => { alive.current = true; return () => { alive.current = false } }, [])
  useEffect(() => { sessionStorage.setItem(KEY, JSON.stringify(msgs)); if (msgs.length) requestAnimationFrame(toEnd) }, [msgs, step])   // nach dem Seitenwechsel, der nach oben scrollt
  useEffect(() => sessionStorage.setItem(KEY + '-undone', JSON.stringify(undone)), [undone])
  // Tastatur klappt auf: der sichtbare Teil wird kleiner, das Ende des Gesprächs soll über dem Feld bleiben.
  useEffect(() => {
    let height = innerHeight, frame = 0
    const f = () => {
      const smaller = innerHeight < height
      height = innerHeight
      if (smaller && document.activeElement === box.current) { cancelAnimationFrame(frame); frame = requestAnimationFrame(toEnd) }
    }
    addEventListener('resize', f)
    return () => { removeEventListener('resize', f); cancelAnimationFrame(frame) }
  }, [])
  const busy = step !== null, asked = useRef(0)
  // Meldung «Was war das?» angetippt: der Chat fragt zuerst. Läuft noch eine Antwort, wartet die Frage.
  useEffect(() => {
    if (!ask || busy || asked.current === ask) return
    asked.current = ask
    history.replaceState(null, '', '#chat')   // sonst wäre der nächste Tipp dieselbe Adresse und täte nichts
    api<{ text: string; ids: number[] }>('chat/open').then((q) => setMsgs((m) => [...(m.at(-1)?.ask ? m.slice(0, -1) : m), { role: 'assistant', content: q.text, ask: true, ids: q.ids }]),
      (e: Error) => setMsg(`⚠ ${e.message}`))
  }, [ask, busy])

  const send = async (q: string) => {
    if (!q.trim() || busy) return
    const all: Msg[] = [...msgs, { role: 'user', content: q.trim() }]
    const finish = (m: Msg) => { const next = [...all, m]; sessionStorage.setItem(KEY, JSON.stringify(next)); if (alive.current) { setMsgs(next); setStep(null) } }
    setMsgs(all); setText(''); setMsg(''); setStep('Qwen denkt nach')
    try {
      // Fehlgeschlagene Antworten sind nicht Teil des Gesprächs; es muss mit einer Frage beginnen.
      // Vor der Frage aus einer Meldung steht der Tipp darauf, sonst fiele sie am Anfang weg und Qwen wüsste nicht, was «das erste» ist.
      const history = all.filter((m) => !m.failed).slice(-11).flatMap((m): Msg[] => m.ask ? [{ role: 'user', content: 'Welche Zahlungen sind noch offen?' }, m] : [m]).slice(-19)
      while (history[0]?.role === 'assistant') history.shift()
      const r = await fetch('/api/chat', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ person, messages: history.map((m) => ({ role: m.role, content: said(m) })) }) })
      if (!r.ok || !r.body) throw new Error()
      const reader = r.body.getReader(), dec = new TextDecoder()
      let buf = '', got = false
      for (;;) {
        const { done, value } = await reader.read()
        buf += dec.decode(value, { stream: !done })
        const lines = buf.split('\n'); buf = lines.pop()!
        for (const l of lines.filter(Boolean)) {
          const e = JSON.parse(l) as Event
          if (e.type === 'step') { if (alive.current) setStep(e.text); continue }
          got = true
          if (e.undone?.length) setUndone((u) => [...u, ...e.undone!])
          finish({ role: 'assistant', content: e.text, actions: e.actions, unknown: e.unknown, docs: e.docs, failed: e.type === 'error' })
        }
        if (done) break
      }
      if (!got) throw new Error()
    } catch { finish({ role: 'assistant', content: 'Die Verbindung ist abgebrochen. Schau unter Buchungen nach, ob schon etwas eingetragen wurde.', failed: true }) }
  }
  const undo = (a: Action) => void api(`chat/undo/${a.id}`, 'POST').then(() => setUndone((u) => [...u, a.id]), (e: Error) => setMsg(`⚠ ${e.message}`))

  return (
    <section className="chat">
      <div className="bar">{home().adults.length > 1 && <label className="who">Ich bin<select value={person} disabled={busy} onChange={(e) => { setPerson(e.target.value); localStorage.setItem(WHO, e.target.value) }}>{home().adults.map((a) => <option key={a}>{a}</option>)}</select></label>}
        {msgs.length > 0 && <button disabled={busy} onClick={() => { setMsgs([]); setMsg('') }}>Neues Gespräch</button>}</div>
      {!msgs.length && <div className="card"><h2>👋 Frag mich etwas oder sag mir, was passiert ist</h2>
        <p className="muted small">Ich schaue in euren Zahlen nach, trage Zahlungen ein und finde Dokumente und Quittungen. Das Sprachmodell bestimmst du selbst in der Datei .env.</p>
        <div className="examples">{EXAMPLES.map((x) => <button key={x} onClick={() => { if (x.includes('…')) { setText(x); box.current?.focus() } else void send(x) }}>{x}</button>)}</div></div>}
      <div className="msgs" aria-live="polite">
        {msgs.map((m, i) => <div key={i} className={`msg ${m.role}${m.failed ? ' failed' : ''}`}>
          {m.role === 'user' ? <p>{m.content}</p> : <Rich text={m.content} />}
          {!!m.docs?.length && <ul className="doclist">{m.docs.map((d) => <li key={d.id}><a className="doclink" href={d.url} target="_blank" rel="noreferrer"><Chip look={LOOK[d.topic] ?? LOOK.rest} /><span className="grow"><b>{d.title}</b><small>{d.sender} · {day(d.date)}</small><span className="open">↗ Öffnen</span></span></a></li>)}</ul>}
          {m.actions?.map((a) => { const off = undone.includes(a.id); return <div key={a.id} className={off ? 'did off' : 'did'}><span>{off ? '↩️ Zurückgenommen: ' : '✅ '}{a.text}</span>{!off && <button onClick={() => undo(a)}>↩️ Rückgängig</button>}</div> })}
          {!!m.unknown?.length && <p className="small over">⚠ Nicht in den Daten gefunden, bitte prüfen: {m.unknown.join(', ')}</p>}
        </div>)}
        {busy && <div className="msg assistant wait">⏳ {step} …</div>}
      </div>
      <p role="status" className="status">{msg}</p>
      <form className="ask" onSubmit={(e: FormEvent) => { e.preventDefault(); void send(text) }}>
        <textarea ref={box} rows={2} maxLength={2000} aria-label="Nachricht" placeholder="Frage, Zahlung oder gesuchte Quittung" value={text} onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void send(text) } }} />
        <button className="primary" disabled={busy || !text.trim()}>Senden</button>
      </form>
    </section>
  )
}
