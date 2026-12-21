import { useState, type FormEvent, type ReactNode } from 'react'
import { Chip } from './icons'
import { ANDROID, IN_APP, api, chf, home, loadHome, parseChf, thisMonth, useApi, type Home } from './lib'
import { Ring } from './TaxGuide'

type Key = 'haushalt' | 'konten' | 'auszug' | 'fix' | 'handy' | 'extras'
const STEPS: Record<Key, { icon: string; hue: number; name: string; todo: string }> = {
  haushalt: { icon: '👨‍👩‍👧', hue: 262, name: 'Haushalt', todo: 'Wer gehört dazu? Vornamen genügen. Danach richten sich Löhne, Chat und Notfall-Mappe.' },
  konten: { icon: '🏦', hue: 212, name: 'Konten und Karten', todo: 'Trag eure Konten mit dem heutigen Stand ein, bei Karten den offenen Betrag und die Limite pro Monat. Steht der Vorname im Kontonamen, weiss das Tool, wem es gehört.' },
  auszug: { icon: '📥', hue: 198, name: 'Kontoauszug hochladen', todo: 'Lade im E-Banking einen Auszug als CSV herunter, am besten das letzte ganze Jahr. Daraus erkennt das Tool Löhne, Fixkosten und Abos.' },
  fix: { icon: '📌', hue: 28, name: 'Löhne und Fixkosten bestätigen', todo: 'Das Tool schlägt vor, was es im Auszug gefunden hat. Übernimm mit einem Tipp, was stimmt, und ergänze den Rest.' },
  handy: { icon: '📱', hue: 145, name: 'Handy verbinden', todo: 'Die Android-App liest Zahlungsmeldungen von Google Pay, TWINT und UBS mit und bucht sie sofort vorläufig. Auf dem iPhone geht das nicht, dort öffnest du das Tool im Browser.' },
  extras: { icon: '✨', hue: 322, name: 'Extras einschalten', todo: 'Alles hier ist freiwillig und lässt sich jederzeit ändern.' },
}

function useSave(after: () => void) {
  const [msg, setMsg] = useState(''), [busy, setBusy] = useState(false)
  const run = (p: () => Promise<unknown>, done = '✅ Gespeichert') => {
    setBusy(true); setMsg('')
    p().then(loadHome).then(() => { setMsg(done); after() }, (e: Error) => setMsg(`⚠ ${e.message}`)).finally(() => setBusy(false))
  }
  return { msg, setMsg, busy, run }
}
const words = (f: FormData, k: string) => f.getAll(k).map((x) => String(x).trim()).filter(Boolean)

function Household({ h, onDone }: { h: Home; onDone: () => void }) {
  const { msg, setMsg, busy, run } = useSave(onDone)
  const [kids, setKids] = useState(Math.max(1, h.children.length + 1)), adults = h.named ? h.adults : []
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const f = new FormData(e.currentTarget), names = words(f, 'adult')
    if (!names.length) return setMsg('⚠ Bitte mindestens einen Vornamen eingeben')
    run(() => api('household', 'PUT', { adults: names, children: words(f, 'child') }))
  }
  return (
    <form className="grid form" onSubmit={submit}>
      <label>Dein Vorname<input name="adult" required maxLength={29} defaultValue={adults[0]} autoComplete="given-name" /></label>
      <label>Partnerin oder Partner<input name="adult" maxLength={29} defaultValue={adults[1]} autoComplete="off" /><small>Leer lassen, wenn du allein wohnst</small></label>
      {Array.from({ length: kids }, (_, i) => <label key={i}>{i + 1}. Kind<input name="child" maxLength={29} defaultValue={h.children[i]} autoComplete="off" /></label>)}
      {kids < 8 && <button type="button" onClick={() => setKids(kids + 1)}>+ Weiteres Kind</button>}
      <button className="primary" disabled={busy}>Speichern</button>
      <p role="status" className="status">{msg}</p>
    </form>)
}

