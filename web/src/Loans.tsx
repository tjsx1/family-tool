import { chf, chf0, monthName, type Recurring } from './lib'

/** Hypothek und Darlehen: was ist noch offen, bis wann läuft es? */
export function Loans({ items }: { items: Recurring[] }) {
  const loans = items.filter((r) => r.loan && r.loan_rp).sort((a, b) => b.loan!.open_rp - a.loan!.open_rp)
  if (!loans.length) return null
  return (
    <section className="card">
      <div className="title"><h2>🏠 Hypothek & Darlehen</h2><b className="num">{chf0(loans.reduce((a, r) => a + r.loan!.open_rp, 0))} offen</b></div>
      <ul className="plain">{loans.map((r) => { const l = r.loan!, share = (l.paid_rp / r.loan_rp!) * 100; return (
        <li key={r.id} className="sub"><div className="subhead"><div><b>{r.doc_url ? <a href={r.doc_url} target="_blank" rel="noreferrer">{r.name}</a> : r.name}</b>
          <small>{[`${chf(r.amount_rp)} pro Monat`, r.loan_interest ? 'nur Zins' : `${l.count} Raten bezahlt, ${chf0(l.paid_rp)} von ${chf0(r.loan_rp!)}`, l.ends && `fertig ca. ${monthName(l.ends)}`].filter(Boolean).join(' · ')}</small>
          {r.note && <small>{r.note}</small>}</div><div className="num"><b>{chf0(l.open_rp)}</b><small>offen</small></div></div>
          {!r.loan_interest && <div className="track" role="img" aria-label={`${Math.round(share)}% zurückbezahlt`}><i className="fill" style={{ width: `${share}%` }} /></div>}</li>) })}</ul>
      <p className="muted small">Gezählt sind Zahlungen auf den importierten Konten. Was vorher oder anders bezahlt wurde, fehlt hier.</p>
    </section>
  )
}
