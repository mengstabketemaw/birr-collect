import { useEffect, useState } from 'react'
import { Loaded, useData } from './App'
import { birr, call, day, moment, santim, type Action, type Customer, type Inbox, type Invoice, type Json, type Policy } from './api'
import { Timeline } from './Customer'

export function InvoicesPage() {
  const from = useData<Invoice[]>('/api/invoices')
  const [show, setShow] = useState<'open' | 'paid' | 'all'>('open')
  const [adding, setAdding] = useState(false)
  const [note, setNote] = useState('')
  const today = new Date().toLocaleDateString('en-CA', { timeZone: 'Africa/Addis_Ababa' })
  const state = (i: Invoice) => (i.status !== 'open' ? i.status : i.disputed_at ? 'disputed' : i.promised_on ? `promised ${day(i.promised_on)}` : i.installments.length ? 'on a plan' : i.due_date < today ? 'overdue' : 'open')
  return (
    <>
      <div className="title"><h1>Invoices</h1><button onClick={() => setAdding(!adding)}>{adding ? 'Close' : 'Add invoice'}</button></div>
      {adding && <NewInvoice onDone={(code) => { setAdding(false); setNote(`${code} is saved.`); from.reload() }} />}
      {note && <p role="status" className="note">{note}</p>}
      <div className="tabs" role="group" aria-label="Show">{(['open', 'paid', 'all'] as const).map((s) => <button key={s} className="plain" aria-pressed={show === s} onClick={() => setShow(s)}>{s}</button>)}</div>
      <Loaded from={from}>{(all) => {
        const rows = all.filter((i) => show === 'all' || i.status === show)
        return rows.length === 0 ? <p className="quiet">No invoices here.</p> : (
          <div className="scroll"><table>
            <thead><tr><th>Code</th><th>Customer</th><th>Due</th><th className="num">Amount</th><th className="num">Still open</th><th>State</th></tr></thead>
            <tbody>{rows.map((i) => (
              <tr key={i.id}><td>{i.code}</td><td><a href={`#/customer/${i.customer_id}`}>{i.customer}</a></td><td>{day(i.due_date)}</td><td className="num">{birr(i.amount)}</td><td className="num">{birr(i.balance)}</td>
                <td>{state(i)}{i.installments.map((n) => <div key={n.seq} className="quiet">{n.seq}) {birr(n.amount)} by {day(n.due_date)}{n.balance === 0 ? ', paid' : ''}</div>)}
                  {i.disputed_at && <> <button className="plain" onClick={() => call<{ message: string }>(`/api/invoices/${i.id}/resume`, 'POST').then((r) => { setNote(r.message); from.reload() }, (e: Error) => setNote(e.message))}>Resume reminders</button><div className="quiet">{i.dispute_reason}</div></>}</td></tr>
            ))}</tbody>
          </table></div>
        )
      }}</Loaded>
    </>
  )
}