function Accounts({ h, onDone }: { h: Home; onDone: () => void }) {
  const { data, reload } = useApi<{ accounts: { id: number; name: string; kind: 'bank' | 'card'; amount_rp: number }[] }>('cash')
  const { msg, setMsg, busy, run } = useSave(() => { reload(); onDone() })
  const [kind, setKind] = useState<'bank' | 'card'>('bank')
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const form = e.currentTarget, f = new FormData(form), name = String(f.get('name')).trim(), stand = parseChf(String(f.get('amount'))), limit = parseChf(String(f.get('limit') ?? ''))
    if (!name || stand === null) return setMsg('⚠ Bitte Name und Betrag angeben, z. B. 1250.50')
    if (kind === 'card' && String(f.get('limit')).trim() && (limit === null || limit <= 0)) return setMsg('⚠ Die Limite bitte als Zahl angeben, z. B. 1500')
    run(async () => {
      await api('balances', 'PUT', { name, kind, amount_rp: stand })
      if (kind === 'card' && limit) await api('cards', 'PUT', { name, limit_rp: limit, from_month: thisMonth() })
      form.reset()
    }, `✅ ${name} erfasst. Weiteres Konto?`)
  }
  return (
    <>
      {!!data?.accounts.length && <ul className="plain">{data.accounts.map((a) => <li key={a.id}><span>{a.kind === 'card' ? '💳' : '🏦'} {a.name}</span><b className="num">{chf(a.amount_rp)}</b></li>)}</ul>}
      <form className="grid form" onSubmit={submit}>
        <label>Art<select value={kind} onChange={(e) => setKind(e.target.value as 'bank' | 'card')}><option value="bank">🏦 Bankkonto</option><option value="card">💳 Kreditkarte</option></select></label>
        <label>Name<input name="name" required maxLength={60} placeholder={`${kind === 'bank' ? 'Lohnkonto' : 'Kreditkarte'} ${h.adults[0] ?? ''}`} /></label>
        <label>{kind === 'bank' ? 'Kontostand heute' : 'Offener Betrag heute'}<input name="amount" required inputMode="decimal" placeholder="0.00" /></label>
        {kind === 'card' && <label>Eigene Limite pro Monat<input name="limit" inputMode="decimal" placeholder="1500" /><small>Was ihr höchstens ausgeben wollt, nicht die Limite der Bank</small></label>}
        <button className="primary" disabled={busy}>Hinzufügen</button>
        <p role="status" className="status">{msg}</p>
      </form>
    </>)
}

