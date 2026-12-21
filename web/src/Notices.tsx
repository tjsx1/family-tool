import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { catLook, Chip, txLook } from './icons'
import { ANDROID, api, APP_VERSION, chf, day, IN_APP, isSpending, parseChf, useApi, type Category, type Kind } from './lib'
import { CategorySelect } from './Transactions'

type App = 'google' | 'twint' | 'ubs'
type Notice = {
  id: number; app: App; title: string; text: string; at: string; card: string; account: string; status: 'check' | 'booked' | 'dismissed' | 'done'; reason: string
  amount_rp: number | null; description: string; kind: Kind; inflow: number; tx_id: number | null; tx_description: string | null; category_id: number | null
  tx_kind: Kind | null; tx_rp: number | null; also: App[]; missing: boolean; login: string
}
type Source = { login: string; app: App; card: string; count: number; account: string }
type Data = { items: Notice[]; sources: Source[]; accounts: { name: string; kind: 'bank' | 'card' }[] }
type Phone = { push?: boolean; allowed: boolean; waiting: number; apps: Record<App, { sent: number; silent: number }> }

const APPS: Record<App, string> = { google: 'Google Pay', twint: 'TWINT', ubs: 'UBS' }
const from = (s: { app: App; card: string }) => APPS[s.app] + (s.card ? ` •• ${s.card}` : '')
const when = (n: Notice) => `${day(n.at.slice(0, 10))}, ${n.at.slice(11, 16)}`

/** Zahlungen aus den Push-Meldungen des Handys, vorläufig gebucht bis zum nächsten Import. */
export function Notices({ categories }: { categories: Category[] }) {
  const { data, error, reload } = useApi<Data>('notices')
  const [msg, setMsg] = useState('')
  useEffect(() => {
    const f = () => { if (!document.hidden) reload() }
    document.addEventListener('visibilitychange', f)
    return () => document.removeEventListener('visibilitychange', f)
  }, [reload])
  const run = (p: Promise<unknown>, done: string) => p.then(() => { setMsg(done); reload() }, (e: Error) => setMsg(e.message))
  const items = data?.items ?? [], of = (s: Notice['status']) => items.filter((n) => n.status === s)
  const check = of('check'), booked = of('booked'), off = of('dismissed'), done = of('done')
  const people = new Set(data?.sources.map((s) => s.login)).size > 1

  return (
    <>
      <PushCard />
      <PhoneCard />
      <p role="status" className="status">{msg}</p>
      {error && <p className="error" role="alert">{error}</p>}
      {data && !items.length && <p className="notice">Noch keine Zahlung gemeldet. Bezahle etwas mit Google Pay, TWINT oder der UBS-Karte, dann erscheint es hier.</p>}

      {data && data.sources.length > 0 && <section className="card">
        <h2>💳 Von welchem Konto?</h2>
        <p className="muted small">Damit die Zahlung bei der richtigen Kartenlimite zählt. Einmal wählen genügt.</p>
        <div className="whichacc">{data.sources.map((s) => (
          <label key={`${s.login}${s.app}${s.card}`}>{from(s)}{people && ` (${s.login.split('@')[0]})`}
            <select value={s.account} className={s.account ? '' : 'unset'} onChange={(e) => run(api('notices/account', 'PUT', { login: s.login, app: s.app, card: s.card, account: e.target.value }), '✅ Konto gespeichert')}>
              <option value="">Noch nicht gewählt</option>
              {data.accounts.map((a) => <option key={a.name} value={a.name}>{a.kind === 'card' ? '💳' : '🏦'} {a.name}</option>)}
            </select></label>))}</div>
      </section>}

      {check.length > 0 && <section className="card">
        <h2>❓ Bitte prüfen ({check.length})</h2>
        <ul className="jobs2">{check.map((n) => <li key={n.id}><Check n={n} categories={categories} run={run} /></li>)}</ul>
      </section>}

      {booked.length > 0 && <section className="card">
        <h2>⏳ Vorläufig gebucht ({booked.length})</h2>
        <p className="muted small">Zählt schon im Budget. Beim nächsten Import ersetzt die echte Buchung den Eintrag.</p>
        <ul className="jobs2">{booked.map((n) => (
          <li key={n.id}>
            <div className="paid"><div className="withchip"><Chip look={txLook(n.tx_kind ?? n.kind, categories.find((c) => c.id === n.category_id)?.name)} /><div>{n.tx_description?.split(';')[0]}
              <small>{[when(n), from(n), ...n.also.map((a) => APPS[a]), n.account].filter(Boolean).join(' · ')}</small></div></div><b className="num">{chf(n.tx_rp ?? 0)}</b></div>
            {n.missing && <p className="small"><span className="pill wait">⚠ Fehlt im Import</span> Der Auszug reicht weiter, enthält diese Zahlung aber nicht. Vielleicht war der Betrag anders, dann bitte entfernen.</p>}
            <div className="bar">
              {n.tx_kind && isSpending(n.tx_kind) && <CategorySelect label={`Kategorie für ${n.tx_description}`} value={n.category_id} categories={categories}
                onChange={(id) => run(api(`transactions/${n.tx_id}`, 'PATCH', { category_id: id }), id ? `✅ ${catLook(categories.find((c) => c.id === id)?.name).icon} Kategorie gemerkt` : 'Kategorie entfernt')} />}
              <button onClick={() => run(api(`notices/${n.id}/dismiss`, 'POST'), 'Aus dem Budget entfernt')}>Entfernen</button>
            </div>
          </li>))}</ul>
      </section>}

      {off.length > 0 && <details className="card"><summary>Nicht gebucht ({off.length})</summary>
        <ul className="jobs2">{off.map((n) => <li key={n.id}><Check n={n} categories={categories} run={run} /></li>)}</ul></details>}
      {done.length > 0 && <details className="card"><summary>Durch den Import bestätigt ({done.length})</summary>
        <ul className="jobs2">{done.map((n) => <li key={n.id} className="paid"><div>✓ {n.tx_description?.split(';')[0] ?? n.description}<small>{when(n)} · {from(n)}</small></div><b className="num">{n.tx_rp === null ? 'gelöscht' : chf(n.tx_rp)}</b></li>)}</ul></details>}
    </>
  )
}

