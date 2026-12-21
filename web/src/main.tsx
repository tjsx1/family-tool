import { createRoot } from 'react-dom/client'
import { useEffect, useState } from 'react'
import './style.css'
import { addMonths, home, loadHome, monthName, thisMonth, useApi, type Category, ANDROID, APP_VERSION } from './lib'
import { Overview } from './Overview'
import { Transactions } from './Transactions'
import { Imports } from './Imports'
import { RecurringPage } from './Recurring'
import { Salaries } from './Salaries'
import { Categories } from './Categories'
import { Chat } from './Chat'
import { Pace } from './Pace'
import { Eaters } from './Eaters'
import { TaxPage } from './Tax'
import { Docs } from './Docs'
import { Emergency } from './Emergency'
import { Reminders } from './Reminders'
import { Notices } from './Notices'
import { Oil } from './Oil'
import { Setup, SetupHint } from './Setup'

const TABS = { uebersicht: 'Übersicht', chat: 'Chat', karten: 'Kartenlimite', geldfresser: 'Geldfresser', buchungen: 'Buchungen', meldungen: 'Meldungen', import: 'Import', lohn: 'Löhne', fix: 'Fixkosten & Abos', budgets: 'Budgets', heizoel: 'Heizöl', erinnerungen: 'Erinnerungen', dokumente: 'Dokumente', notfall: 'Notfall-Mappe', steuern: 'Steuern', einrichtung: 'Einrichtung' }
const ICONS: Record<keyof typeof TABS, string> = { uebersicht: '📊', chat: '💬', karten: '💳', geldfresser: '🔥', buchungen: '🧾', meldungen: '🔔', import: '📥', lohn: '💼', fix: '📌', budgets: '🎯', heizoel: '🛢️', erinnerungen: '⏰', steuern: '🏛️', dokumente: '🗂️', notfall: '🆘', einrichtung: '🧭' }
type Tab = keyof typeof TABS

// Vier Bereiche: am Handy als Fussleiste, sonst oben. Der erste Eintrag ist jeweils die Startseite.
const AREAS: { icon: string; name: string; tabs: Tab[] }[] = [
  { icon: '💰', name: 'Ausgaben', tabs: ['uebersicht', 'buchungen', 'meldungen', 'import', 'karten', 'geldfresser', 'fix', 'lohn', 'budgets', 'heizoel', 'erinnerungen', 'einrichtung'] },
  { icon: '🗂️', name: 'Dokumente', tabs: ['dokumente', 'notfall'] },
  { icon: '🏛️', name: 'Steuern', tabs: ['steuern'] },
  { icon: '💬', name: 'Chat', tabs: ['chat'] },
]
const GROUPS: { icon: string; name: string; tabs: Tab[] }[] = [
  { icon: '📊', name: 'Übersicht', tabs: ['uebersicht'] },
  { icon: '🧾', name: 'Buchungen', tabs: ['buchungen', 'meldungen', 'import'] },
  { icon: '💳', name: 'Karten', tabs: ['karten', 'geldfresser'] },
  { icon: '🗓️', name: 'Planung', tabs: ['fix', 'lohn', 'budgets', 'heizoel', 'erinnerungen', 'einrichtung'] },
]
/** Was nicht eingerichtet ist, taucht nirgends auf. */
const shown = (t: Tab) => { const h = home(); return t === 'chat' ? h.chat : t === 'dokumente' ? h.docs : ['steuern', 'heizoel', 'notfall'].includes(t) ? h.modules.includes(t) : true }
const visible = <T extends { tabs: Tab[] }>(list: T[]) => list.map((a) => ({ ...a, tabs: a.tabs.filter(shown) })).filter((a) => a.tabs.length)