function Phone({ h, onDone }: { h: Home; onDone: () => void }) {
  const { msg, busy, run } = useSave(onDone)
  return (
    <>
      <ol className="firststeps">
        <li>Installiere <b>Tailscale</b> auf dem Handy und melde dich mit demselben Konto an. Ohne das ist das Tool nur zu Hause am Rechner erreichbar.</li>
        <li>{h.app ? (IN_APP ? <>Die App läuft schon, du bist gerade darin.</> : <>Öffne diese Seite auf dem Handy und <a href="/api/app/family-tool.apk">lade die Android-App</a>.</>) : <>Die Android-App ist noch nicht gebaut. Auf dem Server: <code>android/build.sh 1 https://deine-adresse:8444/</code></>}</li>
        <li>Erlaube in der App unter <a href="#meldungen">Meldungen</a> das Mitlesen. Bezahle dann etwas, die Zahlung erscheint dort von selbst.</li>
      </ol>
      {h.login ? <label className="inline">Dieses Gerät ({h.login}) gehört
        <select disabled={busy} value={h.person} onChange={(e) => { const p = e.target.value; run(() => api('household', 'PUT', { logins: { ...h.logins, [h.login]: p } })) }}>{h.adults.map((a) => <option key={a}>{a}</option>)}</select></label>
        : <p className="muted small">Du bist direkt auf dem Server. Über Tailscale erkennt das Tool, wem das Gerät gehört.</p>}
      {!ANDROID && !IN_APP && <p className="muted small">Kein Android? Diesen Schritt kannst du überspringen.</p>}
      <p role="status" className="status">{msg}</p>
    </>)
}

function Extra({ on, name, icon, text, onToggle, children }: { on: boolean; name: string; icon: string; text: string; onToggle?: () => void; children?: ReactNode }) {
  return (
    <li className="sub"><div className="subhead"><div><b>{icon} {name}</b><small>{text}</small></div>
      {onToggle ? <button aria-pressed={on} aria-label={`${name} ${on ? 'ausschalten' : 'einschalten'}`} onClick={onToggle}>{on ? '✓ An' : 'Einschalten'}</button> : <span className={on ? 'pill ok' : 'pill'}>{on ? '✓ Verbunden' : 'Nicht verbunden'}</span>}</div>
      {on && children}</li>)
}

function Extras({ h, onDone }: { h: Home; onDone: () => void }) {
  const { msg, setMsg, busy, run } = useSave(onDone)
  const has = (m: string) => h.modules.includes(m)
  const toggle = (m: string) => { if (!busy) run(() => api('household', 'PUT', { modules: has(m) ? h.modules.filter((x) => x !== m) : [...h.modules, m] })) }
  const year = String(new Date().getFullYear())
  const taxes = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const f = new FormData(e.currentTarget), rate = String(f.get('rate')).trim().replace(',', '.')
    run(() => api('household', 'PUT', { commune: String(f.get('commune')).trim(), commune_rates: { ...h.commune_rates, [year]: rate } }))
  }
  const oil = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const f = new FormData(e.currentTarget), n = (k: string) => Number(String(f.get(k)).replace(/['’\s]/g, '').replace(',', '.'))
    if ([n('tank'), n('latitude'), n('longitude')].some((x) => !Number.isFinite(x))) return setMsg('⚠ Bitte Zahlen eingeben')
    run(() => api('household', 'PUT', { oil: { ...h.oil, tank: n('tank'), latitude: n('latitude'), longitude: n('longitude'), supplier: String(f.get('supplier')).trim() } }))
  }
  return (
    <>
      <ul className="plain setup">
        <Extra on={has('notfall')} name="Notfall-Mappe" icon="🆘" text="Was die Familie braucht, wenn jemandem etwas passiert" onToggle={() => toggle('notfall')} />
        <Extra on={has('steuern')} name="Steuern" icon="🏛️" text="Nur Kanton Luzern, für Ehepaare: Prognose, Guide und Hausunterhalt" onToggle={() => toggle('steuern')}>
          <form className="grid form" onSubmit={taxes}>
            <label>Gemeinde<input name="commune" maxLength={60} defaultValue={h.commune} /></label>
            <label>Steuerfuss der Gemeinde {year}<input name="rate" required inputMode="decimal" pattern="\d([.,]\d{1,3})?" defaultValue={h.commune_rates[year]} placeholder="1.90" /><small>In Einheiten, steht auf der Webseite der Gemeinde</small></label>
            <button disabled={busy}>Speichern</button></form></Extra>
        <Extra on={has('heizoel')} name="Heizöl" icon="🛢️" text="Tankstand schätzen und rechtzeitig bestellen" onToggle={() => toggle('heizoel')}>
          <form className="grid form" onSubmit={oil}>
            <label>Tank in Litern<input name="tank" required inputMode="numeric" defaultValue={h.oil.tank} /><small>höchstens 7000</small></label>
            <label>Breitengrad<input name="latitude" required inputMode="decimal" defaultValue={h.oil.latitude} /><small>Für die Aussentemperatur. Zwei Stellen genügen</small></label>
            <label>Längengrad<input name="longitude" required inputMode="decimal" defaultValue={h.oil.longitude} /></label>
            <label>Lieferant (optional)<input name="supplier" maxLength={60} defaultValue={h.oil.supplier} /><small>Wie er auf dem Kontoauszug steht</small></label>
            <button disabled={busy}>Speichern</button></form></Extra>
        <Extra on={h.chat} name="Chat und KI" icon="💬" text={h.chat ? 'Sprachmodell eingerichtet' : 'LLM_URL in der Datei .env setzen, siehe README'} />
        <Extra on={h.docs} name="Dokumente" icon="🗂️" text={h.docs ? 'Paperless eingerichtet' : 'PAPERLESS_URL und PAPERLESS_TOKEN in .env setzen'} />
        <Extra on={h.power} name="Strom" icon="⚡" text={h.power ? 'Home Assistant eingerichtet' : 'HA_URL und HA_TOKEN in .env setzen'} />
      </ul>
      <p role="status" className="status">{msg}</p>
    </>)
}

/** Erstmalige Einrichtung, aufgebaut wie der Steuer-Guide: ein Schritt nach dem andern, jeder lässt sich überspringen. */
export function Setup({ onChange }: { onChange: () => void }) {
  const h = home(), steps = h.setup.steps
  const next = steps.find((s) => !s.done)
  const [open, setOpen] = useState<string | null>(next?.key ?? null), [msg, setMsg] = useState('')
  const refresh = () => loadHome().then(onChange)
  const put = (body: object) => api('setup', 'PUT', body).then(refresh)
  const fail = (e: Error) => setMsg(`⚠ ${e.message}`)
  const go = (key: string) => { setOpen(key); requestAnimationFrame(() => document.getElementById(`setup-${key}`)?.scrollIntoView({ block: 'start' })) }
  const after = (key: string) => steps.find((s) => !s.done && s.key !== key)?.key
  const tick = (key: string, done: boolean) => void put({ step: key, done }).then(() => { setMsg(''); const n = after(key); if (done) { if (n) go(n); else setOpen(null) } }, fail)
  const body: Record<Key, ReactNode> = {
    haushalt: <Household h={h} onDone={onChange} />, konten: <Accounts h={h} onDone={onChange} />, handy: <Phone h={h} onDone={onChange} />, extras: <Extras h={h} onDone={onChange} />,
    auszug: <><div className="needs"><div><span className="pill">CSV oder XLSX</span><b>Kontoauszug</b><small>Getestet mit der UBS. Andere Banken klappen, wenn Datum, Text und Betrag in Spalten stehen</small></div>
      <div><span className="pill">PDF, CSV oder XLSX</span><b>Kreditkarte</b><small>Der Name beim Import muss gleich sein wie bei «Konten und Karten». PDF braucht das Sprachmodell für gute Ergebnisse</small></div></div>
      <p><a className="btn" href="#import">📥 Zum Import</a></p></>,
    fix: <p className="bar"><a className="btn" href="#lohn">💼 Löhne</a><a className="btn" href="#fix">📌 Fixkosten und Abos</a></p>,
  }
  return (
    <>
      <div className="hero">
        <Ring done={h.setup.done} total={h.setup.total} />
        <div className="grow"><h2>{h.setup.done ? 'Einrichtung' : 'Willkommen 👋'}</h2>
          <p>{next ? <>Als Nächstes: <b>{STEPS[next.key as Key].name}</b></> : 'Alles eingerichtet 🎉'}</p>
          {!h.setup.done && <p className="small">Sechs kurze Schritte. Du kannst jederzeit aufhören und später weitermachen.</p>}</div>
        {next ? <button onClick={() => go(next.key)}>{h.setup.done ? 'Weiter' : 'Los gehts'} →</button> : <a className="btn" href="#uebersicht">Zur Übersicht →</a>}
      </div>
      <p role="status" className="status">{msg}</p>
      <ol className="steps">
        {steps.map((s, i) => {
          const look = STEPS[s.key as Key], on = open === s.key, locked = !h.named && s.key !== 'haushalt'
          return (
            <li key={s.key} id={`setup-${s.key}`} className={`${s.done ? 'done' : ''} ${s === next ? 'next' : ''}`}>
              <span className="dot" aria-hidden="true">{s.done ? '✓' : i + 1}</span>
              <div className="stepcard">
                <button className="stephead" aria-expanded={on} disabled={locked} onClick={() => setOpen(on ? null : s.key)}>
                  <Chip look={look} /><span className="grow"><b>{look.name}</b>{s.status && <small className="block">{s.status}</small>}</span>
                  {s.done && <span className="pill ok">✓ {s.auto ? 'Erledigt' : 'Abgehakt'}</span>}<span className="chev" aria-hidden="true">›</span>
                </button>
                {on && !locked && <div className="stepbody"><p className="todo">{look.todo}</p>{body[s.key as Key]}
                  <div className="subactions">
                    {s.auto ? after(s.key) && <button className="primary" onClick={() => go(after(s.key)!)}>Weiter →</button>
                      : s.key !== 'haushalt' && <button className={s.key === 'extras' ? 'primary' : ''} onClick={() => tick(s.key, !s.done)}>{s.done ? '↩️ Wieder öffnen' : s.key === 'extras' ? '✓ Fertig' : 'Überspringen'}</button>}
                  </div></div>}
              </div>
            </li>)
        })}
      </ol>
      {h.named && next && <p><button className="link" onClick={() => void put({ done: !h.setup.closed }).then(() => setMsg(h.setup.closed ? 'Der Hinweis erscheint wieder auf der Übersicht.' : 'Ausgeblendet. Du findest die Einrichtung unter Planung.'), fail)}>
        {h.setup.closed ? 'Hinweis auf der Übersicht wieder zeigen' : 'Hinweis auf der Übersicht ausblenden'}</button></p>}
    </>)
}

/** Auf der Übersicht, bis alles eingerichtet oder der Hinweis ausgeblendet ist. */
export function SetupHint() {
  const { setup } = home(), next = setup.steps.find((s) => !s.done)
  if (setup.closed || !next) return null
  return <p className="notice">🧭 Einrichtung {setup.done}/{setup.total}. Als Nächstes: <b>{STEPS[next.key as Key].name}</b>. <a href="#einrichtung">Weitermachen →</a></p>
}