function Check({ n, categories, run }: { n: Notice; categories: Category[]; run: (p: Promise<unknown>, done: string) => void }) {
  const [open, setOpen] = useState(false), [err, setErr] = useState('')
  const [cat, setCat] = useState<number | null>(null), [kind, setKind] = useState<Kind>(n.kind)
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const f = new FormData(e.currentTarget), amount = parseChf(String(f.get('amount')))
    if (!amount || amount < 0) return setErr('Betrag bitte als Zahl eingeben, z. B. 45.50')
    run(api(`notices/${n.id}/book`, 'POST', { amount_rp: amount, description: String(f.get('description')).trim(), kind, category_id: isSpending(kind) ? cat : null }), '✅ Gebucht')
  }
  return (
    <>
      <div className="paid"><div><b>{n.title || APPS[n.app]}</b><div className="small">{n.text}</div><small>{when(n)} · {from(n)} · {n.reason}</small></div></div>
      <div className="bar">
        <button aria-expanded={open} onClick={() => setOpen(!open)}>{open ? 'Schliessen' : 'Buchen'}</button>
        {n.status === 'check' && <button onClick={() => run(api(`notices/${n.id}/dismiss`, 'POST'), 'Wird nicht gebucht')}>Nicht buchen</button>}
      </div>
      {open && <form className="grid" onSubmit={submit}>
        <label>Art<select value={kind} onChange={(e) => setKind(e.target.value as Kind)}>
          <option value="purchase">🛍️ Ausgabe</option><option value="credit">↩️ Gutschrift</option><option value="income">💰 Einkommen</option><option value="transfer">🔁 Übertrag (zählt nicht)</option></select></label>
        <label>Beschreibung<input name="description" required maxLength={200} defaultValue={n.description} /></label>
        <label>Betrag CHF<input name="amount" inputMode="decimal" required defaultValue={n.amount_rp ? chf(n.amount_rp) : ''} /></label>
        {isSpending(kind) && <label>Kategorie<CategorySelect label="Kategorie" value={cat} categories={categories} onChange={setCat} /></label>}
        {err && <p className="error" role="alert">{err}</p>}
        <button className="primary">Buchen</button>
      </form>}
    </>
  )
}

