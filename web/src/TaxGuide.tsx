import { useState } from 'react'
import { Chip } from './icons'
import { api, chf0 } from './lib'

type Row = { key: string; name: string; last: number | null; now: number | null; note: string }
type Link = { title: string; url: string }
type Step = { key: string; name: string; rows: Row[]; todo: string; need: { name: string; where: string; when: string }[]; done: boolean; have: Link[]; missing: Link[]; has_docs: boolean }
export type Guide = { year: number; paperless: boolean; sections: Step[] }

const LOOK: Record<string, { icon: string; hue: number }> = {
  start: { icon: '🚀', hue: 262 }, kinder: { icon: '🧸', hue: 322 }, lohn: { icon: '💰', hue: 145 }, beruf: { icon: '🚗', hue: 198 }, schulden: { icon: '🔑', hue: 262 }, vorsorge: { icon: '🌅', hue: 28 },
  kasse: { icon: '🩺', hue: 172 }, haus: { icon: '🏠', hue: 25 }, konten: { icon: '🏦', hue: 212 }, spenden: { icon: '💝', hue: 350 }, ende: { icon: '🏁', hue: 92 },
}

export function Ring({ done, total }: { done: number; total: number }) {
  const c = 2 * Math.PI * 42
  return (
    <svg className="ring" viewBox="0 0 100 100" role="img" aria-label={`${done} von ${total} Schritten erledigt`}>
      <circle cx="50" cy="50" r="42" /><circle cx="50" cy="50" r="42" className="on" strokeDasharray={`${(c * done) / total} ${c}`} transform="rotate(-90 50 50)" opacity={done ? 1 : 0} />
      <text x="50" y="50" dy=".35em" textAnchor="middle">{done}/{total}</text>
    </svg>)
}

/** Vorjahr und neuer Stand nebeneinander, mit der Veränderung. */
function Compare({ r, year, count }: { r: Row; year: number; count: boolean }) {
  const show = (n: number | null) => (n === null ? '–' : count ? String(n) : chf0(n * 100))
  const diff = r.last !== null && r.now !== null ? r.now - r.last : 0
  return (
    <div className="cmp">
      <div className="cmpname"><b>{r.name}</b>{r.note && <small>{r.note}</small>}</div>
      <div className="cmpval"><small>{year - 1}</small><span>{show(r.last)}</span></div>
      <span className="arrow" aria-hidden="true">→</span>
      <div className="cmpval now"><small>{year}</small><span>{r.now === null ? 'offen' : show(r.now)}</span>{diff !== 0 && <small>{diff > 0 ? '+' : '−'}{show(Math.abs(diff))}</small>}</div>
    </div>)
}