function NewInvoice({ onDone }: { onDone: (code: string) => void }) {
  const customers = useData<Customer[]>('/api/customers')
  const [error, setError] = useState('')
  const [who, setWho] = useState('')
  return (
    <form className="panel" onSubmit={(e) => {
      e.preventDefault()
      const f = new FormData(e.currentTarget)
      const amount = santim(String(f.get('amount')))
      if (!amount) return setError('Write the amount like 5,000 or 1,250.50.')
      call<Invoice>('/api/invoices', 'POST', { ...(who ? { customer_id: who } : { customer_name: f.get('name') }), amount, due_date: f.get('due'), description: f.get('description') || null })
        .then((i) => onDone(i.code), (err: Error) => setError(err.message))
    }}>
      <label>Customer<select value={who} onChange={(e) => setWho(e.target.value)}><option value="">New customer…</option>{customers.data?.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
      {!who && <label>Name<input name="name" required maxLength={120} /></label>}
      <label>Amount in birr<input name="amount" inputMode="decimal" required /></label>
      <label>Due<input name="due" type="date" required /></label>
      <label>For<input name="description" maxLength={300} /></label>
      <button>Save</button>
      {error && <p className="error" role="alert">{error}</p>}
    </form>
  )
}

export function InboxPage({ onChange }: { onChange: (n: number) => void }) {
  const from = useData<Inbox>('/api/inbox')
  const customers = useData<Customer[]>('/api/customers')
  const [note, setNote] = useState('')
  useEffect(() => { if (from.data) onChange(from.data.approvals.length + from.data.reviews.length) }, [from.data, onChange])
  const answer = (path: string) => call<{ message: string }>(path, 'POST').then((r) => { setNote(r.message); from.reload() }, (e: Error) => setNote(e.message))
  return (
    <>
      <h1>Questions for you</h1>
      <p className="quiet">The same questions are in your Telegram. Answer in either place.</p>
      {note && <p role="status" className="note">{note}</p>}
      <Loaded from={from}>{(d) => (
        <>
          {d.approvals.length + d.reviews.length === 0 && <p>Nothing is waiting for you.</p>}
          {d.reviews.map((r) => (
            <article key={r.id} className="panel">
              <h2>Who sent {birr(r.amount)} birr?</h2>
              <p>From {r.payer_name ?? 'an unnamed payer'}{r.payer_account_last4 && `, account ending ${r.payer_account_last4}`}, {moment(r.occurred_at)}</p>
              <div className="choices">
                {r.candidates.map((c, n) => <button key={n} className="plain" onClick={() => answer(`/api/reviews/${r.id}/${n}`)}>{c.customer} · {c.code}<small>{c.reasons.join(', ')}</small></button>)}
                <select aria-label="Someone else" value="" onChange={(e) => e.target.value && answer(`/api/reviews/${r.id}/customer:${e.target.value}`)}>
                  <option value="">Someone else…</option>{customers.data?.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select>
                <button className="plain" onClick={() => answer(`/api/reviews/${r.id}/not`)}>Not a customer payment</button>
              </div>
            </article>
          ))}
          {d.approvals.map((a) => (
            <article key={a.id} className="panel">
              <Ask kind={a.kind} p={a.payload} customer={a.customer} />
              <div className="choices"><button onClick={() => answer(`/api/approvals/${a.id}/yes`)}>{a.kind === 'invoice_draft' ? 'Confirm' : 'Approve'}</button>
                <button className="plain" onClick={() => answer(`/api/approvals/${a.id}/no`)}>{a.kind === 'invoice_draft' ? 'Discard' : 'Decline'}</button></div>
            </article>
          ))}
        </>
      )}</Loaded>
    </>
  )
}

function Ask({ kind, p, customer }: { kind: string; p: Json; customer: string | null }) {
  if (kind === 'payment_plan') return <><h2>{customer} asks to pay {String(p.code)} in parts</h2><ol>{(p.installments as { amount: number; due: string }[]).map((n) => <li key={n.due}>{birr(n.amount)} birr by {day(n.due)}</li>)}</ol><p className="quiet">To change the terms, tap Edit in Telegram.</p></>
  if (kind === 'waiver') return <h2>Take {birr(Number(p.amount))} birr off {String(p.code)} for {customer}?</h2>
  return <><h2>Save this invoice?</h2><p>{String(p.customer_name)}{!p.customer_id && ' (new customer)'}: {birr(Number(p.amount))} birr, due {day(String(p.due))}{p.description ? `, ${String(p.description)}` : ''}</p></>
}

export function ActivityPage() {
  const from = useData<Action[]>('/api/audit?limit=200')
  return <><h1>Activity</h1><p className="quiet">Everything the agent did, newest first. Records can't be changed or deleted.</p><Loaded from={from}>{(a) => (a.length ? <Timeline actions={a} withCustomer /> : <p>Nothing yet.</p>)}</Loaded></>
}

export function SettingsPage() {
  const from = useData<Policy>('/api/policy')
  const [note, setNote] = useState('')
  return <><h1>Settings</h1><Loaded from={from}>{(p) => (
    <form className="panel tall" onSubmit={(e) => {
      e.preventDefault()
      const f = new FormData(e.currentTarget)
      const own = String(f.get('own')).split('\n').map((l) => l.trim()).filter(Boolean).map((l) => {
        const m = /^(.*?)[,\s]*(\d{4})?$/.exec(l)!
        return { ...(m[1] ? { name: m[1] } : {}), ...(m[2] ? { last4: m[2] } : {}) }
      })
      const n = (k: string) => Number(f.get(k))
      call('/api/policy', 'PUT', { max_installments: n('max_installments'), min_first_percent: n('min_first_percent'), max_term_days: n('max_term_days'), max_promise_days: n('max_promise_days'), own_accounts: own, finco_enabled: f.get('finco') === 'on' })
        .then(() => { setNote('Saved.'); from.reload() }, (err: Error) => setNote(err.message))
    }}>
      <h2>Payment plans and promises</h2>
      <label>Most payments in a plan<input name="max_installments" type="number" min={2} max={12} defaultValue={p.max_installments} /></label>
      <label>Smallest first payment, % of the balance<input name="min_first_percent" type="number" min={1} max={100} defaultValue={p.min_first_percent} /></label>
      <label>Longest plan, days<input name="max_term_days" type="number" min={1} max={365} defaultValue={p.max_term_days} /></label>
      <label>Furthest promise, days<input name="max_promise_days" type="number" min={1} max={90} defaultValue={p.max_promise_days} /></label>
      <h2>Finco</h2>
      <label className="check"><input name="finco" type="checkbox" defaultChecked={p.finco_enabled} />Detect bank and telebirr transfers through Finco</label>
      <label>Your own accounts, one per line: name, last four digits, or both. Money from these is ignored.<textarea name="own" rows={4} defaultValue={p.own_accounts.map((a) => [a.name, a.last4].filter(Boolean).join(', ')).join('\n')} /></label>
      <button>Save</button>{note && <p role="status" className="note">{note}</p>}
    </form>
  )}</Loaded></>
}