// Ansicht steht in der URL (#buchungen/2026-11/4), damit Zurück und Neuladen funktionieren.
function readHash() {
  const [raw, month, cat] = location.hash.slice(1).split('/')
  const tab = raw === 'abos' ? 'fix' : raw === 'chatfrage' ? 'chat' : raw // alte Lesezeichen; chatfrage = Meldung «Was war das?» angetippt
  return {
    tab: (!home().named ? 'einrichtung' : tab in TABS && shown(tab as Tab) ? tab : 'uebersicht') as Tab,   // ohne Namen zuerst die Einrichtung
    month: /^20\d\d-(0[1-9]|1[0-2])$/.test(month ?? '') ? month : thisMonth(),
    cat: cat ?? '',
    ask: raw === 'chatfrage' ? Date.now() : 0,   // jeder Tipp fragt neu
  }
}

/** Die Android-App lässt die Seite tagelang offen. Nach einem Update kennt sie neue Seiten nicht, z. B. das Ziel einer Meldung. */
let stale = false
async function checkStale() {
  const mine = document.querySelector<HTMLScriptElement>('script[type=module][src]')?.getAttribute('src')
  try {
    const r = await fetch('/', { cache: 'no-store' })
    if (r.ok && mine?.startsWith('/assets/')) stale = !(await r.text()).includes(mine)
  } catch { /* offline: beim nächsten Mal */ }
  return stale
}