/** Ausfüllhilfe für die nächste Steuererklärung, Vergleich mit der letzten aus eTax. */
export function TaxGuide({ data, onChange }: { data: Guide; onChange: () => void }) {
  const next = data.sections.find((x) => !x.done)
  const [open, setOpen] = useState<string | null>(null), [msg, setMsg] = useState('')
  const done = data.sections.filter((x) => x.done).length, missing = data.sections.reduce((n, s) => n + s.missing.length, 0)
  const toggle = (s: Step) => void api(`taxguide/${data.year}/${s.key}`, 'PUT', { done: !s.done }).then(() => {
    setMsg('')
    if (!s.done) setOpen(data.sections.find((x) => !x.done && x.key !== s.key)?.key ?? null)   // gleich weiter zum nächsten Schritt
    onChange()
  }, (e: Error) => setMsg(`⚠ ${e.message}`))
  const upload = (file?: File) => {
    if (!file) return
    const f = new FormData()
    f.append('file', file)
    setMsg('Wird hochgeladen …')
    api<{ year: number }>('taxguide/file', 'POST', f).then((r) => { setMsg(`Steuererklärung ${r.year} gespeichert.`); onChange() }, (e: Error) => setMsg(`⚠ ${e.message}`))
  }
  return (
    <>
      <div className="hero">
        <Ring done={done} total={data.sections.length} />
        <div className="grow"><h2>Steuererklärung {data.year}</h2>
          <p>{next ? <>Als Nächstes: <b>{next.name}</b></> : 'Alles erledigt 🎉'}</p>
          {missing > 0 && <p className="small">{missing} Belege vom Vorjahr fehlen für {data.year} noch. Die meisten kommen im Januar.</p>}</div>
        {next && <button onClick={() => { setOpen(next.key); document.getElementById(`step-${next.key}`)?.scrollIntoView({ block: 'start' }) }}>{done ? 'Weiter' : 'Los gehts'} →</button>}
      </div>
      {!data.paperless && <p className="notice warn small">Paperless ist gerade nicht erreichbar, darum fehlt der Stand der Belege.</p>}
      <p role="status" className="status">{msg}</p>
      <ol className="steps">
        {data.sections.map((s, i) => {
          const on = open === s.key
          return (
            <li key={s.key} id={`step-${s.key}`} className={`${s.done ? 'done' : ''} ${s === next ? 'next' : ''}`}>
              <span className="dot" aria-hidden="true">{s.done ? '✓' : i + 1}</span>
              <div className="stepcard">
                <button className="stephead" aria-expanded={on} onClick={() => setOpen(on ? null : s.key)}>
                  <Chip look={LOOK[s.key] ?? { icon: '📎', hue: 190 }} /><span className="grow"><b>{s.name}</b></span>
                  {s.done ? <span className="pill ok">✓ Erledigt</span> : <>{s.have.length > 0 && <span className="pill ok">📄 {s.have.length} da</span>}{s.missing.length > 0 && <span className="pill wait">{s.missing.length} fehlen</span>}</>}
                  <span className="chev" aria-hidden="true">›</span>
                </button>
                {on && <div className="stepbody">
                  <p className="todo">{s.todo}</p>
                  {s.rows.length > 0 && <div>{s.rows.map((r) => <Compare key={r.key} r={r} year={data.year} count={s.key === 'kinder'} />)}</div>}
                  <h3>Das braucht ihr dafür</h3>
                  <div className="needs">{s.need.map((n) => <div key={n.name}><span className="pill">🗓 {n.when}</span><b>{n.name}</b><small>{n.where}</small></div>)}</div>
                  {s.has_docs && s.have.length + s.missing.length > 0 && <>
                    <h3>Belege</h3>
                    <ul className="checks">
                      {s.have.map((d) => <li key={d.url} className="yes"><a href={d.url} target="_blank" rel="noreferrer">{d.title}</a></li>)}
                      {s.missing.map((d) => <li key={d.url}><span>{d.title.replace(/\s*20\d\d$/, '')} <b>{data.year}</b></span><a href={d.url} target="_blank" rel="noreferrer">{data.year - 1} ansehen</a></li>)}
                    </ul>
                    <p className="muted small">Belege in Paperless mit dem Tag «Steuern {data.year}» ablegen, dann werden sie hier abgehakt.</p></>}
                  {s.key === 'ende' && <label className="inline">eTax-Datei hochladen (endet auf .etax.zip)<input type="file" accept=".zip" onChange={(e) => { upload(e.target.files?.[0]); e.target.value = '' }} /></label>}
                  <div className="subactions"><button className={s.done ? '' : 'primary'} aria-label={`${s.name}: ${s.done ? 'wieder öffnen' : 'erledigt'}`} onClick={() => toggle(s)}>{s.done ? '↩️ Wieder öffnen' : '✓ Erledigt, weiter'}</button></div>
                </div>}
              </div>
            </li>)
        })}
      </ol>
      <p className="muted small">Links steht, was ihr {data.year - 1} eingegeben habt, rechts der Stand für {data.year}. Massgebend sind am Schluss immer die Belege.</p>
    </>
  )
}