/** Meldungen der App an diese Person. Ab App-Version 6. */
function PushCard() {
  const [on, setOn] = useState<boolean | null>(null), [msg, setMsg] = useState('')
  const able = IN_APP && APP_VERSION >= 6
  const app = useCallback((what = '') => fetch(`/app-meldungen/${what}`).then((r) => r.json() as Promise<Phone & { fetched?: boolean }>), [])
  useEffect(() => {
    if (!able) return
    const f = () => { if (!document.hidden) app().then((p) => setOn(!!p.push), () => setOn(null)) }
    f()
    document.addEventListener('visibilitychange', f)
    addEventListener('focus', f)
    return () => { document.removeEventListener('visibilitychange', f); removeEventListener('focus', f) }
  }, [able, app])
  const test = async () => {
    setMsg('Wird geschickt …')
    try { await api('push/test', 'POST'); const ok = (await app('push-holen')).fetched; setMsg(!ok ? '⚠ Das Handy konnte sie nicht abholen.' : APP_VERSION >= 7 ? '✅ Unterwegs. Gemma schreibt noch den Spruch, sie kommt in etwa 10 Sekunden.' : '✅ Geschickt. Sie sollte jetzt oben in der Leiste stehen.') } catch (e) { setMsg(`⚠ ${(e as Error).message}`) }
  }
  if (IN_APP && !able) return <p className="notice">📣 Die App kann dir jetzt auch Meldungen schicken, zum Beispiel wie die Kreditkarte nach einer Zahlung steht. Dafür braucht es die neue Version: Öffne das Family Tool in Chrome und tippe ganz unten auf der Übersicht auf «Android-App laden».</p>
  if (on === null) return null
  return (
    <section className="card">
      <h2>📣 Meldungen vom Family Tool</h2>
      <p>{on ? <><span className="pill ok">✓ Eingeschaltet</span> </> : null}Du bekommst eine Meldung:</p>
      <ul><li>nach jeder Zahlung, mit dem Stand der Kreditkarte</li><li>wenn du eine Zahlung prüfen musst</li><li>bei Erinnerungen, am Morgen ab 8 Uhr</li><li>am Sonntagabend mit dem Stand aller Karten</li></ul>
      <div className="bar">{on ? <><button onClick={() => void test()}>Test schicken</button><button onClick={() => void app('push-einstellungen')}>Auswählen</button></> : <button className="primary" onClick={() => void app('push-erlauben')}>Einschalten</button>}</div>
      <p role="status" className="status">{msg}</p>
    </section>)
}

/** Ist das Mitlesen auf diesem Handy eingeschaltet? Die Android-App beantwortet /app-meldungen/ selbst. */
function PhoneCard() {
  const [p, setP] = useState<Phone | null>(null)
  const ask = useCallback((what = '') => { void fetch(`/app-meldungen/${what}`).then((r) => r.json()).then(setP, () => setP(null)) }, [])
  const able = IN_APP && APP_VERSION >= 4
  useEffect(() => {
    if (!able) return
    const f = () => { if (!document.hidden) ask() }
    f()
    document.addEventListener('visibilitychange', f)
    addEventListener('focus', f)
    return () => { document.removeEventListener('visibilitychange', f); removeEventListener('focus', f) }
  }, [able, ask])
  if (!able) return (IN_APP || ANDROID) ? <p className="notice warn">Zum Mitlesen braucht es die neue Android-App (Version 4). {ANDROID ? <a href="/api/app/family-tool.apk">App laden</a> : 'Öffne das Family Tool in Chrome und tippe ganz unten auf der Übersicht auf «Android-App laden».'}</p> : null
  if (!p) return null
  if (!p.allowed) return (
    <section className="card">
      <h2>🔔 Zahlungen automatisch erfassen</h2>
      <p>Die App liest dann Meldungen von Google Pay, TWINT und UBS mit. Android gibt die Erlaubnis nur für alle Apps zusammen. Das Family Tool verwirft alles andere sofort auf dem Handy und schickt nur Meldungen mit einem Betrag an deinen Server.</p>
      <ol>
        <li>Tippe auf «Erlauben» und schalte «Family Tool» ein.</li>
        <li>Meldet Android «Eingeschränkte Einstellung», öffne die App-Info, tippe oben rechts auf ⋮ und dann auf «Eingeschränkte Einstellungen zulassen». Danach Schritt 1 wiederholen.</li>
      </ol>
      <div className="bar"><button className="primary" onClick={() => ask('erlauben')}>Erlauben</button><button onClick={() => ask('app-info')}>App-Info öffnen</button></div>
    </section>)
  const silent = (Object.keys(APPS) as App[]).filter((a) => p.apps[a].silent > 0 && !p.apps[a].sent)
  return (
    <section className="card">
      <p><span className="pill ok">✓ Eingeschaltet</span> Dieses Handy meldet Zahlungen von Google Pay, TWINT und UBS.</p>
      {p.waiting > 0 && <p className="small">⏳ {p.waiting} {p.waiting === 1 ? 'Meldung wartet' : 'Meldungen warten'} auf die Verbindung. Ist Tailscale eingeschaltet?</p>}
      {silent.map((a) => <p key={a} className="small">⚠ {APPS[a]}: {p.apps[a].silent} Meldungen ohne Betrag. Prüfe in der App, ob sie den Betrag in der Meldung zeigen kann.</p>)}
      <button className="link small" onClick={() => ask('erlauben')}>Einstellung öffnen</button>
    </section>)
}
