import { useState, type FormEvent } from 'react'
import { CardEditor } from './Cards'
import { catLook, Chip } from './icons'
import { api, chf, parseChf, type Category } from './lib'

export function Categories({ categories, reload }: { categories: Category[]; reload: () => void }) {
  const [msg, setMsg] = useState('')
  const run = (p: Promise<unknown>, ok: string) => p.then(() => { setMsg(ok); reload() }, (e: Error) => setMsg(`⚠ ${e.message}`))
  const save = (c: Category, name: string, budget: string) => {
    const b = budget.trim() ? parseChf(budget) : null
    if (budget.trim() && (b === null || b < 0)) return setMsg('⚠ Budget bitte als Zahl eingeben, z. B. 800')
    if (!name.trim()) return setMsg('⚠ Der Name darf nicht leer sein')
    if (name.trim() === c.name && b === c.budget_rp) return
    void run(api(`categories/${c.id}`, 'PUT', { name: name.trim(), budget_rp: b }), `${name.trim()} gespeichert`)
  }
  const add = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const form = e.currentTarget, name = String(new FormData(form).get('name')).trim()
    if (name) void run(api('categories', 'POST', { name }).then(() => form.reset()), `${name} hinzugefügt`)
  }
  return (
    <>
      <CardEditor />
      <p className="muted">Budget pro Monat, inklusive Fixkosten der Kategorie. Leer lassen heisst: kein Limit. Wird beim Verlassen des Felds gespeichert.</p>
      <p role="status" className="status">{msg}</p>
      <section className="card flush">
        {categories.map((c) => <CatRow key={`${c.id}-${c.name}-${c.budget_rp}`} c={c} save={save}
          remove={() => confirm(`Kategorie «${c.name}» löschen? Ihre Buchungen bleiben, aber ohne Kategorie.`) && void run(api(`categories/${c.id}`, 'DELETE'), `${c.name} gelöscht`)} />)}
        <div className="imp sumrow"><b>Total Budget</b><b className="num">{chf(categories.reduce((a, c) => a + (c.budget_rp ?? 0), 0))}</b></div>
      </section>
      <form className="bar" onSubmit={add}><input name="name" maxLength={60} aria-label="Neue Kategorie" placeholder="Neue Kategorie" required /><button>Hinzufügen</button></form>
    </>
  )
}

function CatRow({ c, save, remove }: { c: Category; save: (c: Category, n: string, b: string) => void; remove: () => void }) {
  const [name, setName] = useState(c.name)
  const [budget, setBudget] = useState(c.budget_rp === null ? '' : chf(c.budget_rp))
  const commit = () => save(c, name, budget)
  const enter = (e: React.KeyboardEvent<HTMLInputElement>) => e.key === 'Enter' && e.currentTarget.blur()
  return (
    <div className="imp catedit">
      <Chip look={catLook(c.name)} />
      <input aria-label="Name" value={name} maxLength={60} onChange={(e) => setName(e.target.value)} onBlur={commit} onKeyDown={enter} />
      <input className="amt" aria-label={`Budget ${c.name}`} inputMode="decimal" placeholder="kein Limit" value={budget} onChange={(e) => setBudget(e.target.value)} onBlur={commit} onKeyDown={enter} />
      <button className="icon" aria-label={`${c.name} löschen`} onClick={remove}>×</button>
    </div>
  )
}