function App() {
  const [view, setView] = useState(readHash), [, redraw] = useState(0)
  const cats = useApi<Category[]>('categories')
  useEffect(() => {
    let tab = readHash().tab
    const f = () => {
      const from = tab, next = readHash(), raw = location.hash.slice(1).split('/')[0]
      tab = next.tab
      setView(next)
      // Neu laden nur beim Seitenwechsel, und nicht, wenn ein Scan oder eine laufende Antwort verloren ginge.
      if (raw && raw !== 'abos' && raw !== 'chatfrage' && !(raw in TABS)) void checkStale().then((old) => { if (old) location.reload() })
      else if (stale && from !== tab && ![from, tab].includes('dokumente') && from !== 'chat') location.reload()
    }
    const look = () => { if (!document.hidden) void checkStale() }
    addEventListener('hashchange', f)
    document.addEventListener('visibilitychange', look)
    return () => { removeEventListener('hashchange', f); document.removeEventListener('visibilitychange', look) }
  }, [])
  useEffect(() => { scrollTo(0, 0); document.querySelector('.pages [aria-current]')?.scrollIntoView({ block: 'nearest', inline: 'center' }) }, [view.tab])
  // In der Android-App: beim Öffnen wartende Meldungen gleich abholen, nicht erst mit dem stündlichen Lauf.
  useEffect(() => {
    if (APP_VERSION < 6) return
    const f = () => { if (!document.hidden) fetch('/app-meldungen/push-holen').catch(() => {}) }
    f()
    document.addEventListener('visibilitychange', f)
    return () => document.removeEventListener('visibilitychange', f)
  }, [])
  // Offene Bildschirmtastatur: die Fussleiste nähme sonst den letzten Platz über der Tastatur weg.
  useEffect(() => {
    let width = innerWidth, tallest = innerHeight
    const f = () => {
      if (innerWidth !== width) { width = innerWidth; tallest = 0 }
      tallest = Math.max(tallest, innerHeight)
      document.documentElement.classList.toggle('typing', tallest - innerHeight > 180)
    }
    addEventListener('resize', f)
    return () => removeEventListener('resize', f)
  }, [])
  const go = (tab: Tab, month = view.month, cat = '') => { location.hash = [tab, month, cat].filter(Boolean).join('/') }
  const categories = cats.data ?? []
  const groups = visible(GROUPS), areas = visible(AREAS), group = groups.find((g) => g.tabs.includes(view.tab))
  const pages = group ?? areas.find((a) => a.tabs.includes(view.tab))!
  const link = (tab: Tab) => `#${tab}/${view.month}`
  const monthly = view.tab === 'uebersicht' || view.tab === 'buchungen'

  return (
    <>
      <header>
        <strong className="brand"><span aria-hidden="true">🏡</span> Family Tool</strong>
        <nav className="areas" aria-label="Bereiche">
          {areas.map((a) => <a key={a.name} href={link(a.tabs[0])} aria-current={a.tabs.includes(view.tab) ? (view.tab === a.tabs[0] ? 'page' : 'true') : undefined}><span aria-hidden="true">{a.icon}</span> <b>{a.name}</b></a>)}
        </nav>
      </header>
      <main>
        {group && <nav className="subnav groups" aria-label="Ausgaben">
          {groups.map((g) => <a key={g.name} href={link(g.tabs[0])} aria-current={g === group ? (view.tab === g.tabs[0] ? 'page' : 'true') : undefined}><span aria-hidden="true">{g.icon}</span><b>{g.name}</b></a>)}
        </nav>}
        {pages.tabs.length > 1 && <nav className="pages" aria-label={pages.name}>
          {pages.tabs.map((t) => <a key={t} href={link(t)} aria-current={t === view.tab ? 'page' : undefined}>{TABS[t]}</a>)}
        </nav>}
        <div className={group ? 'title ingroup' : 'title'}>
          <h1><span aria-hidden="true">{ICONS[view.tab]}</span> {TABS[view.tab]}</h1>
          {monthly && (
            <div className="monthnav">
              <button aria-label="Vorheriger Monat" onClick={() => go(view.tab, addMonths(view.month, -1), view.cat)}>‹</button>
              <span aria-live="polite">{monthName(view.month)}</span>
              <button aria-label="Nächster Monat" onClick={() => go(view.tab, addMonths(view.month, 1), view.cat)}>›</button>
            </div>
          )}
        </div>
        {cats.error && <p className="error" role="alert">{cats.error}</p>}
        {view.tab === 'einrichtung' && <Setup onChange={() => redraw((n) => n + 1)} />}
        {view.tab === 'uebersicht' && <SetupHint />}
        {view.tab === 'uebersicht' && <Overview month={view.month} categories={categories} onMonth={(m) => go('uebersicht', m)} onCategory={(id) => go('buchungen', view.month, String(id ?? 'ohne'))} />}
        {view.tab === 'buchungen' && <Transactions key={view.month} month={view.month} filter={view.cat} onFilter={(c) => go('buchungen', view.month, c)} categories={categories} />}
        {view.tab === 'chat' && <Chat ask={view.ask} />}
        {view.tab === 'karten' && <Pace />}
        {view.tab === 'geldfresser' && <Eaters />}
        {view.tab === 'import' && <Imports categories={categories} onMonth={(m) => go('uebersicht', m)} />}
        {view.tab === 'meldungen' && <Notices categories={categories} />}
        {view.tab === 'lohn' && <Salaries categories={categories} />}
        {view.tab === 'fix' && <RecurringPage categories={categories} />}
        {view.tab === 'erinnerungen' && <Reminders />}
        {view.tab === 'heizoel' && <Oil />}
        {view.tab === 'dokumente' && <Docs />}
        {view.tab === 'notfall' && <Emergency />}
        {view.tab === 'steuern' && <TaxPage month={view.month} view={view.cat} />}
        {view.tab === 'budgets' && <Categories categories={categories} reload={cats.reload} />}
        {ANDROID && view.tab === 'uebersicht' && <p><a href="/api/app/family-tool.apk"><span aria-hidden="true">📱</span> Android-App laden</a></p>}
      </main>
    </>
  )
}

// Ohne die Angaben zum Haushalt lässt sich nichts anzeigen.
const root = createRoot(document.getElementById('root')!)
loadHome().then(() => root.render(<App />), (e: Error) => root.render(<main><p className="error" role="alert">{e.message}</p><button onClick={() => location.reload()}>Nochmals versuchen</button></main>))
