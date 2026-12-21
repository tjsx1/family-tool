import { useEffect, useState } from 'react'
import { Chip } from './icons'
import { api, day, useApi } from './lib'
import { TaxCalc } from './TaxCalc'
import { TaxGuide, type Guide } from './TaxGuide'
import { TaxUpkeep, isSuggestion, type Upkeep } from './TaxUpkeep'

type Doc = { id: number; title: string; date: string; url: string; replaced: boolean; duplicate: boolean }
type Tax = { year: number | null; years: number[]; count: number; missing_count: number; sections: { key: string; name: string; docs: Doc[]; missing: Doc[] }[] }

const LOOK: Record<string, { icon: string; hue: number }> = {
  lohn: { icon: '💰', hue: 145 }, vorsorge: { icon: '🌅', hue: 28 }, kasse: { icon: '🩺', hue: 172 }, bank: { icon: '🏦', hue: 212 },
  krypto: { icon: '🪙', hue: 45 }, schulden: { icon: '🔑', hue: 262 }, haus: { icon: '🏠', hue: 25 }, amt: { icon: '🏛️', hue: 232 }, rest: { icon: '📎', hue: 190 },
}

const VIEWS = { prognose: ['🧮', 'Prognose'], guide: ['🧭', 'Guide'], unterhalt: ['🏠', 'Hausunterhalt'], belege: ['📄', 'Belege'] } as const
type View = keyof typeof VIEWS

/** view steht in der URL (#steuern/2026-12/guide). */
export function TaxPage({ month, view }: { month: string; view: string }) {
  const guide = useApi<Guide | null>('taxguide')
  const year = guide.data?.year ?? +month.slice(0, 4)
  const upkeep = useApi<Upkeep>(`upkeep/${year}`), reloadUpkeep = upkeep.reload
  const known = guide.data?.year
  // Neue Belege in Paperless werden beim Öffnen der Seite von selbst gelesen.
  useEffect(() => { if (known) void api<{ reading: boolean }>(`upkeep/${known}/read`, 'POST').then((r) => { if (r.reading) reloadUpkeep() }, () => {}) }, [known, reloadUpkeep])
  const now: View = view in VIEWS ? (view as View) : 'prognose'
  const g = guide.data, open = upkeep.data?.items.filter(isSuggestion).length ?? 0
  const badge: Partial<Record<View, string>> = { guide: g ? `${g.sections.filter((s) => s.done).length}/${g.sections.length}` : '', unterhalt: open ? `${open} offen` : '' }
  const wait = (error?: string) => (error ? <p className="error" role="alert">{error}</p> : <p className="muted">Lädt …</p>)
  return (
    <>
      <nav className="subnav" aria-label="Steuern">
        {(Object.keys(VIEWS) as View[]).map((k) => <a key={k} href={`#steuern/${month}/${k}`} aria-current={k === now ? 'page' : undefined}><span aria-hidden="true">{VIEWS[k][0]}</span><b>{VIEWS[k][1]}</b>{badge[k] && <small>{badge[k]}</small>}</a>)}
      </nav>
      {now === 'prognose' && <TaxCalc />}
      {now === 'guide' && (g ? <TaxGuide data={g} onChange={guide.reload} /> : g === null ? <p className="notice">Für den Guide braucht es die eTax-Datei des Vorjahres und die Angaben unter «Prognose».</p> : wait(guide.error))}
      {now === 'unterhalt' && (upkeep.data ? <TaxUpkeep year={year} data={upkeep.data} reload={upkeep.reload} /> : wait(upkeep.error))}
      {now === 'belege' && <TaxDocs />}
    </>
  )
}

function TaxDocs() {
  const [year, setYear] = useState<number | null>(null)
  const { data, error } = useApi<Tax>(year ? `tax?year=${year}` : 'tax')
  if (error) return <p className="error" role="alert">⚠️ {error}</p>
  if (!data) return <p className="muted">Dokumente werden aus Paperless geladen …</p>
  if (!data.year) return <p className="notice">In Paperless gibt es noch keine Dokumente mit einem Tag wie «Steuern 2026».</p>
  return (
    <>
      <div className="bar" role="group" aria-label="Steuerjahr">
        {data.years.map((y) => <button key={y} className={y === data.year ? 'primary' : ''} aria-pressed={y === data.year} onClick={() => setYear(y)}>{y}</button>)}
      </div>
      <div className="hero docs">
        <div className="grow"><h2>Belege {data.year}</h2><p><b>{data.count}</b> in Paperless{data.missing_count > 0 && <>, <b>{data.missing_count}</b> vom Vorjahr fehlen noch</>}</p>
          {data.missing_count > 0 && <div className="track" aria-hidden="true"><div className="fill" style={{ width: `${(100 * data.count) / (data.count + data.missing_count)}%` }} /></div>}</div>
      </div>
      <div className="doccards">{data.sections.map((s) => (
        <section className="card" key={s.key}>
          <div className="withchip"><Chip look={LOOK[s.key]} /><h2 className="grow">{s.name}</h2>{s.docs.length > 0 && <span className="pill ok">{s.docs.length} da</span>}{s.missing.length > 0 && <span className="pill wait">{s.missing.length} fehlen</span>}</div>
          <ul className="checks">
            {s.docs.map((d) => <li key={d.id} className="yes"><span><a href={d.url} target="_blank" rel="noreferrer">{d.title}</a>
              <small>{[day(d.date), d.replaced && 'in Paperless als ersetzt markiert', d.duplicate && 'Duplikat-Verdacht'].filter(Boolean).join(' · ')}</small></span></li>)}
            {s.missing.map((d) => <li key={d.id}><span>{d.title.replace(/\s*20\d\d$/, '')} <b>{data.year}</b></span><a href={d.url} target="_blank" rel="noreferrer">{data.year! - 1} ansehen</a></li>)}
          </ul>
        </section>
      ))}</div>
      <p className="muted small">Quelle: Paperless, Tag «Steuern {data.year}». Es wird nur gelesen. Ob etwas wirklich fehlt, musst du selber beurteilen, zum Beispiel nach einem Stellenwechsel.</p>
    </>
  )
}
