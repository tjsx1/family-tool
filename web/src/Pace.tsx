import { WHO, chf, chf0, day, home, shortName, useApi } from './lib'

export type PaceCard = { id: number; name: string; limit_rp: number; per_day_rp: number; allowed_rp: number; spent_rp: number | null; until: string | null; ok_from: string | null }
export type PaceData = { first: string; last: string; today: string; day: number; days: number; cards: PaceCard[] }

const short = (iso: string) => day(iso).slice(0, 6)
const plus = (iso: string, n: number) => { const d = new Date(`${iso}T12:00:00Z`); d.setUTCDate(d.getUTCDate() + n); return d.toISOString().slice(0, 10) }

/** Zuoberst in der Übersicht: Liegt jede Karte heute im Plan? Die eigene Karte zuerst. */
export function PaceNow() {
  const { data: d, error } = useApi<PaceData>('pace')
  if (error) return <p className="error" role="alert">{error}</p>
  if (!d?.cards.length) return null
  const me = shortName(localStorage.getItem(WHO) ?? home().person), mine = (c: PaceCard) => (c.name.toLowerCase().includes(me) ? 0 : 1)
  return (
    <section className="card pacenow" aria-labelledby="pacenow">
      <div className="title"><h2 id="pacenow">💳 Kreditkarten</h2><small>Tag {d.day} von {d.days} · bis {short(d.last)}</small></div>
      {[...d.cards].sort((a, b) => mine(a) - mine(b)).map((c) => {
        const spent = c.spent_rp ?? 0, left = c.allowed_rp - spent, full = spent > c.limit_rp, at = (v: number) => `${Math.max(0, Math.min(100, (v / Math.max(1, c.limit_rp)) * 100))}%`
        return (
          <a key={c.id} className="pacerow" href="#karten">
            <span className="pacehead"><span>{c.name.replace(/^Kreditkarte /, '')}</span>
              {c.spent_rp === null ? <b>Noch keine Einkäufe</b> : <b className={left < 0 ? 'over' : 'plusnum'}>{left < 0 ? `⚠ CHF ${chf0(-left)} zu viel` : `✓ CHF ${chf0(left)} frei`}</b>}</span>
            <span className="track"><i className={left < 0 ? 'fill bad' : 'fill'} style={{ width: at(spent) }} /><i className="limit" style={{ left: at(c.allowed_rp) }} /></span>
            <small>CHF {chf0(spent)} ausgegeben, bis heute wären CHF {chf0(c.allowed_rp)} im Plan{left < 0 && !full && c.ok_from ? `. Ohne Einkäufe wieder im Plan ab ${short(c.ok_from)}` : ''}{full ? `. Limite von CHF ${chf0(c.limit_rp)} überschritten` : ''}{c.until && c.until < d.today ? ` · Stand ${short(c.until)}` : ''}</small>
          </a>)
      })}
      <small>Strich = heute erlaubt, ganzer Balken = Limite</small>
    </section>
  )
}

/** Wie hoch darf die Kreditkarte heute sein? */
export function Pace() {
  const { data: d, error } = useApi<PaceData>('pace')
  if (error) return <p className="error" role="alert">{error}</p>
  if (!d) return <p className="muted">Lädt …</p>
  if (!d.cards.length) return <p className="notice">Noch keine Limite gesetzt. <a href="#budgets">Limite pro Karte festlegen</a></p>
  return (
    <>
      <p className="muted">Periode {short(d.first)} bis {day(d.last)} · heute ist Tag {d.day} von {d.days}</p>
      {d.cards.map((c) => {
        const spent = c.spent_rp, left = c.allowed_rp - (spent ?? 0), pct = (v: number) => `${Math.max(0, Math.min(100, (v / Math.max(1, c.limit_rp)) * 100))}%`
        return (
          <section key={c.id} className="card">
            <h2>💳 {c.name}</h2>
            <div className="bigtiles pace">
              <div className="tile main violet"><span>Darf heute höchstens sein</span><b>CHF {chf0(c.allowed_rp)}</b><small>{chf(c.per_day_rp)} pro Tag × {d.day}</small></div>
              {spent !== null && <div className={`tile main ${left < 0 ? 'minus' : 'plus'}`}><span>{left < 0 ? '⚠ Zu hoch um' : '✓ Noch frei bis heute'}</span><b>CHF {chf0(Math.abs(left))}</b>
                <small>{left >= 0 ? 'Du bist im Plan' : c.ok_from ? `Ohne weitere Einkäufe wieder im Plan ab ${short(c.ok_from)}` : `Die ganze Limite ist um ${chf0(spent - c.limit_rp)} überschritten`}</small></div>}
            </div>
            <div className="track"><i className={left < 0 ? 'fill bad' : 'fill'} style={{ width: pct(spent ?? 0) }} /><i className="limit" style={{ left: pct(c.allowed_rp) }} /></div>
            <p className="small muted">{spent === null ? <>Noch keine Einkäufe bekannt, <a href="#import">Abrechnung hochladen</a>. </> : <>Ausgegeben {chf(spent)} von {chf0(c.limit_rp)}, Stand {day(c.until!)}. </>}Der Strich zeigt, wo du heute sein darfst.</p>
            <details>
              <summary>Alle Tage der Periode</summary>
              <div className="scroll pick"><table>
                <thead><tr><th>Tag</th><th className="num">Darf höchstens sein</th></tr></thead>
                <tbody>{Array.from({ length: d.days }, (_, i) => { const iso = plus(d.first, i), now = iso === d.today; return (
                  <tr key={iso} aria-current={now ? 'date' : undefined}><td>{now ? <b>{day(iso)} (heute)</b> : day(iso)}</td><td className="num">{now ? <b>{chf((c.limit_rp * (i + 1)) / d.days)}</b> : chf((c.limit_rp * (i + 1)) / d.days)}</td></tr>) })}</tbody>
              </table></div>
            </details>
          </section>)
      })}
      <p className="muted small">Vergleiche den erlaubten Betrag mit den Einkäufen seit dem {short(d.first)} in der UBS-App. Hier zählt nur, was importiert, im Chat eingetragen oder vom Handy gemeldet ist, auch Abos und TWINT. <a href="#budgets">Limite ändern</a></p>
    </>
  )
}
